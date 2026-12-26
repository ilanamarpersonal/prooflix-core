"""Platform task: copies gold tables out to a database, with Spark.

Called by the exports the Exports tab defines (entrypoint prooflix.tasks.db_export:run):
one pipeline per export, run by hand or on its cron schedule. Each run makes the table in the
database hold exactly the rows the gold table has now (mode "overwrite"), or merges them into it by
key columns (mode "merge"):

1. The rows are written to a staging table beside it (<table>__prooflix_new).
2. In PostgreSQL, MySQL, SQL Server and Oracle (over JDBC): a table that is there with the same
   columns gets its rows replaced in one transaction, so its permissions, indexes and views stay and
   readers see the old rows until the new ones are complete. A new table, or one whose columns
   changed, is swapped in by renaming the staging table.
   In ClickHouse (over HTTP, as Parquet): the two tables are exchanged at once.
   A merge updates the rows with the same key and adds the new ones, in one transaction; rows (and
   columns) only the database has stay. In ClickHouse the rows to keep are copied to the staging
   table, which is then exchanged. A key that is empty or repeated in the gold table is refused.

A failed run leaves the old table as it was. Lists, maps and structs are written as JSON text.
Oracle gets upper-case names (so they need no quotes there).

The Exports tab asks before an export writes over a table it didn't make; this task doesn't ask.
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

from ..clickhouse import ClickHouse, ClickHouseError, empty_key, load, repeated_key, text
from ..connections import Connection, DatabaseUnreachable, _clean, _connect
from . import workspace_runtime
from .jdbc import SAFE_OPTIONS, quote

STAGING_SUFFIX = "__prooflix_new"
OLD_SUFFIX = "__prooflix_old"
WAIT = 3600  # seconds a statement may take: the swap copies a whole table
SOURCE = re.compile(r"^([A-Za-z0-9_]+)\.(gold)\.([A-Za-z0-9_]+)$")
WRITERS = 8  # connections a table is written with, at most
BATCH = 10_000  # rows per round trip
WRITE_OPTIONS = {"mysql": {"rewriteBatchedStatements": "true"}}


def _text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def flat(df):
    """The rows with columns every database can hold: lists, maps and structs as JSON text."""
    from pyspark.sql import functions as F
    from pyspark.sql import types as T

    out = []
    for f in df.schema.fields:
        col = F.col("`" + f.name.replace("`", "``") + "`")
        if isinstance(f.dataType, (T.ArrayType, T.MapType, T.StructType)):
            col = F.to_json(col)
        elif isinstance(f.dataType, T.NullType):
            col = col.cast("string")
        out.append(col.alias(f.name))
    return df.select(*out)


# column types of the tables made in the databases where Spark's own choices lose data: MySQL's TIMESTAMP
# (whole seconds, 1970 to 2038), SQL Server's DATETIME (3 ms steps, from 1753), Oracle's VARCHAR2(255)
TYPES = {
    "mysql": {"string": "LONGTEXT", "binary": "LONGBLOB", "boolean": "BOOLEAN", "byte": "SMALLINT",
              "short": "SMALLINT", "integer": "INT", "long": "BIGINT", "float": "DOUBLE", "double": "DOUBLE",
              "date": "DATE", "timestamp": "DATETIME(6)", "timestamp_ntz": "DATETIME(6)"},
    "sqlserver": {"string": "NVARCHAR(MAX)", "binary": "VARBINARY(MAX)", "boolean": "BIT", "byte": "SMALLINT",
                  "short": "SMALLINT", "integer": "INT", "long": "BIGINT", "float": "REAL", "double": "FLOAT",
                  "date": "DATE", "timestamp": "DATETIME2(6)", "timestamp_ntz": "DATETIME2(6)"},
    "oracle": {"string": "VARCHAR2(4000)", "binary": "BLOB", "boolean": "NUMBER(1)", "byte": "NUMBER(3)",
               "short": "NUMBER(5)", "integer": "NUMBER(10)", "long": "NUMBER(19)", "float": "BINARY_FLOAT",
               "double": "BINARY_DOUBLE", "date": "DATE", "timestamp": "TIMESTAMP(6)",
               "timestamp_ntz": "TIMESTAMP(6)"},
}
ORACLE_TEXT = 4000  # bytes a VARCHAR2 holds


def column_types(kind: str, fields, long_texts: set[str] = frozenset(), collations: dict[str, str] | None = None) -> str:
    """The columns of CREATE TABLE, for the kinds in TYPES. ``long_texts``: Oracle's CLOB columns;
    ``collations``: those of the text columns that need a given one."""
    out = []
    for f in fields:
        t = f.dataType.typeName()
        if t == "decimal":
            sql = f"{'NUMBER' if kind == 'oracle' else 'DECIMAL'}({f.dataType.precision}, {f.dataType.scale})"
        else:
            sql = "CLOB" if f.name in long_texts else TYPES[kind].get(t)
        if sql is None:
            raise ValueError(f"column {f.name}: {kind} has no type for {f.dataType.simpleString()}")
        collation = (collations or {}).get(f.name) if t == "string" else None
        out.append(f"{quote(kind, f.name)} {sql}" + (f" COLLATE {collation}" if collation else ""))
    return ", ".join(out)


def _long_texts(df) -> set[str]:
    """The text columns with a value too long for Oracle's VARCHAR2 (reads the rows once)."""
    from pyspark.sql import functions as F

    texts = [f.name for f in df.schema.fields if f.dataType.typeName() == "string"]
    if not texts:
        return set()
    longest = df.agg(*[F.max(F.octet_length(F.col(f"`{c}`"))).alias(f"c{i}") for i, c in enumerate(texts)]).first()
    return {c for c, n in zip(texts, longest) if (n or 0) > ORACLE_TEXT}


def _table_type(cur, kind: str, schema: str, table: str) -> str | None:
    """"TABLE", "VIEW" or None when there is no such table."""
    if kind == "oracle":
        cur.execute(f"SELECT object_type FROM all_objects WHERE owner = {_text(schema)} AND object_name = {_text(table)} "
                    "AND object_type IN ('TABLE', 'VIEW')")
    else:
        cur.execute(f"SELECT table_type FROM information_schema.tables WHERE table_schema = {_text(schema)} "
                    f"AND table_name = {_text(table)}" if kind != "sqlserver" else
                    f"SELECT TABLE_TYPE FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA = {_text(schema)} "
                    f"AND TABLE_NAME = {_text(table)}")
    types = {str(r[0]).upper() for r in cur.fetchall()}
    if not types:
        return None
    return "TABLE" if types & {"TABLE", "BASE TABLE"} else "VIEW"


def _columns(cur, name: str) -> list[str]:
    cur.execute(f"SELECT * FROM {name} WHERE 1 = 0")
    cols = [d[0] for d in cur.description]
    cur.fetchall()
    return cols


def _rename(cur, kind: str, schema: str, old: str, new: str) -> None:
    q = lambda n: quote(kind, n)  # noqa: E731
    if kind == "mysql":
        cur.execute(f"RENAME TABLE {q(schema)}.{q(old)} TO {q(schema)}.{q(new)}")
    elif kind == "sqlserver":
        cur.execute(f"EXEC sp_rename {_text(f'{q(schema)}.{q(old)}')}, {_text(new)}")
    else:
        cur.execute(f"ALTER TABLE {q(schema)}.{q(old)} RENAME TO {q(new)}")


def _collations(cur, kind: str, schema: str, table: str, keys: list[str]) -> dict[str, str]:
    """The collations of a table's key columns: MySQL and SQL Server compare only texts of the same one."""
    cur.execute(f"SELECT COLUMN_NAME, COLLATION_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = "
                f"{_text(schema)} AND TABLE_NAME = {_text(table)}")
    found = {str(name).lower(): c for name, c in cur.fetchall() if c and re.fullmatch(r"\w+", str(c))}
    return {k: found[k.lower()] for k in keys if k.lower() in found}


def _index_key(cur, schema: str, staging: str, keys: list[str]) -> None:
    """MySQL joins tables row by row unless the key has an index (on the start of long texts)."""
    cur.execute(f"SELECT COLUMN_NAME, DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = {_text(schema)} "
                f"AND TABLE_NAME = {_text(staging)}")
    types = dict(cur.fetchall())
    keys = keys[:16]  # the most an index has
    start = min(191, 768 // len(keys))  # characters: 3072 bytes in all
    parts = [quote("mysql", k) + (f"({start})" if types.get(k) in ("longtext", "longblob") else "") for k in keys]
    cur.execute(f"ALTER TABLE {quote('mysql', schema)}.{quote('mysql', staging)} ADD INDEX ({', '.join(parts)})")


def _long_keys(cur, schema: str, table: str, keys: list[str]) -> dict[str, str]:
    """SQL Server's key columns of unlimited length (NVARCHAR(MAX)), in lower case, with their collations."""
    cur.execute(f"SELECT COLUMN_NAME, COLLATION_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = "
                f"{_text(schema)} AND TABLE_NAME = {_text(table)} AND CHARACTER_MAXIMUM_LENGTH = -1 "
                "AND DATA_TYPE LIKE '%varchar'")
    lower = {k.lower() for k in keys}
    return {str(name).lower(): str(c) for name, c in cur.fetchall() if str(name).lower() in lower}


def _shorten_keys(cur, schema: str, staging: str, keys: list[str]) -> dict[str, tuple[int, str]]:
    """Give the staging table's long key columns the length their texts have: SQL Server joins texts of
    unlimited length row by row, and asks for far too much memory to group them. {key: (length, collation)}"""
    new, done = f"{quote('sqlserver', schema)}.{quote('sqlserver', staging)}", {}
    long = _long_keys(cur, schema, staging, keys)
    for k in (k for k in keys if k.lower() in long):
        cur.execute(f"SELECT max(DATALENGTH({quote('sqlserver', k)})) FROM {new}")
        size = max(int(cur.fetchone()[0] or 0) // 2, 1)
        if size <= 4000:
            _set_length(cur, new, k, str(size), long[k.lower()])
            done[k] = size, long[k.lower()]
    return done


def _set_length(cur, table: str, column: str, size: str, collation: str) -> None:
    cur.execute(f"ALTER TABLE {table} ALTER COLUMN {quote('sqlserver', column)} NVARCHAR({size}) COLLATE {collation}")


def _merge_in(db, kind: str, schema: str, table: str, staging: str, keys: list[str]) -> tuple[int, str]:
    """Merge the staging table's rows into the table by their key: (rows, what was done)."""
    q = lambda n: quote(kind, n)  # noqa: E731
    target, new = f"{q(schema)}.{q(table)}", f"{q(schema)}.{q(staging)}"
    cur = db.cursor()

    def count(sql: str) -> int:
        cur.execute(f"SELECT count(*) FROM {sql}")
        return int(cur.fetchone()[0])

    short = _shorten_keys(cur, schema, staging, keys) if kind == "sqlserver" else {}
    # asked of the database, not of Spark: it decides which texts are equal
    if count(f"{new} WHERE {' OR '.join(f'{q(k)} IS NULL' for k in keys)}"):
        raise ValueError(empty_key(keys))
    key = ", ".join(q(k) for k in keys)
    if count(f"(SELECT {key} FROM {new} GROUP BY {key} HAVING count(*) > 1) d"):
        raise ValueError(repeated_key(keys))
    rows = count(new)
    if _table_type(cur, kind, schema, table) is None:
        for k, (_, collation) in short.items():  # later keys may be longer
            _set_length(cur, new, k, "MAX", collation)
        _rename(cur, kind, schema, staging, table)
        db.commit()
        return rows, "table created"
    have, given = {c.lower(): c for c in _columns(cur, target)}, _columns(cur, new)
    if absent := [c for c in given if c.lower() not in have]:
        raise ValueError(f"can't merge: {schema}.{table} has no column {', '.join(absent)}: add it there, "
                         "or overwrite the table")
    if kind == "postgresql":  # it knows nothing yet about tables just filled, and would compare row by row
        cur.execute(f"ANALYZE {new}")
        cur.execute(f"ANALYZE {target}")
    if kind == "mysql":
        _index_key(cur, schema, staging, keys)
    theirs = {k: f"t.{q(have[k.lower()])}" for k in keys}
    longer = []  # a longer key there equals none of these, and must not once it is cut
    long = _long_keys(cur, schema, table, keys) if short else {}
    for k in (k for k in short if k.lower() in long):
        longer.append(f" AND LEN({theirs[k]}) <= {short[k][0]}")
        theirs[k] = f"CAST({theirs[k]} AS NVARCHAR({short[k][0]}))"
    same = " AND ".join(f"{theirs[k]} = s.{q(k)}" for k in keys) + "".join(longer)
    lower = {k.lower() for k in keys}
    values = [(q(have[c.lower()]), f"s.{q(c)}") for c in given if c.lower() not in lower]
    updated = 0
    if values:
        plain, aliased = (", ".join(f"{p}{c} = {v}" for c, v in values) for p in ("", "t."))
        cur.execute({
            "postgresql": f"UPDATE {target} t SET {plain} FROM {new} s WHERE {same}",
            "mysql": f"UPDATE {target} t JOIN {new} s ON {same} SET {aliased}",
            "sqlserver": f"UPDATE t SET {aliased} FROM {target} t JOIN {new} s ON {same}",
            "oracle": f"MERGE INTO {target} t USING {new} s ON ({same}) WHEN MATCHED THEN UPDATE SET {aliased}",
        }[kind])
        updated = max(cur.rowcount, 0)
    fresh = f"WHERE NOT EXISTS (SELECT 1 FROM {target} t WHERE {same})"
    if kind == "mysql":  # the same, by the staging table's index: the table itself may have none
        cur.execute(f"DELETE s FROM {target} t JOIN {new} s ON {same}")
        fresh = ""
    cur.execute(f"INSERT INTO {target} ({', '.join(q(have[c.lower()]) for c in given)}) "
                f"SELECT {', '.join(f's.{q(c)}' for c in given)} FROM {new} s {fresh}")
    added = max(cur.rowcount, 0)
    db.commit()
    return rows, f"merged: {updated:,} updated, {added:,} added"


def _swap_in(db, kind: str, schema: str, table: str, staging: str) -> tuple[int, str]:
    """Move the staging table's rows into the table: (rows, what was done)."""
    q = lambda n: quote(kind, n)  # noqa: E731
    target, new = f"{q(schema)}.{q(table)}", f"{q(schema)}.{q(staging)}"
    cur = db.cursor()
    cur.execute(f"SELECT count(*) FROM {new}")
    rows = int(cur.fetchone()[0])
    if _table_type(cur, kind, schema, table) is None:
        _rename(cur, kind, schema, staging, table)
        db.commit()
        return rows, "table created"
    have, given = _columns(cur, target), _columns(cur, new)
    if {c.lower() for c in have} == {c.lower() for c in given}:
        by_name = {c.lower(): c for c in have}
        cur.execute(f"DELETE FROM {target}")
        cur.execute(f"INSERT INTO {target} ({', '.join(q(by_name[c.lower()]) for c in given)}) "
                    f"SELECT {', '.join(q(c) for c in given)} FROM {new}")
        db.commit()
        return rows, "rows replaced"
    # the old table stays under another name until the new one is in its place
    old = staging[:-len(STAGING_SUFFIX)] + (OLD_SUFFIX.upper() if kind == "oracle" else OLD_SUFFIX)
    if _table_type(cur, kind, schema, old):
        cur.execute(f"DROP TABLE {q(schema)}.{q(old)}")
    _rename(cur, kind, schema, table, old)
    try:
        _rename(cur, kind, schema, staging, table)
    except Exception:
        if kind in ("mysql", "oracle"):  # no rollback of a rename there
            _rename(cur, kind, schema, old, table)
        raise
    try:
        cur.execute(f"DROP TABLE {q(schema)}.{q(old)}")
    except Exception as e:
        if kind != "postgresql":
            raise
        reason = _clean(e, "").replace(old, table)  # rolled back: the table stays as it was
        raise RuntimeError(f"its columns changed, and the old table can't be replaced: {reason}") from None
    db.commit()
    return rows, "table made again: its columns changed"


def _details(conn: dict) -> Connection:
    return Connection(**{k: conn[k] for k in
                         ("name", "kind", "host", "port", "database", "user", "password", "options")})


def existing_table(conn: dict, schema: str, table: str) -> str | None:
    """"TABLE", "VIEW" or None: what is in the database under that name now."""
    try:
        if conn["kind"] == "clickhouse":
            found = ClickHouse.of(conn).rows(f"SELECT engine FROM system.tables WHERE database = {text(schema)} "
                                             f"AND name = {text(table)}")
            return None if not found else "VIEW" if "View" in found[0]["engine"] else "TABLE"
        db = _connect(_details(conn))
        try:
            if conn["kind"] == "oracle":
                schema, table = schema.upper(), table.upper()
            return _table_type(db.cursor(), conn["kind"], schema, table)
        finally:
            db.close()
    except ClickHouseError as e:
        raise DatabaseUnreachable(str(e)) from None
    except Exception as e:  # noqa: BLE001 - every driver has its own errors
        raise DatabaseUnreachable(_clean(e, conn["password"])) from None


def key_columns(df, keys: list[str]) -> list[str]:
    """The key columns as the gold table spells them."""
    names = {c.lower(): c for c in df.columns}
    if absent := [k for k in keys if k.lower() not in names]:
        raise ValueError(f"can't merge: the gold table has no column {', '.join(absent)}")
    return [names[k.lower()] for k in keys]


def to_database(conn: dict, df, schema: str, table: str, keys: list[str] | None = None) -> tuple[int, str]:
    kind = conn["kind"]
    if kind == "oracle":
        schema, table = schema.upper(), table.upper()
        df = df.toDF(*[c.upper() for c in df.columns])
    keys = key_columns(df, keys or [])
    staging = table + (STAGING_SUFFIX.upper() if kind == "oracle" else STAGING_SUFFIX)

    def session(work):
        db = _connect(_details(conn), wait=WAIT)
        try:
            return work(db)
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def drop_staging(db):
        cur = db.cursor()
        if _table_type(cur, kind, schema, staging):
            cur.execute(f"DROP TABLE {quote(kind, schema)}.{quote(kind, staging)}")
            db.commit()

    def check(db):
        if _table_type(db.cursor(), kind, schema, table) == "VIEW":
            raise ValueError(f"{schema}.{table} is a view, not a table: choose another name")

    session(check)
    session(drop_staging)  # left by a run that was cut off
    if kind in TYPES:
        long_texts = _long_texts(df) if kind == "oracle" else set()
        if clobs := [k for k in keys if k in long_texts]:
            raise ValueError(f"can't merge: {', '.join(clobs)} has texts too long for a key in Oracle")
        collations = session(lambda db: _collations(db.cursor(), kind, schema, table, keys)) if (
            keys and kind != "oracle") else {}
        columns = column_types(kind, df.schema.fields, long_texts, collations)

        def create(db):
            db.cursor().execute(f"CREATE TABLE {quote(kind, schema)}.{quote(kind, staging)} ({columns})")
            db.commit()

        session(create)
    writer = (
        df.coalesce(WRITERS).write.format("jdbc").mode("append" if kind in TYPES else "errorifexists")
        .option("url", conn["jdbc_url"]).option("driver", conn["driver"])
        .option("user", conn["user"]).option("password", conn["password"])
        .option("dbtable", f"{quote(kind, schema)}.{quote(kind, staging)}").option("batchsize", BATCH)
    )
    for key, value in {**SAFE_OPTIONS.get(kind, {}), **WRITE_OPTIONS.get(kind, {})}.items():
        writer = writer.option(key, value)
    try:
        writer.save()
        return session(lambda db: _merge_in(db, kind, schema, table, staging, keys) if keys else
                       _swap_in(db, kind, schema, table, staging))
    finally:
        try:
            session(drop_staging)
        except Exception:  # noqa: BLE001 - the next run drops it; don't hide this run's own error
            pass


def to_clickhouse(conn: dict, df, database: str, table: str, keys: list[str] | None = None) -> tuple[int, str]:
    keys = key_columns(df, keys or [])
    with tempfile.TemporaryDirectory(prefix="prooflix-export-") as work:
        folder = Path(work) / "rows"
        df.write.option("maxRecordsPerFile", 5_000_000).parquet(folder.as_uri())
        files = sorted(folder.glob("*.parquet"))
        done = load(ClickHouse.of(conn), files, database, table, keys)
    if keys and done["replaced"]:
        return done["rows"], f"merged: {done['updated']:,} updated, {done['rows'] - done['updated']:,} added"
    return done["rows"], "rows replaced" if done["replaced"] else "table created"


def _reason(e: Exception, password: str) -> str:
    """The database's own message: Spark wraps it in "An error occurred while calling ..."."""
    cause = getattr(e, "java_exception", None) or getattr(getattr(e, "_origin", None), "java_exception", None)
    while cause is not None and cause.getCause() is not None:
        cause = cause.getCause()
    return _clean(RuntimeError(str(cause.getMessage())) if cause is not None else e, password)


def run(connection: str, tables: list[dict], ctx=None) -> dict:
    if ctx is None:
        raise RuntimeError("prooflix.tasks.db_export runs as a Prooflix task (it needs ctx.connection)")
    log = ctx.log
    conn = ctx.connection(connection)
    rt = workspace_runtime()
    spark = rt.get_spark(ctx)
    if conn["kind"] == "clickhouse":  # a session of its own: times as microseconds, not Spark's old INT96
        spark = spark.newSession()
        spark.conf.set("spark.sql.parquet.outputTimestampType", "TIMESTAMP_MICROS")
    log(f"{connection}: {conn['kind']} at {conn['jdbc_url']}")
    out, failed = {}, []
    for t in tables:
        found = SOURCE.match(t["source"])
        if not found:
            raise ValueError(f"{t['source']}: only gold tables (<catalog>.gold.<table>) are exported")
        catalog, layer, name = found.groups()
        ref = rt.tenant_catalog(ctx, schemas=(layer,), catalog=catalog).table(layer, name)
        where = f"{t['schema']}.{t['table']}"
        try:
            keys = t.get("keys") if t.get("mode") == "merge" else None
            if t.get("mode") == "merge" and not keys:
                raise ValueError("a merge needs the key columns that identify a row")
            df = flat(spark.read.table(ref.name))
            send = to_clickhouse if conn["kind"] == "clickhouse" else to_database
            rows, note = send(conn, df, t["schema"], t["table"], keys)
        except Exception as e:  # noqa: BLE001 - the other tables are still exported
            reason = _reason(e, conn["password"])
            log(f"{ref.name} -> {where}: failed: {reason}")
            failed.append(f"{ref.name}: {reason}")
            continue
        log(f"{ref.name} -> {where}: {rows:,} rows ({note})")
        out[where] = rows
    if failed:
        raise RuntimeError(f"{len(failed)} of {len(tables)} tables not exported: " + "; ".join(failed))
    return {"tables": out, "rows": sum(out.values()), "connection": connection}
