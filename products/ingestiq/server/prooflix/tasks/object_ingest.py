"""Platform task: appends the new files of cloud object storage folders to bronze Delta tables.

Called by the Cloud storage jobs of the Ingestion tab (entrypoint prooflix.tasks.object_ingest:run).
A connection is one bucket or container (Amazon S3 or S3-compatible, Azure Blob / ADLS, Google Cloud
Storage; see ``prooflix/storage.py``). Each folder of a job becomes tenant1.bronze.<target>: the files
directly in that folder, in its format (csv, json, parquet or avro), one row per record, plus:

    _source_file       the object's name in the bucket
    _source_modified   when the object was last written
    _source_table      "<connection>:<folder>"
    _ingested_at       when this run wrote the row
    _rescued_value     JSON only: a line that isn't JSON, kept whole (the row's other columns are empty)

Each run reads only the files not in bronze yet (the names in _source_file are the record of what was
read, so a file is never appended twice, even after a failed run) and, on a table's first run, only
files written on or after the job's start date (else the system start date, else every file). A file
that is changed after it was read is not read again. CSV and JSON values are kept as text, the way
the shared folder's Bronze does, so a column whose values look different in a later file doesn't
break the table; Parquet and Avro keep their own types. New columns in later files are added.

The files are copied to a temporary folder of the server and read by Spark from there, so no cloud
credentials reach Spark. ``reload`` (the Ingestion tab's Reset) reads every file again and replaces
the bronze tables; ``continuous`` keeps looking for new files every few seconds until stopped.

``run_uploads`` reads the files uploaded in the Ingestion tab the same way (``prooflix/uploads.py``):
_source_table is then "upload:<table>".
"""

from __future__ import annotations

import shutil
import tempfile
from datetime import date, datetime, time, timezone
from pathlib import Path, PurePosixPath

from . import bronze_catalog, workspace_runtime
from ..storage import FORMATS, StoredFile, format_of, open_store

SCHEMA = "bronze"
BATCH_FILES = 500  # files per Delta commit
BATCH_BYTES = 1 << 30  # or this much data
POLL_SECONDS = 10  # continuous: how often the folders are listed again


def _truthy(v) -> bool:
    return v is True or str(v).lower() in ("true", "1", "yes")


def _start(job_start: str | None, ctx) -> datetime | None:
    if job_start:
        return datetime.combine(date.fromisoformat(job_start), time(), tzinfo=timezone.utc)
    system = getattr(ctx, "start_date", None)
    if system is None:
        return None
    return system if isinstance(system, datetime) and system.tzinfo else \
        datetime.combine(system if isinstance(system, date) else system.date(), time(), tzinfo=timezone.utc)


def _in_folder(key: str, folder: str) -> bool:
    """The object is directly in the folder (not in a sub-folder of it)."""
    parent = str(PurePosixPath(key).parent)
    return (parent if parent != "." else "") == folder


class FolderReader:
    """One folder into its bronze table."""

    def __init__(self, rt, spark, store, connection: str, folder: str, target: str, fmt: str, start, reload,
                 catalog, log):
        if fmt not in FORMATS:
            raise ValueError(f"{folder or 'the top folder'}: the files' format must be one of {', '.join(FORMATS)}")
        self.rt, self.spark, self.store, self.folder, self.fmt, self.start, self.log = (
            rt, spark, store, folder.strip("/"), fmt, start, log)
        self.ref = catalog.table(SCHEMA, target)
        self.tag = f"{connection}:{self.folder}"
        exists = rt.table_exists(spark, self.ref)
        if exists and "_source_file" not in spark.read.table(self.ref.name).columns:
            raise ValueError(f"bronze.{target} exists and another pipeline writes it (it has no _source_file column, "
                             f"so no Cloud storage job made it). Give the folder another bronze name, such as "
                             f"{connection}_{target}")
        self.replace = reload  # Reset: the first write replaces the table
        self.done: set[str] = set() if reload or not exists else {
            r[0] for r in spark.read.table(self.ref.name).select("_source_file").distinct().collect()}
        self.first = not self.done  # nothing read yet: the start date applies
        self.files = self.rows = 0

    def _new(self) -> list[StoredFile]:
        prefix = f"{self.folder}/" if self.folder else ""
        out = []
        for f in self.store.files(prefix):
            if f.key in self.done or not _in_folder(f.key, self.folder) or format_of(f.key) not in (self.fmt, None):
                continue
            if PurePosixPath(f.key).name.startswith(("_", ".")):
                continue  # _SUCCESS, .crc and other markers
            if self.first and self.start is not None and f.modified < self.start:
                continue
            out.append(f)
        return sorted(out, key=lambda f: (f.modified, f.key))

    def _read(self, paths: list[str]):
        """The files' rows, each with _file_index: which of `paths` it came from (their names start with it)."""
        from pyspark.sql import functions as F

        def tagged(df):
            return df.withColumn("_file_index", F.regexp_extract(F.col("_metadata.file_path"), r"/(\d{6})__[^/]*$", 1)
                                 .cast("int"))

        r = self.spark.read
        if self.fmt == "csv":
            # Spark takes one header for all the files it reads together: files with another header are read apart
            groups: dict[bytes, list[str]] = {}
            for path in paths:
                with open(path, "rb") as f:
                    groups.setdefault(f.readline().strip(), []).append(path)
            r = r.option("header", "true").option("inferSchema", "false").option("multiLine", "true")
            frames = [tagged(r.csv(group)) for group in groups.values()]
            df = frames[0]
            for other in frames[1:]:
                df = df.unionByName(other, allowMissingColumns=True)
            return df
        if self.fmt == "json":
            # a line that isn't JSON is kept whole in _rescued_value
            r = (r.option("primitivesAsString", "true").option("mode", "PERMISSIVE")
                 .option("columnNameOfCorruptRecord", "_rescued_value"))
        else:
            r = r.option("mergeSchema", "true")
        return tagged(r.format(self.fmt).load(paths))

    def _flush(self, batch: list[StoredFile]) -> None:
        from pyspark.sql import functions as F
        from pyspark.sql import types as T

        tmp = Path(tempfile.mkdtemp(prefix="prooflix-objects-"))
        try:
            paths = []
            for i, f in enumerate(batch):
                path = tmp / f"{i:06d}__{PurePosixPath(f.key).name}"
                self.store.download(f.key, str(path))
                paths.append(str(path))
            files = self.spark.createDataFrame(
                [(i, f.key, f.modified) for i, f in enumerate(batch)],
                T.StructType([T.StructField("_file_index", T.IntegerType()), T.StructField("_source_file", T.StringType()),
                              T.StructField("_source_modified", T.TimestampType())]))
            df = self._read(paths)
            df = (df.join(F.broadcast(files), "_file_index").drop("_file_index")
                  .withColumn("_source_table", F.lit(self.tag)).withColumn("_ingested_at", F.current_timestamp()))
            df = df.cache()
            rows = df.count()
            self.rt.ensure_table(self.spark, self.ref, df.schema)
            writer = df.writeTo(self.ref.name).option("mergeSchema", "true")  # later files may add columns
            if self.replace:
                writer.overwrite(F.lit(True))  # Reset: the table holds this reload only
                self.replace = False
            else:
                writer.append()
            df.unpersist()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.done.update(f.key for f in batch)
        self.first = False
        self.files += len(batch)
        self.rows += rows

    def read_pass(self, stopping) -> tuple[int, int]:
        """Read the folder's new files; returns (files, rows) written."""
        files0, rows0 = self.files, self.rows
        batch, size = [], 0
        for f in self._new():
            if stopping():
                break
            batch.append(f)
            size += f.size
            if len(batch) >= BATCH_FILES or size >= BATCH_BYTES:
                self._flush(batch)
                batch, size = [], 0
        if batch:
            self._flush(batch)
        elif self.replace and self.rt.table_exists(self.spark, self.ref):  # Reset of an empty folder: empty table
            self.spark.sql(f"DELETE FROM {self.ref.name}")
            self.replace = False
        return self.files - files0, self.rows - rows0


def run(connection: str, folders: list[dict], start_date: str | None = None, reload=False, continuous=False,
        tenant_id: str | None = None, ctx=None) -> dict:
    if ctx is None:
        raise RuntimeError("prooflix.tasks.object_ingest runs as a Prooflix task (it needs ctx.connection)")
    conn = ctx.connection(connection)
    if conn.get("kind") not in ("s3", "azure", "gcs"):
        raise ValueError(f"{connection} is not a cloud storage connection")
    reload = _truthy(reload)
    ctx.log(f"{connection}: {conn['kind']} {conn['database']}" + (", reading every file again" if reload else ""))
    return _ingest(open_store(conn), connection, folders, _start(start_date, ctx), reload, _truthy(continuous), ctx,
                   tenant_id)


def run_uploads(folders: list[dict], reload=False, ctx=None) -> dict:
    """The files uploaded in the Ingestion tab (``prooflix/uploads.py``): each folder of
    <workspace>/data/_uploads is one bronze table. Every uploaded file is read (no start date)."""
    from ..storage import LocalStore
    from ..uploads import UPLOADS

    if ctx is None:
        raise RuntimeError("prooflix.tasks.object_ingest runs as a Prooflix task (it needs ctx.workspace)")
    root = (getattr(ctx, "workspace_root", None) or ctx.workspace) / UPLOADS
    reload = _truthy(reload)
    for f in folders:  # a folder name is a bronze table name: nothing outside data/_uploads
        if "/" in (f.get("source") or "/") or f["source"].startswith("."):
            raise ValueError(f"{f.get('source')!r} is not an upload folder")
    ctx.log("uploaded files" + (", reading every file again" if reload else ""))
    return _ingest(LocalStore(root), "upload", folders, None, reload, False, ctx)


def _ingest(store, connection: str, folders: list[dict], start, reload: bool, continuous: bool, ctx,
            tenant_id: str | None = None) -> dict:
    stopping = getattr(ctx, "stopping", lambda: False)
    rt = workspace_runtime()
    spark = rt.get_spark(ctx)
    catalog = bronze_catalog(rt, ctx, SCHEMA, tenant_id)
    readers = [FolderReader(rt, spark, store, connection, f.get("source") or "", f["target"], f.get("format") or "",
                            start, reload, catalog, ctx.log) for f in folders]
    if continuous:
        ctx.log(f"continuous: looking for new files every {POLL_SECONDS} s until the job is stopped")
    first = True
    while True:
        for r in readers:
            n, rows = r.read_pass(stopping)
            if first or n:
                ctx.log(f"{r.folder or '(top)'} -> {r.ref.name}: {n:,} new file{'' if n == 1 else 's'}, {rows:,} rows"
                        + (" (read again from the start)" if reload and first else ""))
        first = False
        if not continuous or stopping() or ctx.wait(POLL_SECONDS):
            break
    if continuous:
        ctx.log("stopped")
    out = {r.ref.table: r.rows for r in readers}
    return {"tables": out, "files": {r.ref.table: r.files for r in readers}, "rows": sum(out.values()),
            "connection": connection, "schema": SCHEMA}
