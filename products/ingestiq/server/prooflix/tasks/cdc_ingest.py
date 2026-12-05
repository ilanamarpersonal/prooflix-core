"""Platform task: change data capture. Applies a database's change log to bronze Delta tables.

Called by the Database CDC jobs of the Ingestion tab (entrypoint prooflix.tasks.cdc_ingest:run).
Unlike a copy by watermark, it sees every insert, update and delete, because it reads the log the
database writes for its replicas:

    MySQL        the binary log (ROW format), read like a replica does (python-mysql-replication)
    PostgreSQL   logical decoding: a replication slot named prooflix_<job> with the test_decoding plugin
    SQL Server   its own change data capture: the change tables SQL Server Agent fills for each table
                 enabled with sys.sp_cdc_enable_table (read with cdc.fn_cdc_get_all_changes_<instance>)

Each table becomes tenant1.bronze.<target> holding the table's current rows, plus:

    _source_table      "<connection>:<schema.table>"
    _change_op         snapshot | insert | update | delete
    _change_position   where the change is in the log (commit order; text that sorts in log order)
    _changed_at        when the change was committed (null for the snapshot)
    _deleted           true once the row is deleted in the database (the row is kept, flagged)
    _ingested_at       when this run wrote the row

The first run of a table takes a snapshot: it notes the log's current position, copies the whole
table over JDBC and stores that position in its rows. Each run then reads the log from the lowest
position of the job's tables and merges every change after a table's own position into it by the
table's key columns (the newest change of a key wins), so a change is never applied twice, even
after a failed run. A deleted row is flagged, not removed, so the table's position stays known.

``resnapshot`` (the Ingestion tab's Reset) takes the snapshot of every table again. So does a run
whose PostgreSQL slot is missing (dropped by hand). If MySQL has already removed the binary log
file a table's position is in (binlog_expire_logs_seconds), the run fails and asks for a Reset, and so
does SQL Server once its cleanup job has removed changes a table hasn't applied yet (3 days by default).

``continuous`` (a continuous job) keeps going after that: it reads the log again every couple of seconds
and applies what is new, until the run is stopped, so a change reaches bronze within seconds.

``from_date`` / ``to_date`` (YYYY-MM-DD, both included; the Ingestion tab's dates) replay the log instead:
the changes committed between those days that the database still has (MySQL: its binary logs; SQL Server:
its change tables) are read again and fill in what bronze is missing. A change is applied only where it
is newer than the key's row in bronze and not past the table's position, so nothing newer is overwritten
and the next normal run goes on from where it was. PostgreSQL can't replay: its slot keeps only the
changes not read yet.

Columns added to a database table after its snapshot are not copied until the next Reset.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
import zlib
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from . import workspace_runtime
from .jdbc import read, select_sql

SCHEMA = "bronze"
BATCH = 50_000  # changes per merge
POLL_SECONDS = 2  # continuous: how often the log is read again
META = ("_source_table", "_change_op", "_change_position", "_changed_at", "_deleted", "_ingested_at")
SNAPSHOT_SUFFIX = "~"  # sorts after any change at the same position: changes up to it are in the snapshot


def _truthy(v) -> bool:
    return v is True or str(v).lower() in ("true", "1", "yes")


def _text(v) -> str | None:
    """A value from the log as text; Spark casts it to the column's type."""
    if v is None:
        return None
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, datetime):
        return v.isoformat(sep=" ")
    if isinstance(v, (date, time, Decimal, int, float, timedelta)):
        return str(v)
    if isinstance(v, (bytes, bytearray)):
        return bytes(v).decode("utf-8", "replace")
    if isinstance(v, (dict, list)):
        return json.dumps(v, default=str)
    return str(v)


# ------------------------------------------------------------ MySQL: the binary log
def _mysql_position(file: str, pos: int, row: int | None = None) -> str:
    return f"{file}:{pos:020d}:" + (f"{row:08d}" if row is not None else SNAPSHOT_SUFFIX)


class MySqlLog:
    def __init__(self, conn: dict, job: str):
        self.conn, self.job = conn, job
        self.scanned: str | None = None  # the last commit read (any table): where the next pass can start
        self.since: datetime | None = None  # a replay: skip the events before it
        self.until: datetime | None = None  # a replay: stop at the first event at or after it
        self.settings = {"host": conn["host"], "port": int(conn["port"]), "user": conn["user"],
                         "passwd": conn["password"]}

    def prepare(self, resnapshot: bool) -> bool:
        return False  # MySQL keeps no state for a reader: nothing to create

    def earliest(self, since: datetime | None) -> str:
        """A replay's start: the oldest binary log MySQL still has (events before `since` are skipped)."""
        import pymysql

        self.since = since
        db = pymysql.connect(host=self.conn["host"], port=int(self.conn["port"]), user=self.conn["user"],
                             password=self.conn["password"], connect_timeout=10)
        try:
            cur = db.cursor()
            cur.execute("SHOW BINARY LOGS")
            row = cur.fetchone()
        finally:
            db.close()
        if not row:
            raise RuntimeError("the binary log is off: change data capture needs log_bin (see Prepare the database)")
        return _mysql_position(row[0], 4)

    def current(self) -> str:
        import pymysql

        db = pymysql.connect(host=self.conn["host"], port=int(self.conn["port"]), user=self.conn["user"],
                             password=self.conn["password"], connect_timeout=10)
        try:
            cur = db.cursor()
            try:
                cur.execute("SHOW BINARY LOG STATUS")  # MySQL 8.4+
            except pymysql.err.ProgrammingError:
                cur.execute("SHOW MASTER STATUS")
            row = cur.fetchone()
        finally:
            db.close()
        if not row:
            raise RuntimeError("the binary log is off: change data capture needs log_bin (see Prepare the database)")
        return _mysql_position(row[0], int(row[1]))

    def changes(self, start: str, tables: set[tuple[str, str]]):
        """Committed changes from `start`, in batches: [(schema, table, op, position, at, values)]."""
        from pymysqlreplication import BinLogStreamReader
        from pymysqlreplication.event import QueryEvent, RotateEvent, XidEvent
        from pymysqlreplication.row_event import DeleteRowsEvent, UpdateRowsEvent, WriteRowsEvent

        # with binlog_row_metadata MINIMAL it advises FULL; column names come from information_schema instead
        logging.getLogger("pymysqlreplication").setLevel(logging.ERROR)
        file, pos, _ = start.split(":")
        stream = BinLogStreamReader(
            connection_settings=self.settings, server_id=100_000 + zlib.crc32(self.job.encode()) % 2_000_000_000,
            log_file=file, log_pos=int(pos), resume_stream=True, blocking=False, use_column_name_cache=True,
            only_events=[WriteRowsEvent, UpdateRowsEvent, DeleteRowsEvent, XidEvent, QueryEvent, RotateEvent],
            skip_to_timestamp=self.since.timestamp() if self.since else None,
        )
        pending, batch = [], []
        try:
            for event in stream:
                if self.until is not None and event.timestamp >= self.until.timestamp() and not pending:
                    break  # a replay: past its last day (only between transactions)
                if isinstance(event, (WriteRowsEvent, UpdateRowsEvent, DeleteRowsEvent)):
                    if (event.schema, event.table) not in tables:
                        continue
                    for r in event.rows:
                        if isinstance(event, WriteRowsEvent):
                            pending.append((event.schema, event.table, "insert", event.timestamp, r["values"]))
                        elif isinstance(event, UpdateRowsEvent):
                            pending.append((event.schema, event.table, "update", event.timestamp, r["after_values"]))
                        else:
                            pending.append((event.schema, event.table, "delete", event.timestamp, r["values"]))
                elif isinstance(event, XidEvent) or (isinstance(event, QueryEvent) and event.query == "COMMIT"):
                    end = event.packet.log_pos
                    self.scanned = _mysql_position(stream.log_file, end, 0)
                    for i, (schema, table, op, ts, values) in enumerate(pending):
                        at = datetime.fromtimestamp(ts, timezone.utc)  # aware: Spark would read a naive one as local
                        batch.append((schema, table, op, _mysql_position(stream.log_file, end, i), at,
                                      {k: _text(v) for k, v in values.items()}))
                    pending = []
                    if len(batch) >= BATCH:
                        yield batch, None
                        batch = []
        except Exception as e:  # noqa: BLE001 - pymysql's errors
            if "Could not find first log file" in str(e) or "1236" in str(e):
                raise RuntimeError(
                    f"MySQL no longer has the binary log at {file} (removed after binlog_expire_logs_seconds): "
                    "Reset the job to take a new snapshot") from None
            raise
        finally:
            stream.close()
        if batch:
            yield batch, None

    def commit(self, marker) -> None:
        pass

    def resume(self, start: str) -> str:
        """Where the next pass reads from: after the last commit read, not the oldest table position."""
        return max(start, self.scanned) if self.scanned else start


# ------------------------------------------------------------ PostgreSQL: logical decoding
def _lsn(text: str) -> int:
    hi, lo = text.split("/")
    return (int(hi, 16) << 32) + int(lo, 16)


def _pg_position(lsn: int, row: int | None = None) -> str:
    return f"{lsn:020d}:" + (f"{row:08d}" if row is not None else SNAPSHOT_SUFFIX)


def slot_name(job: str) -> str:
    return "prooflix_" + re.sub(r"[^a-z0-9_]", "_", job.lower())[:50]


# test_decoding's lines: table <schema>.<table>: <OP>: <name>[<type>]:<value> ...
_ROW = re.compile(r"^table (?P<table>.+?): (?P<op>INSERT|UPDATE|DELETE): (?P<data>.*)$", re.S)
_COLUMN = re.compile(r"""(?P<name>"(?:[^"]|"")*"|[^\s\[]+)\[(?P<type>.*?)\]:(?P<value>'(?:[^']|'')*'|\S+)""")
_COMMIT_AT = re.compile(r"\(at (?P<at>[^)]+)\)")


def _unquote_name(n: str) -> str:
    return n[1:-1].replace('""', '"') if n.startswith('"') else n


def parse_test_decoding(line: str) -> tuple[str, str, str, dict] | None:
    """(schema, table, op, values) of a row change line, or None for BEGIN / COMMIT."""
    m = _ROW.match(line)
    if not m:
        return None
    data = m["data"]
    if data.startswith("old-key:") or " new-tuple: " in data:
        data = data.split("new-tuple: ", 1)[1] if "new-tuple: " in data else data[len("old-key:"):]
    values = {}
    if data.strip() != "(no-tuple-data)":
        for c in _COLUMN.finditer(data):
            v = c["value"]
            if v == "null":
                value = None
            elif v == "unchanged-toast-datum":
                continue  # a large value the update didn't change: not in the log
            elif v.startswith("'"):
                value = v[1:-1].replace("''", "'")
            else:
                value = v
            values[_unquote_name(c["name"])] = value
    schema, _, table = m["table"].partition(".")
    # a quoted name keeps its quotes in test_decoding: "My Schema"."My Table"
    if m["table"].startswith('"'):
        parts = re.findall(r'"(?:[^"]|"")*"|[^.]+', m["table"])
        schema, table = (_unquote_name(p) for p in parts[:2])
    return schema, _unquote_name(table), m["op"].lower(), values


def _pg_time(text: str) -> datetime | None:
    try:
        t = datetime.fromisoformat(text.strip().replace(" ", "T", 1))
    except ValueError:
        return None
    return t.astimezone(timezone.utc) if t.tzinfo else t.replace(tzinfo=timezone.utc)


class PgLog:
    def __init__(self, conn: dict, job: str):
        self.conn, self.slot = conn, slot_name(job)

    def _db(self):
        import pg8000.dbapi

        db = pg8000.dbapi.connect(host=self.conn["host"], port=int(self.conn["port"]), database=self.conn["database"],
                                  user=self.conn["user"], password=self.conn["password"], timeout=60)
        db.autocommit = True
        return db

    def _one(self, sql: str, *args):
        db = self._db()
        try:
            cur = db.cursor()
            cur.execute(sql, args)
            return cur.fetchone()
        finally:
            db.close()

    def prepare(self, resnapshot: bool) -> bool:
        """Create the job's slot when missing (or on a Reset). True when created: every table needs a snapshot."""
        exists = self._one("SELECT count(*) FROM pg_replication_slots WHERE slot_name = %s", self.slot)[0]
        if exists and resnapshot:
            self._one("SELECT pg_drop_replication_slot(%s)", self.slot)
            exists = 0
        if exists:
            return False
        self._one("SELECT lsn FROM pg_create_logical_replication_slot(%s, 'test_decoding')", self.slot)
        return True

    def earliest(self, since: datetime | None) -> str:
        raise RuntimeError("PostgreSQL can't replay its log between two dates: the job's replication slot keeps only "
                           "the changes not read yet. Reset the job to take a new snapshot instead")

    def current(self) -> str:
        return _pg_position(_lsn(self._one("SELECT pg_current_wal_lsn()::text")[0]))

    def changes(self, start: str, tables: set[tuple[str, str]]):
        """Committed changes in the slot, a batch at a time; each batch is marked with its last commit's LSN."""
        while True:
            db = self._db()
            try:
                cur = db.cursor()
                cur.execute("SELECT lsn::text, data FROM pg_logical_slot_peek_changes(%s, NULL, %s, "
                            "'include-timestamp', 'on', 'skip-empty-xacts', 'on')", (self.slot, BATCH))
                rows = cur.fetchall()
            finally:
                db.close()
            if not rows:
                return
            batch, pending, last = [], [], None
            for lsn, data in rows:
                if data.startswith("BEGIN"):
                    pending = []
                elif data.startswith("COMMIT"):
                    end = _lsn(lsn)
                    at = (m := _COMMIT_AT.search(data)) and _pg_time(m["at"])
                    for i, (schema, table, op, values) in enumerate(pending):
                        batch.append((schema, table, op, _pg_position(end, i), at, values))
                    pending, last = [], lsn
                elif (parsed := parse_test_decoding(data)) is not None and parsed[:2] in tables:
                    pending.append(parsed)
            if last is None:
                return
            yield batch, last
            if len(rows) < BATCH:
                return

    def resume(self, start: str) -> str:
        return start  # the slot remembers where it is

    def commit(self, marker) -> None:
        """Let PostgreSQL free the log up to the last applied commit."""
        if marker:
            self._one("SELECT pg_replication_slot_advance(%s, %s::pg_lsn)", self.slot, marker)


def drop_slot(conn: dict, job: str) -> None:
    """Drop a deleted job's PostgreSQL slot (a slot keeps the database's log until dropped). Best effort."""
    if conn.get("kind") != "postgresql":
        return
    try:
        log = PgLog(conn, job)
        log._one("SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name = %s", log.slot)
    except Exception:  # noqa: BLE001 - the database may be gone; the slot then goes with it
        pass


# ------------------------------------------------------------ SQL Server: change tables
ZERO_LSN = "0" * 20


def _mssql_position(lsn: bytes | None, seqval: bytes | None = None, row: int | None = None) -> str:
    """lsn and seqval as 20 hex digits each (they sort as text); the snapshot's ends with ~."""
    head = bytes(lsn).hex() if lsn else ZERO_LSN
    if seqval is None:
        return f"{head}:{SNAPSHOT_SUFFIX}"
    return f"{head}:{bytes(seqval).hex()}:{row:08d}"


def _lsn_sql(lsn: bytes) -> str:
    """An LSN as a binary literal (pytds would send bytes as text); only hex digits come out."""
    return "0x" + bytes(lsn).hex()


def _mssql_name(name: str) -> str:
    return "[" + name.replace("]", "]]") + "]"


class MsSqlLog:
    """Reads the change tables SQL Server's capture job (SQL Server Agent) fills from the transaction log."""

    def __init__(self, conn: dict, job: str):
        self.conn = conn
        self.scanned: str | None = None  # the highest LSN read: where the next pass can start
        self.position_of = None  # (schema, table) -> the table's own position (set by run)
        self.replay = False  # a replay reads what the change tables still have, without the cleanup check

    def _db(self):
        import pytds

        return pytds.connect(server=self.conn["host"], port=int(self.conn["port"]), database=self.conn["database"],
                             user=self.conn["user"], password=self.conn["password"], login_timeout=10, timeout=120,
                             autocommit=True)

    def prepare(self, resnapshot: bool) -> bool:
        return False  # SQL Server keeps the change tables itself: nothing to create

    def earliest(self, since: datetime | None) -> str:
        """A replay's start: the first change at or after `since` (the oldest change kept when None)."""
        self.replay = True
        if since is None:
            return _mssql_position(bytes.fromhex(ZERO_LSN))
        db = self._db()
        try:
            cur = db.cursor()
            cur.execute("SELECT DATEDIFF(minute, GETUTCDATE(), GETDATE())")
            local = since.astimezone(timezone.utc).replace(tzinfo=None) + timedelta(minutes=int(cur.fetchone()[0] or 0))
            cur.execute("SELECT sys.fn_cdc_map_time_to_lsn('smallest greater than or equal', %s)", (local,))
            lsn = cur.fetchone()[0]
            if lsn is None:  # nothing committed since then
                cur.execute("SELECT sys.fn_cdc_get_max_lsn()")
                lsn = cur.fetchone()[0]
            return _mssql_position(bytes(lsn)) if lsn else _mssql_position(bytes.fromhex(ZERO_LSN))
        finally:
            db.close()

    def current(self) -> str:
        db = self._db()
        try:
            cur = db.cursor()
            cur.execute("SELECT is_cdc_enabled FROM sys.databases WHERE name = DB_NAME()")
            if not cur.fetchone()[0]:
                raise RuntimeError(f"change data capture is off for the database {self.conn['database']}: "
                                   "run EXEC sys.sp_cdc_enable_db (see Prepare the database)")
            cur.execute("SELECT sys.fn_cdc_get_max_lsn()")
            return _mssql_position(cur.fetchone()[0])
        finally:
            db.close()

    def _instances(self, cur) -> dict[tuple[str, str], str]:
        """(schema, table) -> its newest capture instance."""
        cur.execute("SELECT s.name, t.name, ct.capture_instance FROM cdc.change_tables ct "
                    "JOIN sys.tables t ON t.object_id = ct.source_object_id "
                    "JOIN sys.schemas s ON s.schema_id = t.schema_id ORDER BY ct.create_date")
        return {(r[0], r[1]): r[2] for r in cur.fetchall()}

    def changes(self, start: str, tables: set[tuple[str, str]]):
        """Committed changes after `start` (inclusive of its LSN), a batch at a time."""
        db = self._db()
        try:
            cur = db.cursor()
            instances = self._instances(cur)
            missing = sorted(f"{s}.{t}" for s, t in tables if (s, t) not in instances)
            if missing:
                raise RuntimeError(
                    "change data capture is off for " + ", ".join(missing) + ": enable it with EXEC "
                    "sys.sp_cdc_enable_table @source_schema = N'<schema>', @source_name = N'<table>', "
                    "@role_name = NULL (see Prepare the database), then Reset the job")
            cur.execute("SELECT sys.fn_cdc_get_max_lsn(), DATEDIFF(minute, GETUTCDATE(), GETDATE())")
            to_lsn, offset = cur.fetchone()
            if to_lsn is None:
                return  # the capture job hasn't run yet
            shift = timedelta(minutes=int(offset or 0))  # the change times are the server's local time
            from_lsn = bytes.fromhex(start.split(":")[0])
            batch = []
            for (schema, table) in sorted(tables):
                instance = instances[(schema, table)]
                cur.execute("SELECT sys.fn_cdc_get_min_lsn(%s)", (instance,))
                low = cur.fetchone()[0]
                begin = max(from_lsn, bytes(low)) if low else from_lsn
                if begin > bytes(to_lsn):
                    continue
                own = self.position_of(schema, table) if self.position_of else start
                if not self.replay and low and own.split(":")[0] < bytes(low).hex() and own.split(":")[0] != ZERO_LSN:
                    # the cleanup job removed changes this table hasn't applied yet
                    cur.execute(f"SELECT sys.fn_cdc_decrement_lsn({_lsn_sql(low)})")
                    if own.split(":")[0] < bytes(cur.fetchone()[0]).hex():
                        raise RuntimeError(
                            f"SQL Server no longer has the changes of {schema}.{table} after {own} (removed by its "
                            "cleanup job, after 3 days by default): Reset the job to take a new snapshot")
                cur.execute(
                    f"SELECT c.*, sys.fn_cdc_map_lsn_to_time(c.__$start_lsn) AS __$committed_at "
                    f"FROM cdc.{_mssql_name('fn_cdc_get_all_changes_' + instance)}"
                    f"({_lsn_sql(begin)}, {_lsn_sql(to_lsn)}, N'all') c ORDER BY c.__$start_lsn, c.__$seqval")
                names = [d[0] for d in cur.description]
                last, row = None, 0
                while rows := cur.fetchmany(5_000):
                    for r in rows:
                        rec = dict(zip(names, r))
                        key = (bytes(rec["__$start_lsn"]), bytes(rec["__$seqval"]))
                        row = row + 1 if key == last else 0
                        last = key
                        op = {1: "delete", 2: "insert", 4: "update"}.get(int(rec["__$operation"]))
                        if op is None:
                            continue  # 3: an update's old values ('all' doesn't return them)
                        at = rec["__$committed_at"]
                        at = (at - shift).replace(tzinfo=timezone.utc) if at is not None else None
                        values = {k: _text(v) for k, v in rec.items() if not k.startswith("__$")}
                        batch.append((schema, table, op, _mssql_position(key[0], key[1], row), at, values))
                    if len(batch) >= BATCH:
                        yield batch, None
                        batch = []
            self.scanned = _mssql_position(bytes(to_lsn))
            if batch:
                yield batch, None
        finally:
            db.close()

    def commit(self, marker) -> None:
        pass  # SQL Server's cleanup job removes old changes by age, not by what was read

    def resume(self, start: str) -> str:
        return max(start, self.scanned) if self.scanned else start


# ------------------------------------------------------------ bronze
def _position(rt, spark, ref) -> str | None:
    from pyspark.sql import functions as F

    if not rt.table_exists(spark, ref):
        return None
    df = spark.read.table(ref.name)
    if "_change_position" not in df.columns:
        return None
    return df.agg(F.max("_change_position")).first()[0]


def _check_ours(rt, spark, ref, connection: str, target: str) -> None:
    """Refuse a bronze table another pipeline writes: a snapshot would replace its rows."""
    if rt.table_exists(spark, ref) and "_change_position" not in spark.read.table(ref.name).columns:
        raise ValueError(
            f"bronze.{target} exists and another pipeline writes it (it has no _change_position column, so no "
            f"CDC job made it). Give this table another bronze name in the job, such as {connection}_{target}")


def _snapshot(rt, spark, conn, kind, source, columns, ref, tag, position) -> int:
    from pyspark.sql import functions as F
    from pyspark.sql import types as T

    df = read(spark, conn, select_sql(kind, source, columns))
    df = (df.withColumn("_source_table", F.lit(tag)).withColumn("_change_op", F.lit("snapshot"))
          .withColumn("_change_position", F.lit(position))
          .withColumn("_changed_at", F.lit(None).cast(T.TimestampType()))
          .withColumn("_deleted", F.lit(False)).withColumn("_ingested_at", F.current_timestamp()))
    return rt.overwrite(df, ref)


def _apply(spark, ref, keys: list[str], changes: list[tuple], tag: str, only_newer: bool = False) -> dict:
    """Merge changes [(op, position, at, values)] into the table by its keys; the newest change of a key wins.
    only_newer (a replay): a key's row in bronze is changed only by a change newer than it."""
    from pyspark.sql import Window
    from pyspark.sql import functions as F
    from pyspark.sql import types as T

    target = spark.read.table(ref.name).schema
    data = [f for f in target.fields if f.name not in META]
    names = [f.name for f in data]
    rows = [tuple(values.get(n) for n in names) + (op, pos, at) for op, pos, at, values in changes]
    schema = T.StructType([T.StructField(n, T.StringType()) for n in names] + [
        T.StructField("_change_op", T.StringType()), T.StructField("_change_position", T.StringType()),
        T.StructField("_changed_at", T.TimestampType())])
    df = spark.createDataFrame(rows, schema)
    df = df.select(*[F.col(f.name).cast(f.dataType).alias(f.name) for f in data], "_change_op", "_change_position",
                   "_changed_at")
    newest = Window.partitionBy(*keys).orderBy(F.col("_change_position").desc())
    df = (df.withColumn("_rn", F.row_number().over(newest)).where("_rn = 1").drop("_rn")
          .withColumn("_source_table", F.lit(tag)).withColumn("_deleted", F.col("_change_op") == "delete")
          .withColumn("_ingested_at", F.current_timestamp()))
    view = f"cdc_src_{uuid.uuid4().hex}"
    df.createOrReplaceTempView(view)
    q = lambda name: "`" + name.replace("`", "``") + "`"  # noqa: E731
    on = " AND ".join(f"t.{q(k)} <=> s.{q(k)}" for k in keys)
    meta = ["_source_table", "_change_op", "_change_position", "_changed_at", "_deleted", "_ingested_at"]
    every = names + meta
    newer = " AND s._change_position > t._change_position" if only_newer else ""
    try:
        res = spark.sql(
            f"MERGE INTO {ref.name} t USING {view} s ON {on} "
            f"WHEN MATCHED{newer} AND s._change_op = 'delete' THEN UPDATE SET "
            + ", ".join(f"t.{c} = s.{c}" for c in meta)
            + f" WHEN MATCHED{newer} THEN UPDATE SET " + ", ".join(f"t.{q(c)} = s.{q(c)}" for c in every)
            + " WHEN NOT MATCHED AND s._change_op <> 'delete' THEN INSERT ("
            + ", ".join(q(c) for c in every) + ") VALUES (" + ", ".join(f"s.{q(c)}" for c in every) + ")"
        ).first()
    finally:
        spark.catalog.dropTempView(view)
    stats = res.asDict() if res is not None else {}
    return {"updated": int(stats.get("num_updated_rows", 0)), "inserted": int(stats.get("num_inserted_rows", 0))}


def _day(value) -> date | None:
    if value in (None, ""):
        return None
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def _replay(reader, rt, spark, catalog, connection: str, tables: list[dict], first: date | None,
            last: date | None, log) -> dict:
    """Read the log's changes committed from `first` to `last` (both included) again, filling in what bronze
    is missing: a change is applied only if it is newer than its key's row and not past the table's position."""
    since = datetime.combine(first, time(), timezone.utc) if first else None
    until = datetime.combine(last + timedelta(days=1), time(), timezone.utc) if last else None
    log(f"{connection}: replaying the change log from {first or 'its start'} to {last or 'now'}")
    by_source, positions, out = {}, {}, {}
    for t in tables:
        schema, _, name = t["source"].partition(".")
        ref = catalog.table(SCHEMA, t["target"])
        _check_ours(rt, spark, ref, connection, t["target"])
        pos = _position(rt, spark, ref)
        if pos is None:
            log(f"{t['source']}: skipped, no snapshot in bronze yet (run the job first)")
            continue
        by_source[(schema, name)] = t
        positions[t["target"]] = pos
        out[t["target"]] = {"inserted": 0, "updated": 0, "deleted": 0, "read": 0}
    if not by_source:
        return {"tables": out, "rows": 0, "connection": connection, "schema": SCHEMA}
    start = reader.earliest(since)
    reader.since, reader.until = since, until
    for batch, _marker in reader.changes(start, set(by_source)):  # never committed: the normal runs' position stays
        grouped: dict[str, list] = {}
        for schema, name, op, pos, at, values in batch:
            t = by_source[(schema, name)]
            if at is None or (since and at < since) or (until and at >= until) or pos > positions[t["target"]]:
                continue
            grouped.setdefault(t["target"], []).append((op, pos, at, values))
        for target, changes in grouped.items():
            t = next(x for x in tables if x["target"] == target)
            m = _apply(spark, catalog.table(SCHEMA, target), list(t["keys"]), changes, f"{connection}:{t['source']}",
                       only_newer=True)
            out[target]["read"] += len(changes)
            out[target]["deleted"] += sum(1 for c in changes if c[0] == "delete")
            out[target]["inserted"] += m["inserted"]
            out[target]["updated"] += m["updated"]
    for t in tables:
        if (s := out.get(t["target"])) is not None:
            log(f"{t['source']} -> bronze.{t['target']}: {s['read']:,} changes in the range, {s['inserted']:,} "
                f"added and {s['updated']:,} changed in bronze (the rest were there already)")
    return {"tables": out, "rows": sum(s["inserted"] + s["updated"] for s in out.values()),
            "connection": connection, "schema": SCHEMA, "from_date": first and first.isoformat(),
            "to_date": last and last.isoformat()}


def run(connection: str, tables: list[dict], resnapshot=False, continuous=False, start_date: str | None = None,
        from_date: str | None = None, to_date: str | None = None, ctx=None) -> dict:
    if ctx is None:
        raise RuntimeError("prooflix.tasks.cdc_ingest runs as a Prooflix task (it needs ctx.connection)")
    log = ctx.log
    conn = ctx.connection(connection)
    kind = conn["kind"]
    if kind not in READERS:
        raise ValueError(f"change data capture supports MySQL, PostgreSQL and SQL Server, not {kind}")
    resnapshot, continuous = _truthy(resnapshot), _truthy(continuous)
    stopping = getattr(ctx, "stopping", lambda: False)
    rt = workspace_runtime()
    spark = rt.get_spark(ctx)
    catalog = rt.tenant_catalog(ctx, schemas=(SCHEMA,))
    reader = READERS[kind](conn, ctx.pipeline)
    first, last = _day(from_date), _day(to_date)
    if first or last:
        if first and last and last < first:
            raise ValueError(f"to_date {last} is before from_date {first}")
        return _replay(reader, rt, spark, catalog, connection, tables, first, last, log)
    log(f"{connection}: {kind} change log" + (" (Reset: new snapshots)" if resnapshot else ""))
    if reader.prepare(resnapshot) and not resnapshot:
        log(f"created the replication slot {reader.slot}: taking a snapshot of every table")
        resnapshot = True

    by_source, positions, out = {}, {}, {}
    for t in tables:
        schema, _, name = t["source"].partition(".")
        ref = catalog.table(SCHEMA, t["target"])
        _check_ours(rt, spark, ref, connection, t["target"])
        by_source[(schema, name)] = t
        pos = None if resnapshot else _position(rt, spark, ref)
        if pos is None:
            pos = reader.current()
            rows = _snapshot(rt, spark, conn, kind, t["source"], list(t.get("columns") or []), ref,
                             f"{connection}:{t['source']}", pos)
            log(f"{t['source']} -> {ref.name}: snapshot, {rows:,} rows")
        positions[t["target"]] = pos
        out[t["target"]] = {"inserted": 0, "updated": 0, "deleted": 0}

    if hasattr(reader, "position_of"):
        reader.position_of = lambda schema, name: positions[by_source[(schema, name)]["target"]]

    def one_pass(start: str) -> int:
        """Apply what the log has after `start`; returns how many changes were applied."""
        applied = 0
        for batch, marker in reader.changes(start, set(by_source)):
            grouped: dict[str, list] = {}
            for schema, name, op, pos, at, values in batch:
                t = by_source[(schema, name)]
                if pos > positions[t["target"]]:  # not applied yet (a rerun reads some changes again)
                    grouped.setdefault(t["target"], []).append((op, pos, at, values))
            for target, changes in grouped.items():
                t = next(x for x in tables if x["target"] == target)
                m = _apply(spark, catalog.table(SCHEMA, target), list(t["keys"]), changes,
                           f"{connection}:{t['source']}")
                out[target]["deleted"] += sum(1 for c in changes if c[0] == "delete")
                out[target]["inserted"] += m["inserted"]
                out[target]["updated"] += m["updated"]
                positions[target] = max(positions[target], max(c[1] for c in changes))
                applied += len(changes)
            reader.commit(marker)
            if stopping():
                break
        return applied

    start = min(positions.values())
    if continuous:
        log(f"continuous: reading the change log every {POLL_SECONDS} s until the job is stopped")
    while True:
        applied = one_pass(start)
        if not continuous or stopping():
            break
        if applied:
            log(f"applied {applied:,} changes")
        start = reader.resume(start)
        if ctx.wait(POLL_SECONDS):
            break
    if continuous:
        log("stopped")
    for t in tables:
        s = out[t["target"]]
        log(f"{t['source']} -> bronze.{t['target']}: {s['inserted']:,} added, {s['updated']:,} changed "
            f"({s['deleted']:,} of them deletes, flagged)")
    return {"tables": out, "rows": sum(s["inserted"] + s["updated"] for s in out.values()),
            "connection": connection, "schema": SCHEMA}


READERS = {"mysql": MySqlLog, "postgresql": PgLog, "sqlserver": MsSqlLog}
