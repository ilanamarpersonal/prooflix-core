"""``/api/sql`` and ``/api/catalog`` routes: query the workspace's data lake with DuckDB.

The catalog reads data lake files only (Parquet):

- ``workspace/data/<catalog>/<schema>/``: three-level names. Each folder in ``data/``
  is a catalog (usually a tenant ID such as ``tenant1``) and each folder in it a schema
  (a layer such as ``bronze``), so ``data/tenant1/bronze/customers/`` is the table
  ``tenant1.bronze.customers``. Folders without Parquet files (``source/``,
  ``checkpoint/``) add nothing.
- Parquet files directly in ``data/``: schema ``main`` (no prefix in SQL).
- each project's ``data/`` folder (a schema named after the project) and each
  catalog sub-folder: two-level names, ``my_project.orders``.

A folder of Parquet files is one table (its files are read together), and a Parquet
file directly in a schema's folder is a table of its own.

Delta tables (a folder with a ``_delta_log``) anywhere under ``data/`` are tables of
the schema named after their parent folder, in the catalog named after the first
folder in ``data/``: ``data/tenant1/lakehouse/bronze/accounts/`` is
``tenant1.bronze.accounts``, as in Unity Catalog. When ``data/`` points inside a
catalog (at ``tenant1/lakehouse``), the catalog is the folder above (see
``delta_location``). A Delta table's data files are never tables of their own; only
the files of its current version are read (see ``delta_log.py``), so overwritten rows
are not counted twice.

Queries run in DuckDB, which reads the Parquet files directly: every table is a view
over its files, so nothing is loaded up front and tables of any size can be queried.
Listing tables only reads the files' footers (row counts and columns). Each request
gets a fresh in-memory DuckDB that can only read the data folders: no other files,
no writing, no extensions, and only single SELECT statements are run.
"""

from __future__ import annotations

import base64
import binascii
import datetime as dt
import decimal
import io
import json
import os
import re
import shutil
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from .. import delta_log
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..pipelines import Workspace
from .deps import CatalogPaths, get_catalog_paths

router = APIRouter(prefix="/api/sql", tags=["sql"])

QUERY_TIMEOUT_S = 30.0
MAX_ROWS = 10_000


class SqlColumn(BaseModel):
    name: str
    type: str  # DuckDB type, e.g. BIGINT, DOUBLE, VARCHAR, DATE, TIMESTAMP WITH TIME ZONE


class SqlTable(BaseModel):
    name: str  # table name inside its schema
    # "main", a project's schema, or "<catalog>.<schema>" such as "tenant1.bronze"
    schema_name: str = Field(serialization_alias="schema")
    catalog: str = ""  # "tenant1" for three-level names, "" otherwise
    # how to write it in SQL: "orders" in main, "my_project.orders", "tenant1.bronze.orders"
    qualified: str
    source: str  # file path, relative to the workspace or (for catalog schemas) starting with "catalog/"
    in_workspace: bool  # the file is part of the workspace (a project's data), not the catalog folder
    row_count: int
    columns: list[SqlColumn]


class CatalogSchema(BaseModel):
    name: str  # as written in SQL: "my_project" or "tenant1.bronze"
    catalog: str = ""  # "tenant1" for a schema inside a catalog folder, "" otherwise
    location: Literal["workspace", "catalog"]  # a project's data, or the catalog folder
    project: str  # project folder relative to the workspace; "" for main and catalog schemas
    data_dir: str | None  # where its tables come from ("catalog/<name>" for catalog schemas)
    tables: list[SqlTable]


class SqlQueryIn(BaseModel):
    sql: str = Field(..., min_length=1)
    limit: int = Field(1000, ge=1, le=MAX_ROWS)


class SqlResult(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    elapsed_ms: float


MAIN = "main"
DATA_SUFFIX = ".parquet"  # the catalog reads data lake (Parquet) files only
# names DuckDB uses itself; a catalog or schema folder with one of these names gets a "_"
RESERVED = {MAIN, "temp", "memory", "system", "information_schema", "pg_catalog"}


# ------------------------------------------------------------------ names
def table_name(rel: Path) -> str:
    """``output/2026-11-07/clean_orders`` -> ``output_2026_11_07_clean_orders``.

    ``rel`` is a table's folder (or, for a file directly in a schema's folder, the
    file) relative to the schema's folder; a file extension is dropped.
    """
    rel = rel.with_suffix("") if rel.suffix.lower() == DATA_SUFFIX else rel
    name = re.sub(r"[^0-9a-zA-Z]+", "_", rel.as_posix()).strip("_").lower()
    return name if name and not name[0].isdigit() else f"t_{name}"


def table_key(rel_file: Path) -> Path:
    """Which table a Parquet file belongs to: its folder, or the file itself when
    it sits directly in the schema's folder.

    ``destination/customers/part-0.parquet`` -> ``destination/customers``;
    ``orders.parquet`` -> ``orders.parquet``.
    """
    return rel_file if rel_file.parent == Path(".") else rel_file.parent


def schema_name(project_folder: str) -> str:
    """``prooflix-test`` -> ``prooflix_test`` (a SQL identifier)."""
    name = re.sub(r"[^0-9a-zA-Z]+", "_", project_folder).strip("_").lower()
    name = name if name and not name[0].isdigit() else f"s_{name}"
    return f"{name}_" if name in RESERVED else name


def _quote(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def _sql_string(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


# ------------------------------------------------------------------ discovery
@dataclass
class _Schema:
    name: str  # as written in SQL, "tenant1.bronze" for a schema inside a catalog
    location: Literal["workspace", "catalog"]
    project: str  # project folder ("" for main, tenant and catalog schemas)
    data_dir: Path
    recursive: bool = True  # False for main: its sub-folders are catalogs of their own
    catalog: str = ""  # "tenant1" for data/tenant1/<schema>/, "" otherwise
    delta: bool = False  # the schema's tables are the Delta tables in data_dir

    @property
    def short(self) -> str:
        """The schema's own name: "bronze" for "tenant1.bronze"."""
        return self.name[len(self.catalog) + 1 :] if self.catalog else self.name


@dataclass
class _Table:
    schema: str
    name: str
    source: str
    files: list[Path]
    row_count: int
    in_workspace: bool = True
    catalog: str = ""
    path: Path | None = None  # the table's folder, or its file when it sits directly in the schema's folder
    columns: list[tuple[str, str]] = field(default_factory=list)  # (name, DuckDB type), filled by describe
    snapshot: delta_log.Snapshot | None = None  # a Delta table's

    @property
    def qualified(self) -> str:
        return self.name if self.schema == MAIN else f"{self.schema}.{self.name}"

    @property
    def sql_ref(self) -> str:
        """The view's name, quoted, as DuckDB resolves it."""
        if self.schema == MAIN:
            return _quote(self.name)
        if self.catalog:
            short = self.schema[len(self.catalog) + 1 :]
            return f"{_quote(self.catalog)}.{_quote(short)}.{_quote(self.name)}"
        return f"{_quote(self.schema)}.{_quote(self.name)}"


def schemas(paths: CatalogPaths) -> list[_Schema]:
    """Schemas and the folders their tables come from.

    - ``main``: Parquet files directly in the workspace's ``data/`` folder (tables
      need no prefix in SQL)
    - one per folder inside each folder of the workspace's ``data/`` folder: the outer
      folder is the catalog (a tenant ID), the inner one the schema (a layer), so
      ``data/tenant1/bronze/customers/`` is ``tenant1.bronze.customers``
    - one per folder holding Delta tables, at any depth: the catalog and schema come
      from the tables' location (``delta_location``), so
      ``data/tenant1/lakehouse/bronze/accounts/`` is ``tenant1.bronze.accounts``, the
      name Spark registers in Unity Catalog. A Delta table is always one table, never
      a folder of Parquet files
    - one per project (a workspace folder with ``pipelines/``): its ``data/``
      folder, named after the project, so ``my-project/data/orders.parquet`` is
      ``my_project.orders``
    - one per sub-folder of the catalog folder, for data that is not part of a
      project (imported tables, datasets): ``catalog/banking/customers.parquet``
      is ``banking.customers``

    Catalog names and two-level schema names never clash (a clash gets a "_"), so
    ``x.y`` always means one thing.
    """
    root = paths.root
    data = root / "data"
    out = [_Schema(MAIN, "workspace", "", data, recursive=False)]
    taken = {MAIN}

    def unique(name: str) -> str:
        while name in taken:
            name += "_"
        taken.add(name)
        return name

    def folders(parent: Path) -> list[Path]:
        return [f for f in sorted(parent.iterdir()) if f.is_dir() and not f.name.startswith((".", "_"))]

    if data.is_dir():
        # Delta tables, at any depth: each one is a table of the schema named after its
        # parent folder, in the catalog its location says (see delta_location)
        delta_schemas: set[tuple[str, Path]] = set()  # (catalog folder name, schema folder)
        for table in delta_tables(data, include_root=True):
            where = delta_location(data, table)
            if where is not None:
                delta_schemas.add((where[0], table.parent))
        delta_folders = {folder for _, folder in delta_schemas}

        def has_delta(folder: Path) -> bool:
            """folder is a Delta table, a Delta schema, or inside one of those."""
            return delta_log.is_delta_table(folder) or any(folder.is_relative_to(f) for f in delta_folders)

        catalogs: dict[str, str] = {}  # catalog folder name -> its SQL name
        names: set[str] = set()

        def catalog_of(folder_name: str) -> str:
            if folder_name not in catalogs:
                catalogs[folder_name] = unique(schema_name(folder_name))
            return catalogs[folder_name]

        def schema_named(cat: str, folder_name: str) -> str:
            name = f"{cat}.{schema_name(folder_name)}"
            while name in names:
                name += "_"
            names.add(name)
            return name

        # folders of Parquet files: data/<catalog>/<schema>/ (not Delta tables or their schemas)
        for catalog_folder in folders(data):
            if has_delta(catalog_folder):
                continue
            cat = catalog_of(catalog_folder.name)
            for schema_folder in folders(catalog_folder):
                if schema_folder in delta_folders or delta_log.is_delta_table(schema_folder):
                    continue  # its Delta tables are listed below
                out.append(_Schema(schema_named(cat, schema_folder.name), "workspace", "", schema_folder, catalog=cat))
        for catalog_folder_name, folder in sorted(delta_schemas, key=lambda cf: (cf[0], str(cf[1]))):
            cat = catalog_of(catalog_folder_name)
            out.append(_Schema(schema_named(cat, folder.name), "workspace", "", folder, catalog=cat, delta=True))

    for project in Workspace(root).projects():
        if project != root:
            out.append(_Schema(unique(schema_name(project.name)), "workspace", project.name, project / "data"))
    if paths.catalog_dir.is_dir():
        for folder in folders(paths.catalog_dir):
            out.append(_Schema(unique(schema_name(folder.name)), "catalog", "", folder))
    return out


def delta_tables(folder: Path, include_root: bool = False) -> list[Path]:
    """Delta table folders under folder (not looking inside a table or hidden folders);
    with include_root, folder itself when it is one."""
    out: list[Path] = []

    def walk(d: Path) -> None:
        for child in sorted(d.iterdir()):
            if not child.is_dir() or child.name.startswith((".", "_")):
                continue
            if delta_log.is_delta_table(child):
                out.append(child)
            else:
                walk(child)

    if include_root and delta_log.is_delta_table(folder):
        return [folder]
    if folder.is_dir():
        walk(folder)
    return out


def delta_location(data: Path, table: Path) -> tuple[str, str] | None:
    """(catalog, schema) folder names of a Delta table found under the data lake folder.

    The layout is ``<catalog>/[<folders>/]<schema>/<table>``, as Spark writes it:
    ``data/tenant1/lakehouse/bronze/accounts`` is catalog ``tenant1``, schema
    ``bronze``. The schema is always the table's parent folder; the catalog is the
    first folder in the data lake folder. When the data lake folder points inside a
    catalog (at ``tenant1/lakehouse`` or at a schema folder), the catalog is not in
    it, so it is the folder above the schema's parent folder
    (``<catalog>/<folder>/<schema>/<table>``), outside the data lake folder; only
    folder names are read there. None for a data lake folder that is a table itself.
    """
    rel = table.relative_to(data).parts
    if len(rel) >= 3:
        return rel[0], table.parent.name
    if not rel:
        return None
    schema_folder = table.parent.resolve()
    above = schema_folder.parent.parent
    if above == above.parent:  # no folder above (the file system's root)
        return None
    return above.name, schema_folder.name


def _display_path(paths: CatalogPaths, path: Path, in_workspace: bool) -> str:
    if in_workspace:
        return path.relative_to(paths.root).as_posix()
    return "catalog/" + path.relative_to(paths.catalog_dir).as_posix()


def _parquet_rows(path: Path) -> int | None:
    """Row count from the file's footer, without reading its data; None if it isn't Parquet."""
    try:
        meta = pq.ParquetFile(path).metadata
    except (pa.ArrowException, OSError):
        return None
    return meta.num_rows if meta.num_columns else None


def find_tables(paths: CatalogPaths) -> list[_Table]:
    """Every table: one per folder of Parquet files, plus one per Parquet file directly
    in a schema's folder. Unreadable files are left out; other files are ignored."""
    tables: list[_Table] = []
    for sch in schemas(paths):
        if not sch.data_dir.is_dir():
            continue
        if sch.delta:
            tables += _delta_schema_tables(paths, sch)
            continue
        # a Delta table's files are read through its log, never as tables of their own
        if sch.recursive:
            inside_delta = set(delta_tables(sch.data_dir, include_root=True))
        else:
            inside_delta = {sch.data_dir} if delta_log.is_delta_table(sch.data_dir) else set()
        groups: dict[Path, list[tuple[Path, int]]] = {}
        found = sch.data_dir.rglob(f"*{DATA_SUFFIX}") if sch.recursive else sch.data_dir.glob(f"*{DATA_SUFFIX}")
        for path in sorted(found, key=lambda p: p.as_posix()):
            rel = path.relative_to(sch.data_dir)
            if not path.is_file() or path.suffix.lower() != DATA_SUFFIX:
                continue
            if any(p.startswith((".", "_")) for p in rel.parts):
                continue
            if inside_delta and any(parent in inside_delta for parent in path.parents):
                continue  # a Delta table's files: read through its log instead
            rows = _parquet_rows(path)
            if rows is not None:
                groups.setdefault(table_key(rel), []).append((path, rows))
        seen: set[str] = set()
        in_workspace = sch.location == "workspace"
        for key, files in groups.items():
            name = table_name(key)
            while name in seen:
                name += "_"
            seen.add(name)
            tables.append(
                _Table(
                    schema=sch.name,
                    name=name,
                    source=_display_path(paths, sch.data_dir / key, in_workspace),
                    path=sch.data_dir / key,
                    files=[p for p, _ in files],
                    row_count=sum(r for _, r in files),
                    in_workspace=in_workspace,
                    catalog=sch.catalog,
                )
            )
    return tables


def _delta_schema_tables(paths: CatalogPaths, sch: _Schema) -> list[_Table]:
    """The Delta tables directly in a schema's folder, each with its current files."""
    out = []
    for folder in sorted(sch.data_dir.iterdir()):
        if folder.name.startswith((".", "_")) or not delta_log.is_delta_table(folder):
            continue
        try:
            snapshot = delta_log.snapshot(folder)
            files = snapshot.files
        except (delta_log.UnsupportedDeltaTable, OSError, ValueError, KeyError, pa.ArrowException):
            continue  # unreadable here: left out, like unreadable Parquet files
        if not files:
            continue  # no data yet (DuckDB can't read an empty list of files)
        rows = [f.rows if f.rows is not None else (_parquet_rows(f.path) or 0) for f in files]
        out.append(
            _Table(
                schema=sch.name,
                name=table_name(Path(folder.name)),
                source=_display_path(paths, folder, True),
                path=folder,
                files=[f.path for f in files],
                row_count=sum(rows),
                in_workspace=True,
                catalog=sch.catalog,
                snapshot=snapshot,
            )
        )
    return out


# ------------------------------------------------------------------ DuckDB
def open_database(paths: CatalogPaths, tables: list[_Table] | None = None) -> tuple[duckdb.DuckDBPyConnection, list[_Table]]:
    """A fresh in-memory DuckDB with one view per table, locked down so it can only
    read the data folders. Tables whose files can't be read together are left out."""
    tables = find_tables(paths) if tables is None else tables
    conn = _sandbox(paths)
    made: set[tuple[str, str]] = set()
    usable = [t for t in tables if _make_view(conn, t, made)]
    conn.execute("SET lock_configuration = true")  # queries can't loosen any of the above
    return conn, usable


def _sandbox(paths: CatalogPaths) -> duckdb.DuckDBPyConnection:
    """An empty in-memory DuckDB that can only read the data folders (its configuration isn't locked yet)."""
    conn = duckdb.connect(":memory:")
    # only the folders the tables' files are in
    allowed = sorted({str(sch.data_dir.resolve()) + "/" for sch in schemas(paths) if sch.data_dir.is_dir()})
    conn.execute("SET allowed_directories = ?", [allowed])
    conn.execute("SET enable_external_access = false")  # no other files, network, extensions or writes
    conn.execute("SET autoinstall_known_extensions = false")
    conn.execute("SET TimeZone = 'UTC'")
    return conn


def _read_files(files: list[Path]) -> str:
    return f"read_parquet([{', '.join(_sql_string(str(p.resolve())) for p in files)}], union_by_name = true)"


def _make_view(conn: duckdb.DuckDBPyConnection, t: _Table, made: set[tuple[str, str]]) -> bool:
    """The table's view, and its columns when they aren't known. False: its files can't be combined.
    ``made``: the catalogs and schemas this connection has."""
    db = t.catalog or "memory"
    schema = t.schema[len(t.catalog) + 1 :] if t.catalog else t.schema
    if t.catalog and (db, "") not in made:
        conn.execute(f"ATTACH ':memory:' AS {_quote(db)}")
        made.add((db, ""))
    if schema != MAIN and (db, schema) not in made:
        conn.execute(f"CREATE SCHEMA IF NOT EXISTS {_quote(db)}.{_quote(schema)}")
        made.add((db, schema))
    try:
        conn.execute(f"CREATE VIEW {t.sql_ref} AS SELECT * FROM {_read_files(t.files)}")
        if not t.columns:
            t.columns = [(row[0], row[1]) for row in conn.execute(f"DESCRIBE {t.sql_ref}").fetchall()]
    except duckdb.Error:
        return False
    return True


class LazyDatabase:
    """``open_database`` for short requests: a table's view is made when a query names the table (making one reads
    the footer of each of its files), and a Delta table's columns are kept until it changes."""

    def __init__(self, paths: CatalogPaths):
        self.conn = _sandbox(paths)
        self._made: set[tuple[str, str]] = set()
        self._waiting: dict[str, _Table] = {}  # tables without a view yet, by name
        self._parts = 0
        self.tables: dict[str, _Table] = {}
        for t in find_tables(paths):
            if t.snapshot is not None and t.snapshot.columns:
                t.columns = t.snapshot.columns
                self._waiting[t.qualified] = t
            elif not _make_view(self.conn, t, self._made):
                continue
            elif t.snapshot is not None:
                t.snapshot.columns = t.columns
            self.tables[t.qualified] = t
        self.conn.execute("SET lock_configuration = true")

    def need(self, sql: str | None) -> bool:
        """Make the views of the tables ``sql`` names, quoted as ``_Table.sql_ref`` (None: of every table).
        Was there any to make?"""
        found = [t for t in self._waiting.values() if sql is None or t.sql_ref in sql]
        for t in found:
            del self._waiting[t.qualified]
            _make_view(self.conn, t, self._made)
        return bool(found)

    def part(self, t: _Table, column: str, values: list[str]) -> str | None:
        """A view of only the files that can hold a row whose ``column`` is one of ``values`` (written as text), with
        all the table's columns. None: no file can be left out."""
        kind = dict(t.columns).get(column)
        files = t.snapshot.may_hold(column, kind, values) if t.snapshot is not None and kind else None
        if files is None or len(files) >= len(t.files):
            return None
        reads = _read_files(files or t.files[:1])  # none: any file, for an empty answer with the right columns
        try:
            have = {r[0]: r[1] for r in self.conn.execute(f"DESCRIBE SELECT * FROM {reads}").fetchall()}
            # a column added later isn't in older files
            cols = ", ".join(
                _quote(n) if have.get(n) == k else f"CAST({_quote(n) if n in have else 'NULL'} AS {k}) AS {_quote(n)}"
                for n, k in t.columns)
            name = f"prooflix_part_{self._parts}"
            self.conn.execute(f"CREATE TEMP VIEW {_quote(name)} AS SELECT {cols} FROM {reads}")
        except duckdb.Error:
            return None
        self._parts += 1
        return _quote(name)


def _cell(value: Any) -> Any:
    """A query result value as JSON: numbers stay numbers, booleans become 0/1, dates
    and timestamps ISO 8601 text, nested values JSON text."""
    if isinstance(value, bool):
        return int(value)
    if value is None or isinstance(value, (int, float, str)):
        return value
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, dt.datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, dt.timedelta):
        return str(value)
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, (dict, list)):
        return json.dumps(value, default=str)
    return str(value)


def _statement_text(query: str) -> str:
    """A statement's text without what DuckDB keeps after it: its ";" and a comment after that
    (``select 1; -- note``), which would break the statement once it is wrapped in a subquery."""
    tokens = duckdb.tokenize(query)
    meaningful = [(at, kind) for at, kind in tokens if kind != duckdb.token_type.comment]
    if meaningful and meaningful[-1][1] == duckdb.token_type.operator and query[meaningful[-1][0]] == ";":
        query = query[: meaningful[-1][0]]
    # a trailing comment with nothing after it would swallow the subquery's closing parenthesis
    tokens = duckdb.tokenize(query)
    if tokens and tokens[-1][1] == duckdb.token_type.comment:
        query = query[: tokens[-1][0]]
    return query.strip()


def _only_select(conn: duckdb.DuckDBPyConnection, sql: str) -> str:
    """The single SELECT statement in sql (without a trailing ";"), or a 400."""
    try:
        statements = conn.extract_statements(sql)
    except duckdb.Error as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    if len(statements) != 1:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Run one statement at a time")
    if statements[0].type != duckdb.StatementType.SELECT:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "The SQL editor is read only: only queries that read data are allowed"
        )
    return _statement_text(statements[0].query)


# ------------------------------------------------------------------ routes
def _describe(tables: list[_Table]) -> list[SqlTable]:
    return [
        SqlTable(
            name=t.name,
            schema_name=t.schema,
            catalog=t.catalog,
            qualified=t.qualified,
            source=t.source,
            in_workspace=t.in_workspace,
            row_count=t.row_count,
            columns=[SqlColumn(name=n, type=k) for n, k in t.columns],
        )
        for t in tables
    ]


def _described_tables(paths: CatalogPaths) -> list[_Table]:
    conn, tables = open_database(paths)
    conn.close()
    return tables


@router.get("/tables", response_model=list[SqlTable], response_model_by_alias=True)
def list_tables(paths: CatalogPaths = Depends(get_catalog_paths)) -> list[SqlTable]:
    """The tables the SQL Editor lists: those of hidden schemas are left out (they can
    still be queried by name)."""
    hidden = set(hidden_schemas(paths))
    return [t for t in _describe(_described_tables(paths)) if t.schema_name not in hidden]


catalog_router = APIRouter(prefix="/api/catalog", tags=["catalog"])


@catalog_router.get("", response_model=list[CatalogSchema], response_model_by_alias=True)
def catalog(paths: CatalogPaths = Depends(get_catalog_paths)) -> list[CatalogSchema]:
    """Schemas and their tables. Only schemas that have at least one table are listed;
    hidden schemas are left out (see ``GET /api/catalog/hidden``)."""
    described = _describe(_described_tables(paths))
    hidden = set(hidden_schemas(paths))
    out = []
    for sch in schemas(paths):
        if sch.name in hidden:
            continue
        tables = [t for t in described if t.schema_name == sch.name]
        if not tables:
            continue
        out.append(
            CatalogSchema(
                name=sch.name,
                catalog=sch.catalog,
                location=sch.location,
                project=sch.project,
                data_dir=_display_path(paths, sch.data_dir, sch.location == "workspace"),
                tables=tables,
            )
        )
    return out


MAX_STATEMENTS = 50  # per run of the editor


class SqlStatementsIn(BaseModel):
    sql: str = Field(..., min_length=1, max_length=1_000_000)


class SqlStatement(BaseModel):
    sql: str  # without its ";" and a comment after it
    start: int  # where its part of the script starts and ends (at its ";"), counted the way the
    end: int  # browser counts a text (UTF-16 code units), so the editor finds the query at the cursor


class SqlStatements(BaseModel):
    statements: list[SqlStatement]


def _utf16_len(raw: bytes) -> int:
    return len(raw.decode("utf-8", errors="replace").encode("utf-16-le")) // 2


def split_script(sql: str) -> list[dict]:
    """The script's statements, cut at each ";" DuckDB's tokenizer sees (not one in a string, a quoted
    name or a comment). A part with only comments or blanks is no statement. A statement that doesn't
    parse is still returned: running it says why, and the others still run."""
    raw = sql.encode()
    tokens = duckdb.tokenize(sql)  # offsets in UTF-8 bytes
    cuts = [at for at, kind in tokens if kind == duckdb.token_type.operator and raw[at : at + 1] == b";"]
    out, begin = [], 0
    for cut in [*cuts, len(raw)]:
        part = raw[begin:cut].decode("utf-8", errors="replace")
        if any(kind != duckdb.token_type.comment for _, kind in duckdb.tokenize(part)):
            out.append({"sql": _statement_text(part), "start": _utf16_len(raw[:begin]),
                        "end": _utf16_len(raw[:cut])})
        begin = cut + 1
    return out


@router.post("/statements", response_model=SqlStatements)
def split_statements(body: SqlStatementsIn) -> SqlStatements:
    """The statements of a script and where each is in it. The editor runs the one at the cursor,
    or all of them, one by one through ``/query``, which still checks that each only reads."""
    statements = split_script(body.sql)
    if len(statements) > MAX_STATEMENTS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Run at most {MAX_STATEMENTS} statements at a time")
    return SqlStatements(statements=[SqlStatement(**st) for st in statements])


@router.post("/query", response_model=SqlResult)
def run_query(body: SqlQueryIn, paths: CatalogPaths = Depends(get_catalog_paths)) -> SqlResult:
    conn, _ = open_database(paths)
    sql = _only_select(conn, body.sql)
    # stop the query if it runs too long
    timer = threading.Timer(QUERY_TIMEOUT_S, conn.interrupt)
    started = time.perf_counter()
    timer.start()
    try:
        # only the first limit+1 rows are produced, however large the result would be
        result = conn.sql(f"SELECT * FROM ({sql}) AS q LIMIT {body.limit + 1}").to_arrow_table()
    except duckdb.InterruptException as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"Query took longer than {QUERY_TIMEOUT_S:g} seconds and was stopped"
        ) from exc
    except duckdb.PermissionException as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The SQL editor can only read the catalog's tables") from exc
    except duckdb.Error as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc).split("\n\n")[0]) from exc
    finally:
        timer.cancel()
        elapsed = (time.perf_counter() - started) * 1000
        conn.close()
    columns = result.column_names
    # column by column through Arrow (no extra Python packages for time zones), which
    # also keeps duplicate column names such as SELECT a, a
    kept = result.slice(0, body.limit)
    values = [kept.column(i).to_pylist() for i in range(kept.num_columns)]
    rows = [[_cell(v) for v in row] for row in zip(*values)] if values else []
    return SqlResult(
        columns=columns,
        rows=rows,
        row_count=len(rows),
        truncated=result.num_rows > body.limit,
        elapsed_ms=round(elapsed, 1),
    )


# ------------------------------------------------------------------ export / import
ExportFormat = Literal["csv", "parquet"]


def _copy_out(conn: duckdb.DuckDBPyConnection, table: _Table, target: Path, fmt: ExportFormat) -> None:
    options = "FORMAT csv, HEADER true" if fmt == "csv" else "FORMAT parquet"
    conn.execute(f"COPY (SELECT * FROM {table.sql_ref}) TO {_sql_string(str(target))} ({options})")


@catalog_router.get("/export")
def export(
    background: BackgroundTasks,
    table: str | None = Query(None, description="schema.table: export only that table"),
    schema: str | None = Query(None, description="export every table of the schema"),
    format: ExportFormat = Query("csv", description="csv, or parquet (always delivered in a ZIP)"),
    paths: CatalogPaths = Depends(get_catalog_paths),
) -> FileResponse:
    """Download a table, a schema or, with neither, the whole catalog.

    ``format=csv``: a table is a single ``.csv`` file; a schema or the catalog
    is a ZIP of CSV files. ``format=parquet``: always a ZIP of ``.parquet``
    files (one for a table). DuckDB writes the files straight from the Parquet
    sources, so large tables are never held in memory.
    """
    tables = find_tables(paths)
    if table:
        picked = [t for t in tables if f"{t.schema}.{t.name}" == table]
        if not picked:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Table '{table}' not found")
        base = table
    else:
        picked = [t for t in tables if schema is None or t.schema == schema]
        if schema is not None and not picked:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Schema '{schema}' has no tables")
        base = schema or "catalog"

    work = Path(tempfile.mkdtemp(prefix="prooflix-export-"))
    background.add_task(shutil.rmtree, work, True)
    # This connection writes into the temporary folder, so it is the internal, unlocked
    # kind; no user SQL ever runs on it.
    conn = duckdb.connect(":memory:")
    try:
        conn.execute("SET TimeZone = 'UTC'")
        checked, picked = open_database(paths, picked)  # keep only tables DuckDB can read
        checked.close()
        for t in picked:
            files = "[" + ", ".join(_sql_string(str(p.resolve())) for p in t.files) + "]"
            if t.catalog:
                conn.execute(f"ATTACH IF NOT EXISTS ':memory:' AS {_quote(t.catalog)}")
            db, sch = (t.catalog, t.schema[len(t.catalog) + 1 :]) if t.catalog else ("memory", t.schema)
            if sch != MAIN:
                conn.execute(f"CREATE SCHEMA IF NOT EXISTS {_quote(db)}.{_quote(sch)}")
            conn.execute(f"CREATE OR REPLACE VIEW {t.sql_ref} AS SELECT * FROM read_parquet({files}, union_by_name = true)")
        if table and format == "csv":
            target = work / f"{base}.csv"
            _copy_out(conn, picked[0], target, "csv")
            return FileResponse(target, media_type="text/csv", filename=target.name)
        zipped = work / (f"{base}.zip" if format == "csv" else f"{base}-parquet.zip")
        with zipfile.ZipFile(zipped, "w", zipfile.ZIP_DEFLATED) as zf:
            for t in picked:
                if table:
                    name = f"{t.schema}.{t.name}.{format}"
                elif schema:
                    name = f"{t.name}.{format}"
                else:
                    name = f"{t.schema}/{t.name}.{format}"
                part = work / f"part-{len(zf.namelist())}.{format}"
                _copy_out(conn, t, part, format)
                zf.write(part, name)
                part.unlink()
        return FileResponse(zipped, media_type="application/zip", filename=zipped.name)
    finally:
        conn.close()


class CatalogImportFile(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)  # file name, e.g. "orders.parquet"
    content_base64: str


class CatalogImportIn(BaseModel):
    schema_name: str = Field(..., min_length=1, max_length=64, alias="schema")
    files: list[CatalogImportFile] = Field(..., min_length=1, max_length=100)
    overwrite: bool = False

    model_config = {"populate_by_name": True}


class CatalogImportResult(BaseModel):
    schema_name: str = Field(serialization_alias="schema")
    folder: str  # the data folder the files were written to, relative to the workspace
    tables: list[str]
    created_schema: bool


MAX_CATALOG_IMPORT_BYTES = 50 * 1024 * 1024


@catalog_router.post("/import", response_model=CatalogImportResult, response_model_by_alias=True)
def import_tables(
    body: CatalogImportIn, paths: CatalogPaths = Depends(get_catalog_paths)
) -> CatalogImportResult:
    """Add Parquet files as tables of a schema.

    An existing schema gets the files in its folder (a project's ``data/``, or
    its catalog folder). A new schema name creates a folder for it in the
    catalog folder, outside the workspace. Nothing is written if any file is
    not a readable table, or if a table already exists and ``overwrite`` is
    false (409 with the conflicting names).
    """
    existing = {sch.name: sch for sch in schemas(paths)}
    requested = body.schema_name.strip()
    target = existing.get(requested) or existing.get(schema_name(requested))
    if target is not None:
        schema, data_dir = target.name, target.data_dir
        created = not data_dir.is_dir() and target.name != MAIN
    else:
        schema = schema_name(requested)
        folder = re.sub(r"[^0-9A-Za-z_-]+", "-", requested).strip("-_") or schema
        if folder.startswith((".", "_")):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"'{requested}' can't be used as a schema name")
        data_dir = paths.catalog_dir / folder
        created = True

    decoded: dict[str, bytes] = {}
    total = 0
    errors: list[str] = []
    for f in body.files:
        name = Path(f.name.replace("\\", "/")).name
        if name.startswith((".", "_")) or Path(name).suffix.lower() != DATA_SUFFIX:
            errors.append(f"'{f.name}': only Parquet (.parquet) files can be imported")
            continue
        try:
            data = base64.b64decode(f.content_base64, validate=True)
        except (binascii.Error, ValueError):
            errors.append(f"'{f.name}' is not valid base64")
            continue
        total += len(data)
        decoded[name] = data
    if total > MAX_CATALOG_IMPORT_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Import is larger than 50 MB")

    for name, data in decoded.items():
        try:
            meta = pq.ParquetFile(io.BytesIO(data)).metadata
            if not meta.num_columns:
                raise ValueError
        except (pa.ArrowException, OSError, ValueError):
            errors.append(f"'{name}' could not be read as a Parquet table")
    if errors:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail={"errors": errors})

    names = {name: table_name(Path(name)) for name in decoded}
    current = {t.name for t in find_tables(paths) if t.schema == schema}
    conflicts = sorted(t for t in names.values() if t in current)
    if conflicts and not body.overwrite:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "errors": [f"{len(conflicts)} table(s) already exist in {schema}; choose overwrite to replace them"],
                "conflicts": conflicts,
            },
        )

    data_dir.mkdir(parents=True, exist_ok=True)
    for name, data in decoded.items():
        (data_dir / name).write_bytes(data)

    final = next(sch for sch in schemas(paths) if sch.data_dir.resolve() == data_dir.resolve())
    return CatalogImportResult(
        schema_name=final.name,
        folder=_display_path(paths, data_dir, final.location == "workspace"),
        tables=sorted(names.values()),
        created_schema=created,
    )


# ------------------------------------------------------------------ drop a schema
# Dropping a schema either hides it (the GUI no longer lists it; its data stays in the
# data lake and it can be restored) or deletes its tables' files permanently.
HIDDEN_FILE = Path(".prooflix") / "catalog.json"  # {"hidden_schemas": ["tenant1.bronze", ...]}
_hidden_lock = threading.Lock()


def _hidden_file(paths: CatalogPaths) -> Path:
    return paths.root / HIDDEN_FILE


def hidden_schemas(paths: CatalogPaths) -> list[str]:
    """Schemas the user hid from the GUI, for the active workspace."""
    file = _hidden_file(paths)
    if not file.is_file():
        return []
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        names = data.get("hidden_schemas", [])
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            raise ValueError
    except (OSError, ValueError, AttributeError) as exc:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            f"Can't read {HIDDEN_FILE.as_posix()} in the workspace; fix or delete it",
        ) from exc
    return sorted(set(names))


def _set_hidden(paths: CatalogPaths, name: str, hidden: bool) -> list[str]:
    """Hide or show a schema (read-modify-write under one lock, written atomically)."""
    with _hidden_lock:
        names = set(hidden_schemas(paths))
        names = names | {name} if hidden else names - {name}
        file = _hidden_file(paths)
        file.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=file.parent, prefix=".catalog.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"hidden_schemas": sorted(names)}, fh, indent=2)
            os.replace(tmp, file)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return sorted(names)


def _require_admin_when_signed_in(request: Request) -> None:
    """With PROOFLIX_AUTH on, only an admin may delete data (the middleware already
    checked the user has the Catalog tab)."""
    if not request.app.state.settings.auth:
        return
    user = getattr(request.state, "user", None)
    if user is None or user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an admin can delete a schema's data; ask an admin")


def _delete_schema_tables(paths: CatalogPaths, sch: _Schema, tables: list[_Table]) -> list[str]:
    """Delete each table's folder (or file) inside the schema's folder, then the
    folders left empty. Other files in the schema's folder are kept."""
    root = sch.data_dir.resolve()
    targets = []
    for t in tables:
        if t.path is None:
            continue
        target = t.path
        # never anything outside the schema's folder, nor the folder itself
        if target.resolve() == root or not target.resolve().is_relative_to(root):
            raise HTTPException(status.HTTP_409_CONFLICT, f"Table {t.qualified} is outside {sch.name}'s folder")
        targets.append((t, target))
    deleted = []
    for t, target in targets:
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.is_dir():
            shutil.rmtree(target)
        deleted.append(t.name)
    # folders left empty inside the schema's folder, deepest first
    for folder in sorted((p for p in sch.data_dir.rglob("*") if p.is_dir() and not p.is_symlink()),
                         key=lambda p: len(p.parts), reverse=True):
        if not any(folder.iterdir()):
            folder.rmdir()
    # the schema's own folder, when it is only that schema's (not main or a project's data/)
    if sch.name != MAIN and not sch.project and sch.data_dir.is_dir() and not any(sch.data_dir.iterdir()):
        sch.data_dir.rmdir()
        # and, for a schema in a catalog, the folders above it left empty, up to the data lake folder
        data = (paths.root / "data").resolve()
        folder = sch.data_dir.parent
        while sch.catalog and folder.resolve().is_relative_to(data) and folder.resolve() != data:
            if any(folder.iterdir()):
                break
            folder.rmdir()
            folder = folder.parent
    return sorted(deleted)


class DropSchemaResult(BaseModel):
    schema_name: str = Field(serialization_alias="schema")
    mode: Literal["hide", "delete"]
    deleted_tables: list[str]  # with mode=delete; [] when hidden


@catalog_router.get("/hidden", response_model=list[str])
def list_hidden(paths: CatalogPaths = Depends(get_catalog_paths)) -> list[str]:
    """Hidden schemas that still exist (their data is still in the data lake)."""
    existing = {sch.name for sch in schemas(paths)}
    return [n for n in hidden_schemas(paths) if n in existing]


@catalog_router.delete("/hidden/{schema}", status_code=status.HTTP_204_NO_CONTENT)
def restore_schema(schema: str, paths: CatalogPaths = Depends(get_catalog_paths)) -> Response:
    """Show a hidden schema in the GUI again."""
    if schema not in hidden_schemas(paths):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Schema '{schema}' is not hidden")
    _set_hidden(paths, schema, False)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@catalog_router.delete("/schemas/{schema}", response_model=DropSchemaResult, response_model_by_alias=True)
def drop_schema(
    schema: str,
    request: Request,
    mode: Literal["hide", "delete"] = Query(..., description="hide: only from the GUI; delete: its tables' files"),
    paths: CatalogPaths = Depends(get_catalog_paths),
) -> DropSchemaResult:
    """Drop a schema from the catalog.

    ``mode=hide`` leaves the data lake as it is: the Catalog and the SQL Editor's table
    list stop showing the schema (it can still be queried by name) until it is restored
    with ``DELETE /api/catalog/hidden/{schema}``. ``mode=delete`` permanently deletes
    the folder (or file) of every table in the schema, then the folders left empty;
    admins only when users are on. Unity Catalog registrations are not touched.
    """
    sch = next((s for s in schemas(paths) if s.name == schema), None)
    tables = [t for t in find_tables(paths) if t.schema == schema]
    if sch is None or not tables:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Schema '{schema}' not found")
    if mode == "hide":
        _set_hidden(paths, schema, True)
        return DropSchemaResult(schema_name=schema, mode="hide", deleted_tables=[])
    _require_admin_when_signed_in(request)
    deleted = _delete_schema_tables(paths, sch, tables)
    if schema in hidden_schemas(paths):
        _set_hidden(paths, schema, False)
    return DropSchemaResult(schema_name=schema, mode="delete", deleted_tables=deleted)


class DropCatalogResult(BaseModel):
    catalog: str
    mode: Literal["hide", "delete"]
    schemas: list[str]  # the catalog's schemas that were hidden or deleted
    deleted_tables: list[str]  # with mode=delete, qualified ("tenant1.bronze.accounts"); [] when hidden


@catalog_router.delete("/catalogs/{catalog}", response_model=DropCatalogResult)
def drop_catalog(
    catalog: str,
    request: Request,
    mode: Literal["hide", "delete"] = Query(..., description="hide: only from the GUI; delete: its tables' files"),
    paths: CatalogPaths = Depends(get_catalog_paths),
) -> DropCatalogResult:
    """Drop every schema of a catalog (a tenant such as ``tenant1``), as
    ``DELETE /api/catalog/schemas/{schema}`` does for one: ``mode=hide`` hides each
    schema that has tables; ``mode=delete`` (admins only when users are on) deletes
    their tables' files, then the folders left empty up to the data lake folder.
    """
    tables = find_tables(paths)
    picked = [(sch, [t for t in tables if t.schema == sch.name]) for sch in schemas(paths) if sch.catalog == catalog]
    picked = [(sch, ts) for sch, ts in picked if ts]
    if not picked:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Catalog '{catalog}' not found")
    names = [sch.name for sch, _ in picked]
    if mode == "hide":
        for name in names:
            _set_hidden(paths, name, True)
        return DropCatalogResult(catalog=catalog, mode="hide", schemas=names, deleted_tables=[])
    _require_admin_when_signed_in(request)
    deleted: list[str] = []
    for sch, ts in picked:
        deleted += [f"{sch.name}.{name}" for name in _delete_schema_tables(paths, sch, ts)]
    hidden = set(hidden_schemas(paths))
    for name in names:
        if name in hidden:
            _set_hidden(paths, name, False)
    return DropCatalogResult(catalog=catalog, mode="delete", schemas=names, deleted_tables=deleted)
