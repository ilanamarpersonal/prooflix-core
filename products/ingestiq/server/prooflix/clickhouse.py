"""A small ClickHouse client over its HTTP interface, for the database exports (``tasks/db_export.py``).

ClickHouse has no JDBC driver among Prooflix's Spark packages: rows are sent as Parquet files, which
ClickHouse reads natively. A table is loaded under a staging name and swapped in at once
(``EXCHANGE TABLES``), so readers never see a half-loaded table and a failed load leaves the old one.
"""

from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

STAGING_SUFFIX = "__prooflix_new"


class ClickHouseError(RuntimeError):
    pass


def ident(name: str) -> str:
    return "`" + name.replace("\\", "\\\\").replace("`", "\\`") + "`"


def text(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def clickhouse_type(t: pa.DataType) -> str:
    """The ClickHouse type for an Arrow type, Nullable."""
    return f"Nullable({_base_type(t)})"


def _base_type(t: pa.DataType) -> str:
    if pa.types.is_boolean(t):
        return "Bool"
    if pa.types.is_integer(t):
        return f"{'Int' if pa.types.is_signed_integer(t) else 'UInt'}{t.bit_width}"
    if pa.types.is_float32(t):
        return "Float32"
    if pa.types.is_floating(t):
        return "Float64"
    if pa.types.is_decimal(t):
        return f"Decimal({t.precision}, {t.scale})"
    if pa.types.is_string(t) or pa.types.is_large_string(t) or pa.types.is_binary(t) or pa.types.is_large_binary(t):
        return "String"
    if pa.types.is_date(t):
        return "Date32"
    if pa.types.is_timestamp(t):
        precision = {"s": 0, "ms": 3, "us": 6, "ns": 9}[t.unit]
        return f"DateTime64({precision}, 'UTC')" if t.tz else f"DateTime64({precision})"
    raise ClickHouseError(f"no ClickHouse type for {t}")


@dataclass
class ClickHouse:
    url: str
    user: str = "default"
    password: str = ""
    timeout: float = 30.0

    @classmethod
    def of(cls, conn: dict) -> "ClickHouse":
        """From a connection as ``Connection.for_task()`` gives it."""
        return cls(conn["jdbc_url"], conn["user"] or "default", conn["password"])

    def _request(self, query: str, body=None, length: int | None = None, timeout: float | None = None) -> str:
        if body is None:
            url, data = self.url + "/", query.encode()
        else:
            url, data = self.url + "/?" + urllib.parse.urlencode({"query": query}), body
        req = urllib.request.Request(url, data=data, method="POST")
        token = base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
        req.add_header("Authorization", f"Basic {token}")
        if length is not None:
            req.add_header("Content-Length", str(length))
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as res:
                return res.read().decode()
        except urllib.error.HTTPError as e:
            message = e.read().decode(errors="replace").strip()
            raise ClickHouseError(re.sub(r"\s*\(version [^)]*\)\s*$", "", message)[:500] or f"HTTP {e.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ClickHouseError(f"ClickHouse is not reachable at {self.url}: {getattr(e, 'reason', e)}") from None

    def execute(self, sql: str, timeout: float | None = None) -> str:
        return self._request(sql, timeout=timeout)

    def rows(self, sql: str) -> list[dict]:
        return json.loads(self._request(sql + " FORMAT JSON"))["data"]

    def tables(self) -> list[tuple[str, str]]:
        """(database, table) of every table the user sees, but ClickHouse's own."""
        return [(r["database"], r["name"]) for r in self.rows(
            "SELECT database, name FROM system.tables "
            "WHERE database NOT IN ('system', 'INFORMATION_SCHEMA', 'information_schema') "
            f"AND NOT endsWith(name, '{STAGING_SUFFIX}') ORDER BY database, name")]

    def insert_parquet(self, table: str, path: Path) -> None:
        with path.open("rb") as f:
            self._request(f"INSERT INTO {table} FORMAT Parquet", body=f, length=path.stat().st_size, timeout=3600)


def load(ch: ClickHouse, files: list[Path], database: str, name: str) -> dict:
    """Make database.name hold exactly the rows of these Parquet files (at least one, all of one schema).
    A table that is there with the same columns keeps its engine and sorting key."""
    cols = [(f.name, clickhouse_type(f.type)) for f in pq.read_schema(files[0])]
    target, staging = f"{ident(database)}.{ident(name)}", f"{ident(database)}.{ident(name + STAGING_SUFFIX)}"
    where = f"database = {text(database)} AND"
    if not ch.rows(f"SELECT 1 FROM system.databases WHERE name = {text(database)}"):
        ch.execute(f"CREATE DATABASE IF NOT EXISTS {ident(database)}")
    old = ch.rows(f"SELECT engine FROM system.tables WHERE {where} name = {text(name)}")
    if old and "View" in old[0]["engine"]:
        raise ClickHouseError(f"{database}.{name} is a view, not a table: choose another name")
    have = [(r["name"], r["type"]) for r in ch.rows(
        f"SELECT name, type FROM system.columns WHERE {where} table = {text(name)} ORDER BY position")]
    ch.execute(f"DROP TABLE IF EXISTS {staging}")
    if old and have == cols:
        ch.execute(f"CREATE TABLE {staging} AS {target}")
    else:
        ddl = ", ".join(f"{ident(c)} {t}" for c, t in cols)
        ch.execute(f"CREATE TABLE {staging} ({ddl}) ENGINE = MergeTree ORDER BY tuple()")
    try:
        for f in files:
            ch.insert_parquet(staging, f)
        rows = int(ch.execute(f"SELECT count() FROM {staging}").strip())
        ch.execute(f"EXCHANGE TABLES {staging} AND {target}" if old else f"RENAME TABLE {staging} TO {target}")
    finally:
        try:
            ch.execute(f"DROP TABLE IF EXISTS {staging}")  # after the swap: the old rows
        except ClickHouseError:
            pass
    return {"rows": rows, "replaced": bool(old)}
