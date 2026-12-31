"""Platform task: appends the messages of Kafka topics to bronze Delta tables.

Called by the Kafka jobs of the Ingestion tab (entrypoint prooflix.tasks.kafka_ingest:run). Each
topic becomes tenant1.bronze.<target>. A message's value is read as JSON (its fields become
columns; a value that isn't JSON is kept in ``_rescued_value``) or as text (``key`` and ``value``
columns). Every row also has:

    _kafka_topic, _kafka_partition, _kafka_offset, _kafka_timestamp, _kafka_key (JSON only)
    _source_table   "<connection>:<topic>"
    _ingested_at    when this run wrote the row

Each run reads what is new and stops: per partition, from the offset after the highest one
already in bronze, up to the end of the partition when the run started. The offsets are stored
with the rows (one Delta commit per batch), so a run that fails half-way continues where its last
batch ended, and no message is written twice. A partition with nothing in bronze yet starts at
the job's start date (else the system start date, else the earliest message the topic keeps).

``replay`` (the Ingestion tab's Reset) reads every topic again from its start and replaces the
bronze table. ``continuous`` (a continuous job) keeps the consumers open and reads what is new every
couple of seconds until the run is stopped.
"""

from __future__ import annotations

import re
import time
from datetime import date, datetime, time as dtime, timezone

from . import bronze_catalog, workspace_runtime
from ..connections import kafka_settings

SCHEMA = "bronze"
BATCH = 50_000  # messages per Delta commit
STALL_SECONDS = 120  # no message for this long while the end isn't reached: fail
POLL_SECONDS = 2  # continuous: how often the topics are read again
_BAD_NAME = re.compile(r"[ ,;{}()\n\t=.]")


def _truthy(v) -> bool:
    return v is True or str(v).lower() in ("true", "1", "yes")


def _start_ms(job_start: str | None, ctx) -> int | None:
    """Where a partition with nothing in bronze yet starts, in epoch milliseconds (None: the earliest kept)."""
    if job_start:
        return int(datetime.combine(date.fromisoformat(job_start), dtime(), tzinfo=timezone.utc).timestamp() * 1000)
    system = getattr(ctx, "start_date", None)
    return int(system.timestamp() * 1000) if system is not None else None


def _done(rt, spark, ref, topic: str) -> dict[int, int]:
    """partition -> highest offset already in bronze."""
    if not rt.table_exists(spark, ref):
        return {}
    df = spark.read.table(ref.name)
    if "_kafka_offset" not in df.columns:
        return {}
    rows = df.where(df._kafka_topic == topic).groupBy("_kafka_partition").max("_kafka_offset").collect()
    return {int(r[0]): int(r[1]) for r in rows}


def _frame(spark, rows: list[tuple], fmt: str, tag: str):
    from pyspark.sql import functions as F
    from pyspark.sql import types as T

    schema = T.StructType([
        T.StructField("_kafka_topic", T.StringType()), T.StructField("_kafka_partition", T.IntegerType()),
        T.StructField("_kafka_offset", T.LongType()), T.StructField("_ts", T.LongType()),
        T.StructField("key", T.StringType()), T.StructField("value", T.StringType()),
    ])
    df = spark.createDataFrame(rows, schema)
    df = df.withColumn("_kafka_timestamp", F.timestamp_millis("_ts")).drop("_ts")
    meta = ["_kafka_topic", "_kafka_partition", "_kafka_offset", "_kafka_timestamp"]
    if fmt == "json":
        values = [r[5] for r in rows if r[5]]
        inferred = spark.read.json(spark.sparkContext.parallelize(values)).schema if values else T.StructType()
        fields = [f for f in inferred.fields if f.name != "_corrupt_record"]
        parsed = F.from_json("value", T.StructType(fields)) if fields else None
        cols = [parsed.getField(f.name).alias(_BAD_NAME.sub("_", f.name)) for f in fields] if parsed is not None else []
        valid = F.get_json_object("value", "$").isNotNull()
        df = df.select(*cols, *meta, F.col("key").alias("_kafka_key"),
                       F.when(~valid & F.col("value").isNotNull(), F.col("value")).alias("_rescued_value"))
    else:
        df = df.select("key", "value", *meta)
    return df.withColumn("_source_table", F.lit(tag)).withColumn("_ingested_at", F.current_timestamp())


class TopicReader:
    """One topic into its bronze table, with an open consumer: each pass reads up to the partitions' current end."""

    def __init__(self, rt, spark, conn: dict, connection: str, topic: str, target: str, fmt: str, start_ms, replay,
                 catalog, log):
        from kafka import KafkaConsumer, TopicPartition

        self.rt, self.spark, self.topic, self.fmt, self.log = rt, spark, topic, fmt, log
        self.ref = catalog.table(SCHEMA, target)
        if rt.table_exists(spark, self.ref) and "_kafka_offset" not in spark.read.table(self.ref.name).columns:
            raise ValueError(f"bronze.{target} exists and another pipeline writes it (it has no _kafka_offset column, "
                             f"so no Kafka job made it). Give the topic another bronze name, such as "
                             f"{connection}_{target}")
        self.tag = f"{connection}:{topic}"
        self.replace = replay  # Reset: the first write replaces the table
        self.total = 0
        self.consumer = KafkaConsumer(**kafka_settings(conn), enable_auto_commit=False, group_id=None,
                                      max_poll_records=5_000)
        try:
            ids = self.consumer.partitions_for_topic(topic)
            if not ids:
                raise ValueError(f"{connection} has no topic {topic}")
            self.parts = [TopicPartition(topic, p) for p in sorted(ids)]
            begin, end = self.consumer.beginning_offsets(self.parts), self.consumer.end_offsets(self.parts)
            done = {} if replay else _done(rt, spark, self.ref, topic)
            by_time = self.consumer.offsets_for_times({p: start_ms for p in self.parts}) if start_ms is not None else {}
            self.consumer.assign(self.parts)
            for p in self.parts:
                if p.partition in done:
                    pos = done[p.partition] + 1
                    if pos < begin[p]:
                        log(f"{topic}[{p.partition}]: offsets {pos} to {begin[p] - 1} are no longer kept by Kafka "
                            "(retention): those messages are lost")
                elif start_ms is not None:
                    hit = by_time.get(p)
                    pos = hit.offset if hit is not None else end[p]
                else:
                    pos = begin[p]
                self.consumer.seek(p, max(pos, begin[p]))
        except BaseException:
            self.consumer.close()
            raise

    def _flush(self, batch: list[tuple]) -> None:
        df = _frame(self.spark, batch, self.fmt, self.tag)
        if self.replace:
            self.rt.overwrite(df, self.ref)  # Reset: the table holds this replay only
            self.replace = False
        else:
            self.rt.ensure_table(self.spark, self.ref, df.schema)
            df.writeTo(self.ref.name).option("mergeSchema", "true").append()
        self.total += len(batch)

    def read_pass(self, stopping) -> int:
        """Read every partition up to its end as of now; returns the messages written."""
        end = self.consumer.end_offsets(self.parts)
        todo = {p: end[p] for p in self.parts if self.consumer.position(p) < end[p]}
        batch, written, last_progress = [], 0, time.monotonic()
        while todo and not stopping():
            records = self.consumer.poll(timeout_ms=1_000)
            if records:
                last_progress = time.monotonic()
            for p, msgs in records.items():
                for m in msgs:
                    if p in todo and m.offset < todo[p]:
                        batch.append((self.topic, p.partition, m.offset, m.timestamp,
                                      m.key.decode("utf-8", "replace") if m.key is not None else None,
                                      m.value.decode("utf-8", "replace") if m.value is not None else None))
            for p in list(todo):
                if self.consumer.position(p) >= todo[p]:
                    del todo[p]
            if len(batch) >= BATCH:
                self._flush(batch)
                written, batch = written + len(batch), []
            if todo and time.monotonic() - last_progress > STALL_SECONDS:
                raise TimeoutError(f"{self.topic}: no message from Kafka for {STALL_SECONDS}s before the end")
        if batch:
            self._flush(batch)
            written += len(batch)
        elif self.replace and self.rt.table_exists(self.spark, self.ref):  # Reset of an empty topic: empty table
            self.spark.sql(f"DELETE FROM {self.ref.name}")
            self.replace = False
        return written

    def close(self) -> None:
        self.consumer.close()


def run(connection: str, topics: list[dict], start_date: str | None = None, replay=False, continuous=False,
        tenant_id: str | None = None, ctx=None) -> dict:
    if ctx is None:
        raise RuntimeError("prooflix.tasks.kafka_ingest runs as a Prooflix task (it needs ctx.connection)")
    conn = ctx.connection(connection)
    if conn.get("kind") != "kafka":
        raise ValueError(f"{connection} is not a Kafka connection")
    rt = workspace_runtime()
    spark = rt.get_spark(ctx)
    catalog = bronze_catalog(rt, ctx, SCHEMA, tenant_id)
    replay, continuous = _truthy(replay), _truthy(continuous)
    stopping = getattr(ctx, "stopping", lambda: False)
    start_ms = _start_ms(start_date, ctx)
    ctx.log(f"{connection}: Kafka at {conn['host']}:{conn['port']}" + (", replaying from the start" if replay else ""))
    readers = []
    try:
        for t in topics:
            readers.append(TopicReader(rt, spark, conn, connection, t["source"], t["target"],
                                       t.get("format") or "json", start_ms, replay, catalog, ctx.log))
        if continuous:
            ctx.log(f"continuous: reading new messages every {POLL_SECONDS} s until the job is stopped")
        first = True
        while True:
            for r in readers:
                n = r.read_pass(stopping)
                if first:
                    ctx.log(f"{r.topic} -> {r.ref.name}: {n:,} new messages" + (" (replayed from the start)"
                                                                                  if replay else ""))
                elif n:
                    ctx.log(f"{r.topic} -> {r.ref.name}: {n:,} new messages")
            first = False
            if not continuous or stopping() or ctx.wait(POLL_SECONDS):
                break
        if continuous:
            ctx.log("stopped")
    finally:
        for r in readers:
            r.close()
    out = {r.ref.table: r.total for r in readers}
    return {"tables": out, "rows": sum(out.values()), "connection": connection, "schema": SCHEMA}
