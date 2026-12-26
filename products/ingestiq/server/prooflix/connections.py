"""Connections that ingestion jobs read from (the Ingestion tab) and database exports write to (Exports).

A connection is a relational database (Oracle, SQL Server, MySQL or PostgreSQL), a
Kafka cluster (``family`` "stream") or a bucket of cloud object storage (``family`` "storage": S3,
Azure Blob / ADLS, Google Cloud Storage; see ``storage.py``), or ClickHouse (``family`` "warehouse"),
which exports write to and nothing reads from. Each type asks for its own fields (``KINDS``): Oracle connects to a service name
or a SID, SQL Server has encryption settings, MySQL and PostgreSQL a database.
Connections are server-wide and kept in ``PROOFLIX_HOME/connections.json``
(readable by the server's user only), never in the workspace, so passwords don't
end up in git. A pipeline names a connection (``connection: bankdb``) and its
task asks for the details with ``ctx.connection("bankdb")``, which include the
JDBC URL and driver class Spark reads with.

Listing a database's tables and columns (to pick what to ingest) uses small
pure-Python drivers, so no database client has to be installed: pg8000, PyMySQL,
python-oracledb (thin mode) and python-tds. The ingestion itself runs in Spark
over JDBC. Kafka topics are listed with kafka-python (``topics``).

Change data capture reads a database's change log, which has to be turned on in the
database first; ``cdc_check`` says what is ready and what is missing (MySQL: the
binlog; PostgreSQL: logical decoding).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

CONNECTIONS_FILE = "connections.json"
NAME_PATTERN = r"^[a-z][a-z0-9_]*$"
MASK = "********"
TIMEOUT = 10  # seconds to connect


class ConnectionsFileError(RuntimeError):
    """connections.json exists but can't be read: refuse rather than treat it as empty."""


class DatabaseUnreachable(RuntimeError):
    """The database can't be reached or listed; the message says why."""


@dataclass(frozen=True)
class FieldSpec:
    """One field of a connection form."""

    key: str
    label: str
    type: str = "text"  # text | number | password | select | bool
    default: object = None
    required: bool = True
    options: tuple[tuple[str, str], ...] = ()  # (value, label) for "select"
    help: str | None = None


_HOST = FieldSpec("host", "Host", help="Name or IP address the Prooflix server reaches the database at")
_USER = FieldSpec("user", "User", help="A read-only user is enough to ingest; exports need one that may create tables")
_PASSWORD = FieldSpec("password", "Password", "password", required=False)


def _port(default: int) -> FieldSpec:
    return FieldSpec("port", "Port", "number", default)


@dataclass(frozen=True)
class Kind:
    kind: str
    label: str
    driver: str  # JDBC driver class ("" for Kafka)
    fields: tuple[FieldSpec, ...]
    jdbc_url: Callable[["Connection"], str]  # Kafka: the bootstrap server, host:port
    watermark: Callable[[str, int | None], bool]  # (column type, scale) -> can mark new rows
    family: str = "database"  # database | stream | storage | warehouse (exports only)
    cdc: bool = False  # Database CDC can read its change log (MySQL binlog, PostgreSQL logical decoding)

    @property
    def has_database(self) -> bool:
        return any(f.key == "database" for f in self.fields)


_DATE_TIME = re.compile(r"^(DATE|TIMESTAMP.*|DATETIME.*|SMALLDATETIME)$")
_INTEGER = re.compile(r"^(TINYINT|SMALLINT|MEDIUMINT|INT|INTEGER|BIGINT)(\(\d+\))?( UNSIGNED)?$")


def _generic_watermark(t: str, scale: int | None) -> bool:
    return bool(_DATE_TIME.match(t) or _INTEGER.match(t))


def _sqlserver_watermark(t: str, scale: int | None) -> bool:
    if t == "TIMESTAMP":  # SQL Server's timestamp is rowversion, a binary counter
        return False
    return t in ("DATE", "DATETIME", "DATETIME2", "SMALLDATETIME", "DATETIMEOFFSET") or bool(_INTEGER.match(t))


def _oracle_watermark(t: str, scale: int | None) -> bool:
    return t == "DATE" or t.startswith("TIMESTAMP") or (t in ("NUMBER", "INTEGER") and scale == 0)


def _oracle_url(c: "Connection") -> str:
    if c.options.get("connect_by") == "sid":
        return f"jdbc:oracle:thin:@{c.host}:{c.port}:{c.database}"
    return f"jdbc:oracle:thin:@//{c.host}:{c.port}/{c.database}"


def _sqlserver_url(c: "Connection") -> str:
    encrypt = "true" if c.options.get("encrypt", True) else "false"
    trust = "true" if c.options.get("trust_server_certificate", False) else "false"
    return (f"jdbc:sqlserver://{c.host}:{c.port};databaseName={c.database};"
            f"encrypt={encrypt};trustServerCertificate={trust}")


KINDS: dict[str, Kind] = {
    k.kind: k
    for k in (
        Kind("oracle", "Oracle", "oracle.jdbc.OracleDriver", (
            _HOST, _port(1521),
            FieldSpec("connect_by", "Connect with", "select", "service",
                      options=(("service", "Service name"), ("sid", "SID"))),
            FieldSpec("database", "Service name or SID", help="e.g. FREEPDB1, ORCLPDB1 or ORCL"),
            _USER, _PASSWORD,
        ), _oracle_url, _oracle_watermark),
        Kind("sqlserver", "SQL Server", "com.microsoft.sqlserver.jdbc.SQLServerDriver", (
            _HOST, _port(1433), FieldSpec("database", "Database"), _USER, _PASSWORD,
            FieldSpec("encrypt", "Encrypt the connection", "bool", True, required=False),
            FieldSpec("trust_server_certificate", "Trust the server certificate", "bool", False, required=False,
                      help="Accept a self-signed certificate (test servers)"),
        ), _sqlserver_url, _sqlserver_watermark, cdc=True),
        Kind("mysql", "MySQL", "org.mariadb.jdbc.Driver", (
            _HOST, _port(3306), FieldSpec("database", "Database"), _USER, _PASSWORD,
            # MariaDB's driver (LGPL; MySQL's own is GPL). The URL stays jdbc:mysql, which Spark picks MySQL's
            # quoting and types by, and the driver accepts with this setting
        ), lambda c: f"jdbc:mysql://{c.host}:{c.port}/{c.database}?permitMysqlScheme", _generic_watermark, cdc=True),
        Kind("postgresql", "PostgreSQL", "org.postgresql.Driver", (
            _HOST, _port(5432), FieldSpec("database", "Database"), _USER, _PASSWORD,
        ), lambda c: f"jdbc:postgresql://{c.host}:{c.port}/{c.database}", _generic_watermark, cdc=True),
        Kind("kafka", "Kafka", "", (
            FieldSpec("host", "Bootstrap server", help="One broker of the cluster; the others are found from it"),
            _port(9092),
            FieldSpec("security_protocol", "Security", "select", "PLAINTEXT", options=(
                ("PLAINTEXT", "None (PLAINTEXT)"), ("SSL", "TLS (SSL)"),
                ("SASL_PLAINTEXT", "User and password (SASL_PLAINTEXT)"),
                ("SASL_SSL", "User and password over TLS (SASL_SSL)"))),
            FieldSpec("sasl_mechanism", "SASL mechanism", "select", "PLAIN", required=False, options=(
                ("PLAIN", "PLAIN"), ("SCRAM-SHA-256", "SCRAM-SHA-256"), ("SCRAM-SHA-512", "SCRAM-SHA-512")),
                help="Used with SASL security only"),
            FieldSpec("user", "User", required=False, help="With SASL security only"),
            _PASSWORD,
        ), lambda c: f"{c.host}:{c.port}", lambda t, s: False, family="stream"),
        # over its HTTP interface (clickhouse.py), not JDBC
        Kind("clickhouse", "ClickHouse", "", (
            _HOST, FieldSpec("port", "HTTP port", "number", 8123, help="8123, or 8443 with TLS"),
            FieldSpec("use_tls", "Use TLS (https)", "bool", False, required=False),
            FieldSpec("database", "Database", default="default"),
            FieldSpec("user", "User", default="default", help="A user that may create tables in the database"),
            _PASSWORD,
        ), lambda c: f"{'https' if c.options.get('use_tls') else 'http'}://{c.host}:{c.port}",
             lambda t, s: False, family="warehouse"),
        # cloud object storage (storage.py): one bucket or container; the files are read by object_ingest
        Kind("s3", "Amazon S3", "", (
            FieldSpec("host", "Endpoint", default="s3.amazonaws.com",
                      help="s3.amazonaws.com for AWS; the host of an S3-compatible store (MinIO, R2) otherwise"),
            _port(443),
            FieldSpec("use_tls", "Use TLS (https)", "bool", True, required=False),
            FieldSpec("region", "Region", default="us-east-1", required=False, help="AWS: the bucket's region"),
            FieldSpec("database", "Bucket"),
            FieldSpec("user", "Access key ID", required=False,
                      help="A key that may list and read the bucket (s3:ListBucket, s3:GetObject)"),
            FieldSpec("password", "Secret access key", "password", required=False),
        ), lambda c: f"s3://{c.database}", lambda t, s: False, family="storage"),
        Kind("azure", "Azure Blob / ADLS", "", (
            FieldSpec("host", "Blob endpoint", help="<account>.blob.core.windows.net (or an emulator's host)"),
            _port(443),
            FieldSpec("use_tls", "Use TLS (https)", "bool", True, required=False),
            FieldSpec("database", "Container"),
            FieldSpec("user", "Storage account"),
            FieldSpec("password", "Account key", "password", required=False,
                      help="Read access is enough; keep it as a secret"),
        ), lambda c: f"abfs://{c.database}@{c.user}", lambda t, s: False, family="storage"),
        Kind("gcs", "Google Cloud Storage", "", (
            FieldSpec("host", "Endpoint", default="storage.googleapis.com",
                      help="storage.googleapis.com, or an emulator's host"),
            _port(443),
            FieldSpec("use_tls", "Use TLS (https)", "bool", True, required=False),
            FieldSpec("database", "Bucket"),
            FieldSpec("password", "Service account key (JSON)", "password", required=False,
                      help="Paste the key file's JSON; a role with storage.objects.list and get is enough"),
        ), lambda c: f"gs://{c.database}", lambda t, s: False, family="storage"),
    )
}
EXPORT_FAMILIES = ("database", "warehouse")  # what db_exports.py can write to
OPTION_KEYS = {"connect_by", "encrypt", "trust_server_certificate", "security_protocol", "sasl_mechanism", "region",
               "use_tls"}


# what a host and a database / service name may contain: nothing that adds JDBC URL
# options (?, ;, &, =, /), which could turn on driver features such as MySQL's
# allowLoadLocalInfile and make the server send its files to a database it is pointed at
HOST_PATTERN = re.compile(r"^(?:[A-Za-z0-9](?:[A-Za-z0-9.-]{0,252})|\[[0-9A-Fa-f:.]+\])$")
DATABASE_PATTERN = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.$#-]{0,127}$")


def check_address(host: str, database: str, has_database: bool = True) -> None:
    if not HOST_PATTERN.match(host or ""):
        raise ValueError("host: a host name or IP address only (no port, path or options)")
    if has_database and not DATABASE_PATTERN.match(database or ""):
        raise ValueError("database: letters, digits and _ . $ # - only (no options)")


@dataclass
class Connection:
    name: str
    kind: str
    host: str
    port: int
    database: str
    user: str
    password: str = ""
    options: dict = field(default_factory=dict)  # per-kind settings: connect_by, encrypt, ...

    @property
    def driver(self) -> str:
        return KINDS[self.kind].driver

    @property
    def jdbc_url(self) -> str:
        check_address(self.host, self.database, KINDS[self.kind].has_database)  # also for ones saved before
        return KINDS[self.kind].jdbc_url(self)

    def for_task(self) -> dict:
        """What a task gets from ctx.connection(name)."""
        return {**asdict(self), "driver": self.driver, "jdbc_url": self.jdbc_url}

    def public(self) -> dict:
        return {**asdict(self), "password": MASK if self.password else "", "jdbc_url": self.jdbc_url}


def kinds_for_client() -> list[dict]:
    return [{"kind": k.kind, "label": k.label, "family": k.family, "cdc": k.cdc, "fields": [asdict(f) for f in k.fields]}
            for k in KINDS.values()]


class ConnectionStore:
    """The connections in ``<home>/connections.json`` (in memory when home is None)."""

    def __init__(self, home: Path | None):
        self.file = home / CONNECTIONS_FILE if home is not None else None
        self._memory: dict[str, dict] = {}
        self._lock = threading.RLock()  # every read-modify-write of the file

    def _read(self) -> dict[str, dict]:
        """The saved connections; {} only when there is no file. A file that exists but
        can't be read raises (fail closed): saving then never writes over the passwords in it."""
        if self.file is None:
            return dict(self._memory)
        try:
            data = json.loads(self.file.read_text())
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            raise ConnectionsFileError("The connections file can't be read; fix or restore it (see the server log)") from e
        if not isinstance(data, dict) or not all(isinstance(v, dict) for v in data.values()):
            raise ConnectionsFileError("The connections file isn't valid; fix or restore it (see the server log)")
        return data

    def _write(self, data: dict[str, dict]) -> None:
        if self.file is None:
            self._memory = dict(data)
            return
        self.file.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.file.parent, prefix=f".{CONNECTIONS_FILE}.")
        os.chmod(tmp, 0o600)  # holds passwords
        with os.fdopen(fd, "w") as f:
            json.dump(dict(sorted(data.items())), f, indent=2)
        os.replace(tmp, self.file)

    def list(self) -> list[Connection]:
        out = []
        for name, values in sorted(self._read().items()):
            try:
                out.append(Connection(name=name, **{k: v for k, v in values.items() if k != "name"}))
            except TypeError:
                continue  # a hand-edited entry with unknown keys
        return out

    def get(self, name: str) -> Connection | None:
        return next((c for c in self.list() if c.name == name), None)

    def save(self, conn: Connection) -> Connection:
        """Add or replace a connection. A password of MASK keeps the saved one."""
        if not re.match(NAME_PATTERN, conn.name):
            raise ValueError("name: lowercase letters, digits and _, starting with a letter")
        if conn.kind not in KINDS:
            raise ValueError(f"type: one of {', '.join(KINDS)}")
        kind = KINDS[conn.kind]
        check_address(conn.host, conn.database, kind.has_database)
        if not kind.has_database:
            conn.database = ""
        if any(f.key == "user" and f.required for f in kind.fields) and not conn.user:
            raise ValueError("user: required")
        if not 0 < int(conn.port) < 65536:
            raise ValueError("port: 1 to 65535")
        allowed = {f.key for f in KINDS[conn.kind].fields} & OPTION_KEYS
        conn.options = {k: v for k, v in conn.options.items() if k in allowed}
        with self._lock:
            data = self._read()
            if conn.password == MASK:
                conn.password = data.get(conn.name, {}).get("password", "")
            values = asdict(conn)
            values.pop("name")
            data[conn.name] = values
            self._write(data)
            return conn

    def delete(self, name: str) -> bool:
        with self._lock:
            data = self._read()
            if data.pop(name, None) is None:
                return False
            self._write(data)
            return True


# ------------------------------------------------------------ browsing
# (schema, table, column, type, numeric scale) of every column of the user's tables
_COLUMNS_SQL = {
    "postgresql": (
        "SELECT table_schema, table_name, column_name, data_type, numeric_scale FROM information_schema.columns "
        "WHERE table_schema NOT IN ('pg_catalog', 'information_schema') AND table_schema NOT LIKE 'pg\\_%' "
        "ORDER BY table_schema, table_name, ordinal_position"
    ),
    "mysql": (
        "SELECT table_schema, table_name, column_name, column_type, numeric_scale FROM information_schema.columns "
        "WHERE table_schema = DATABASE() ORDER BY table_name, ordinal_position"
    ),
    "sqlserver": (
        "SELECT c.TABLE_SCHEMA, c.TABLE_NAME, c.COLUMN_NAME, c.DATA_TYPE, c.NUMERIC_SCALE "
        "FROM INFORMATION_SCHEMA.COLUMNS c JOIN INFORMATION_SCHEMA.TABLES t "
        "ON t.TABLE_SCHEMA = c.TABLE_SCHEMA AND t.TABLE_NAME = c.TABLE_NAME "
        "WHERE c.TABLE_SCHEMA NOT IN ('sys', 'INFORMATION_SCHEMA') "
        "ORDER BY c.TABLE_SCHEMA, c.TABLE_NAME, c.ORDINAL_POSITION"
    ),
    "oracle": (
        "SELECT c.owner, c.table_name, c.column_name, c.data_type, c.data_scale FROM all_tab_columns c "
        "JOIN all_users u ON u.username = c.owner WHERE u.oracle_maintained = 'N' "
        "AND c.table_name NOT LIKE 'BIN$%' ORDER BY c.owner, c.table_name, c.column_id"
    ),
}


# (schema, table, column) of each primary key column, in key order
_PRIMARY_KEY_SQL = {
    "postgresql": (
        "SELECT kcu.table_schema, kcu.table_name, kcu.column_name FROM information_schema.table_constraints tc "
        "JOIN information_schema.key_column_usage kcu ON kcu.constraint_name = tc.constraint_name "
        "AND kcu.constraint_schema = tc.constraint_schema AND kcu.table_name = tc.table_name "
        "WHERE tc.constraint_type = 'PRIMARY KEY' ORDER BY kcu.table_schema, kcu.table_name, kcu.ordinal_position"
    ),
    "mysql": (
        "SELECT table_schema, table_name, column_name FROM information_schema.key_column_usage "
        "WHERE constraint_name = 'PRIMARY' AND table_schema = DATABASE() ORDER BY table_name, ordinal_position"
    ),
    "sqlserver": (
        "SELECT kcu.TABLE_SCHEMA, kcu.TABLE_NAME, kcu.COLUMN_NAME FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc "
        "JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE kcu ON kcu.CONSTRAINT_NAME = tc.CONSTRAINT_NAME "
        "AND kcu.CONSTRAINT_SCHEMA = tc.CONSTRAINT_SCHEMA WHERE tc.CONSTRAINT_TYPE = 'PRIMARY KEY' "
        "ORDER BY kcu.TABLE_SCHEMA, kcu.TABLE_NAME, kcu.ORDINAL_POSITION"
    ),
    "oracle": (
        "SELECT cc.owner, cc.table_name, cc.column_name FROM all_constraints c "
        "JOIN all_cons_columns cc ON cc.owner = c.owner AND cc.constraint_name = c.constraint_name "
        "JOIN all_users u ON u.username = c.owner WHERE c.constraint_type = 'P' AND u.oracle_maintained = 'N' "
        "ORDER BY cc.owner, cc.table_name, cc.position"
    ),
}


def _connect(conn: Connection, wait: int | None = None):
    """A DB-API connection with the pure-Python driver for the kind. ``wait``: seconds a statement may
    take (browsing needs little; an export's last step copies a whole table)."""
    if conn.kind == "postgresql":
        import pg8000.dbapi

        return pg8000.dbapi.connect(host=conn.host, port=int(conn.port), database=conn.database,
                                    user=conn.user, password=conn.password, timeout=wait or TIMEOUT)
    if conn.kind == "mysql":
        import pymysql

        return pymysql.connect(host=conn.host, port=int(conn.port), database=conn.database, user=conn.user,
                               password=conn.password, connect_timeout=TIMEOUT, read_timeout=wait or 60)
    if conn.kind == "sqlserver":
        import pytds

        return pytds.connect(server=conn.host, port=int(conn.port), database=conn.database, user=conn.user,
                             password=conn.password, login_timeout=TIMEOUT, timeout=wait or 60)
    if conn.kind == "oracle":
        import oracledb

        params = {"sid": conn.database} if conn.options.get("connect_by") == "sid" else {"service_name": conn.database}
        return oracledb.connect(user=conn.user, password=conn.password, host=conn.host, port=int(conn.port),
                                tcp_connect_timeout=TIMEOUT, **params)
    raise DatabaseUnreachable(f"unknown database type {conn.kind}")


def _clean(e: Exception, password: str) -> str:
    first = e.args[0] if e.args else None
    if isinstance(first, dict) and "M" in first:  # pg8000
        first = first["M"]
    text = str(first if isinstance(first, str) else e).strip() or type(e).__name__
    if password:
        text = text.replace(password, MASK)  # never show the password
    return text.splitlines()[0][:500]


def describe(conn: Connection) -> list[dict]:
    """The database's tables: [{schema, name, primary_key, columns: [{name, type, watermark}]}]."""
    kind = KINDS[conn.kind]
    try:
        db = _connect(conn)
        try:
            cur = db.cursor()
            cur.execute(_COLUMNS_SQL[conn.kind])
            rows = cur.fetchall()
            cur.execute(_PRIMARY_KEY_SQL[conn.kind])
            keys = cur.fetchall()
        finally:
            db.close()
    except DatabaseUnreachable:
        raise
    except Exception as e:  # noqa: BLE001 - every driver has its own errors
        raise DatabaseUnreachable(_clean(e, conn.password)) from None
    tables: dict[tuple[str, str], dict] = {}
    for schema, table, column, data_type, scale in rows:
        t = tables.setdefault((schema, table), {"schema": schema, "name": table, "primary_key": [], "columns": []})
        shown = str(data_type)
        t["columns"].append({"name": column, "type": shown,
                             "watermark": kind.watermark(shown.upper(), None if scale is None else int(scale))})
    for schema, table, column in keys:
        if (schema, table) in tables:
            tables[(schema, table)]["primary_key"].append(column)
    return list(tables.values())


# ------------------------------------------------------------ Kafka
def kafka_settings(conn: dict) -> dict:
    """kafka-python client settings for a Kafka connection (as ``Connection.for_task()`` gives it)."""
    options = conn.get("options") or {}
    protocol = options.get("security_protocol") or "PLAINTEXT"
    out = {"bootstrap_servers": f"{conn['host']}:{conn['port']}", "security_protocol": protocol,
           "request_timeout_ms": 30_000}
    if protocol.startswith("SASL"):
        out.update(sasl_mechanism=options.get("sasl_mechanism") or "PLAIN",
                   sasl_plain_username=conn.get("user") or "", sasl_plain_password=conn.get("password") or "")
    return out


def topics(conn: Connection) -> list[dict]:
    """The cluster's topics (not Kafka's own): [{name, partitions, messages}], messages as offsets count them."""
    try:
        from kafka import KafkaConsumer, TopicPartition

        consumer = KafkaConsumer(**kafka_settings(conn.for_task()), enable_auto_commit=False)
        try:
            out = []
            for name in sorted(consumer.topics()):
                if name.startswith("__"):
                    continue
                parts = [TopicPartition(name, p) for p in sorted(consumer.partitions_for_topic(name) or [])]
                begin, end = consumer.beginning_offsets(parts), consumer.end_offsets(parts)
                out.append({"name": name, "partitions": len(parts),
                            "messages": sum(end[p] - begin[p] for p in parts)})
            return out
        finally:
            consumer.close()
    except Exception as e:  # noqa: BLE001 - kafka-python's errors, timeouts, DNS
        raise DatabaseUnreachable(_clean(e, conn.password)) from None


# ------------------------------------------------------------ change data capture
def _check(key: str, label: str, ok: bool, detail: str, fix: str | None = None) -> dict:
    return {"key": key, "label": label, "ok": ok, "detail": detail, "fix": None if ok else fix}


def _mysql_checks(cur, user: str) -> list[dict]:
    cur.execute("SHOW VARIABLES WHERE Variable_name IN "
                "('log_bin', 'binlog_format', 'binlog_row_image', 'binlog_expire_logs_seconds')")
    v = {str(k): str(val) for k, val in cur.fetchall()}
    cur.execute("SHOW GRANTS")
    grants = " ".join(str(r[0]).upper() for r in cur.fetchall())
    replication = "ALL PRIVILEGES ON *.*" in grants or ("REPLICATION SLAVE" in grants and "REPLICATION CLIENT" in grants)
    days = int(v.get("binlog_expire_logs_seconds") or 0) / 86400
    return [
        _check("log_bin", "The binary log is on", v.get("log_bin") == "ON", f"log_bin = {v.get('log_bin', '?')}",
               "Start MySQL with the binary log (log_bin, on by default since MySQL 8.0)."),
        _check("binlog_format", "Rows are logged (ROW format)", v.get("binlog_format") == "ROW",
               f"binlog_format = {v.get('binlog_format', '?')}", "SET PERSIST binlog_format = 'ROW';"),
        _check("binlog_row_image", "Whole rows are logged", v.get("binlog_row_image") == "FULL",
               f"binlog_row_image = {v.get('binlog_row_image', '?')}", "SET PERSIST binlog_row_image = 'FULL';"),
        _check("privileges", "The user can read the binary log", replication,
               "REPLICATION SLAVE and REPLICATION CLIENT granted" if replication else "missing replication privileges",
               f"GRANT REPLICATION SLAVE, REPLICATION CLIENT ON *.* TO '{user}'@'%';"),
        _check("retention", "The binary log is kept long enough", days == 0 or days >= 1,
               f"kept {days:g} days" if days else "kept until removed by hand",
               "SET PERSIST binlog_expire_logs_seconds = 604800;  -- 7 days: run the job more often than this"),
    ]


def _postgresql_checks(cur, user: str) -> list[dict]:
    cur.execute("SELECT current_setting('wal_level'), current_setting('max_replication_slots')::int, "
                "(SELECT count(*) FROM pg_replication_slots), "
                "(SELECT rolreplication OR rolsuper FROM pg_roles WHERE rolname = current_user)")
    wal, max_slots, used, replication = cur.fetchone()
    return [
        _check("wal_level", "Logical decoding is on", wal == "logical", f"wal_level = {wal}",
               "ALTER SYSTEM SET wal_level = logical;  -- then restart PostgreSQL"),
        _check("privileges", "The user can read changes", bool(replication),
               "REPLICATION granted" if replication else "the user has no REPLICATION role attribute",
               f'ALTER ROLE "{user}" WITH REPLICATION;'),
        _check("slots", "A replication slot is free", used < max_slots, f"{used} of {max_slots} slots used",
               "ALTER SYSTEM SET max_replication_slots = 10;  -- then restart PostgreSQL"),
    ]


def _sqlserver_checks(cur, user: str) -> list[dict]:
    cur.execute("SELECT is_cdc_enabled, DB_NAME(), CAST(SERVERPROPERTY('EngineEdition') AS int), "
                "IS_MEMBER('db_owner'), IS_SRVROLEMEMBER('sysadmin') FROM sys.databases WHERE name = DB_NAME()")
    enabled, database, edition, owner, admin = cur.fetchone()
    db_name = "[" + str(database).replace("]", "]]") + "]"
    tables, agent, retention = 0, None, None
    if enabled:
        cur.execute("SELECT count(DISTINCT source_object_id) FROM cdc.change_tables")
        tables = int(cur.fetchone()[0])
        try:  # the capture job's last run, from msdb (needs read access there)
            cur.execute("SELECT j.enabled, (SELECT TOP 1 a.stop_execution_date FROM msdb.dbo.sysjobactivity a "
                        "WHERE a.job_id = j.job_id ORDER BY a.session_id DESC), "
                        "(SELECT TOP 1 a.start_execution_date FROM msdb.dbo.sysjobactivity a "
                        "WHERE a.job_id = j.job_id ORDER BY a.session_id DESC) "
                        "FROM msdb.dbo.cdc_jobs c JOIN msdb.dbo.sysjobs j ON j.job_id = c.job_id "
                        "WHERE c.database_id = DB_ID() AND c.job_type = 'capture'")
            row = cur.fetchone()
            agent = bool(row and row[0] and row[2] is not None and row[1] is None)  # started and not stopped
            cur.execute("SELECT retention FROM msdb.dbo.cdc_jobs WHERE database_id = DB_ID() AND job_type = 'cleanup'")
            row = cur.fetchone()
            retention = int(row[0]) if row else None
        except Exception:  # noqa: BLE001 - no access to msdb: can't tell
            agent = None
    cur.execute("SELECT HAS_PERMS_BY_NAME('cdc', 'SCHEMA', 'SELECT')")
    readable = bool(cur.fetchone()[0]) or bool(owner) or bool(admin)
    days = retention / 1440 if retention else None
    checks = [
        _check("edition", "The edition supports change data capture", edition in (2, 3, 8),
               {2: "Standard", 3: "Enterprise or Developer", 4: "Express", 5: "Azure SQL Database",
                8: "Azure SQL Managed Instance"}.get(edition, f"engine edition {edition}"),
               "Use SQL Server Standard, Enterprise or Developer, or Azure SQL Managed Instance (Express has no "
               "SQL Server Agent)."),
        _check("cdc_db", "Change data capture is on for the database", bool(enabled),
               f"{database}: " + ("on" if enabled else "off"),
               f"USE {db_name};\nEXEC sys.sp_cdc_enable_db;  -- needs sysadmin"),
        _check("tables", "Tables are captured", tables > 0, f"{tables} table{'' if tables == 1 else 's'} captured",
               "EXEC sys.sp_cdc_enable_table @source_schema = N'dbo', @source_name = N'<table>', @role_name = NULL;"
               "  -- for each table the job reads; needs db_owner"),
        _check("agent", "SQL Server Agent runs the capture job", agent is not False,
               "running" if agent else "can't tell (no access to msdb)" if agent is None else "not running",
               "Start SQL Server Agent (in Docker: MSSQL_AGENT_ENABLED=true), and keep its cdc capture job enabled."),
        _check("privileges", "The user can read the changes", readable,
               "can read the cdc schema" if readable else "no SELECT on the cdc schema",
               f"ALTER ROLE db_owner ADD MEMBER [{user}];  -- or GRANT SELECT ON SCHEMA::cdc TO [{user}];"),
    ]
    if days is not None:
        checks.append(_check("retention", "Changes are kept long enough", days >= 1, f"kept {days:g} days",
                             "EXEC sys.sp_cdc_change_job @job_type = N'cleanup', @retention = 10080;  -- 7 days: "
                             "run the job more often than this"))
    return checks


def cdc_check(conn: Connection) -> dict:
    """Whether the database's change log can be read: {ready, checks: [{key, label, ok, detail, fix}]}."""
    if not KINDS[conn.kind].cdc:
        return {"ready": False, "checks": [_check("kind", "Change data capture is supported", False,
                f"{KINDS[conn.kind].label} isn't supported yet",
                "Use MySQL, PostgreSQL or SQL Server, or copy by watermark.")]}
    try:
        db = _connect(conn)
        try:
            cur = db.cursor()
            checks = {"mysql": _mysql_checks, "postgresql": _postgresql_checks,
                      "sqlserver": _sqlserver_checks}[conn.kind](cur, conn.user)
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001 - every driver has its own errors
        raise DatabaseUnreachable(_clean(e, conn.password)) from None
    return {"ready": all(c["ok"] for c in checks if c["key"] != "retention"), "checks": checks}
