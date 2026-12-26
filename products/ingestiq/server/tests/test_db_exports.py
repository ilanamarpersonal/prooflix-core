"""Database exports: gold tables copied out to a database (the Exports tab)."""

from __future__ import annotations

import time
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from prooflix import clickhouse
from prooflix.api import db_exports as exports_api
from prooflix.config import Settings
from prooflix.connections import DatabaseUnreachable
from prooflix.main import create_app
from prooflix.tasks import db_export

PG = {"kind": "postgresql", "host": "db", "database": "bank", "user": "u", "password": "s3cret"}
CH = {"kind": "clickhouse", "host": "ch", "database": "sales", "user": "default", "password": "x"}
KAFKA = {"kind": "kafka", "host": "broker"}


def table(name: str = "balances", source: str = "tenant1.gold.balances", schema: str = "public") -> dict:
    return {"source": source, "schema": schema, "table": name}


def _app(tmp_path: Path, auth: bool = False):
    ws = tmp_path / "ws"
    (ws / "pipelines").mkdir(parents=True)
    (ws / "src" / "runtime").mkdir(parents=True)
    (ws / "src" / "runtime" / "spark_session.py").write_text("def get_spark(ctx=None):\n    return None\n")
    return create_app(Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "catalog",
                               auth=auth)), ws


@pytest.fixture
def client(tmp_path: Path, monkeypatch):
    there: dict[tuple[str, str], str] = {}  # what the pretend database holds
    monkeypatch.setattr(exports_api, "existing_table", lambda conn, schema, name: there.get((schema, name)))
    app, ws = _app(tmp_path)
    with TestClient(app) as c:
        for name, body in {"reporting": PG, "warehouse": CH, "events": KAFKA}.items():
            assert c.put(f"/api/ingestion/connections/{name}", json=body).status_code == 200
        yield c, ws, there


def test_an_export_is_a_pipeline_of_its_task(client):
    c, ws, _ = client
    body = {"name": "Balances out", "connection": "reporting", "tables": [table()],
            "schedule": {"cron": "0 6 * * *", "timezone": "UTC", "enabled": True}}
    made = c.put("/api/ingestion/exports/balances_out?create_only=true", json=body)
    assert made.status_code == 201, made.text
    assert made.json()["schedule"]["cron"] == "0 6 * * *" and made.json()["tables"] == [table()]
    text = (ws / "pipelines" / "balances_out.yaml").read_text()
    assert db_export.__name__ + ":run" in text and "s3cret" not in text
    listed = c.get("/api/ingestion/exports").json()
    assert [e["id"] for e in listed["exports"]] == ["balances_out"] and listed["task_ready"]
    assert {d["name"]: d["default_schema"] for d in listed["destinations"]} == \
        {"reporting": "public", "warehouse": "sales"}  # not Kafka
    assert c.get("/api/ingestion/jobs").json()["jobs"] == []  # not an ingestion job
    assert c.put("/api/ingestion/exports/balances_out?create_only=true", json=body).status_code == 409
    used = c.delete("/api/ingestion/connections/reporting")
    assert used.status_code == 409 and "balances_out" in used.json()["detail"]
    assert c.delete("/api/ingestion/exports/balances_out").status_code == 204
    assert c.delete("/api/ingestion/exports/balances_out").status_code == 404


def test_only_gold_tables_and_plain_names(client):
    c, _, _ = client
    for bad in (table(source="tenant1.silver.x"), table(source="tenant1.gold.x; DROP TABLE y"),
                table(name="a`b"), table(name="t" * 49), table(schema="a b"), table(name="")):
        assert c.put("/api/ingestion/exports/e", json={"connection": "reporting", "tables": [bad]}).status_code == 422
    twice = [table(), table("BALANCES", "tenant1.gold.other")]
    assert c.put("/api/ingestion/exports/e", json={"connection": "reporting", "tables": twice}).status_code == 422
    for conn in ("events", "nowhere"):
        r = c.put("/api/ingestion/exports/e", json={"connection": conn, "tables": [table()]})
        assert r.status_code == 422, r.text


def test_a_table_that_is_there_needs_a_yes(client, monkeypatch):
    c, _, there = client
    there[("public", "balances")] = "TABLE"
    there[("public", "v")] = "VIEW"
    body = {"connection": "reporting", "tables": [table()]}
    refused = c.put("/api/ingestion/exports/e", json=body)
    assert refused.status_code == 409 and refused.json()["detail"]["tables"] == ["public.balances"]
    assert c.get("/api/ingestion/exports").json()["exports"] == []
    assert c.put("/api/ingestion/exports/e?replace_existing=true", json=body).status_code == 201
    assert c.put("/api/ingestion/exports/e", json=body).status_code == 200  # its own table now: no question
    view = {"connection": "reporting", "tables": [table("v")]}
    assert c.put("/api/ingestion/exports/e2?replace_existing=true", json=view).status_code == 422
    other = c.put("/api/ingestion/exports/e2?replace_existing=true", json=body)
    assert other.status_code == 409 and "already writes" in other.json()["detail"]

    def down(*_):
        raise DatabaseUnreachable("no route to host")

    monkeypatch.setattr(exports_api, "existing_table", down)
    assert c.put("/api/ingestion/exports/e3", json={"connection": "reporting", "tables": [table("n")]}).status_code == 502


def test_a_table_is_overwritten_or_merged_by_key(client):
    c, ws, there = client
    merged = {**table(), "mode": "merge", "keys": ["account_id", "day"]}
    body = {"connection": "reporting", "tables": [merged, {**table("b"), "mode": "overwrite", "keys": ["x"]}]}
    assert c.put("/api/ingestion/exports/e", json=body).json()["tables"] == [merged, table("b")]
    assert "mode: merge" in (ws / "pipelines" / "e.yaml").read_text()
    for keys in ([], [" "], ["id", "ID"]):
        bad = {"connection": "reporting", "tables": [{**merged, "keys": keys}]}
        assert c.put("/api/ingestion/exports/e", json=bad).status_code == 422, keys
    # overwriting a table it merged into would delete the rows of others: asked again
    there[("public", "balances")] = "TABLE"
    assert c.put("/api/ingestion/exports/e", json=body).status_code == 200
    over = {"connection": "reporting", "tables": [table()]}
    assert c.put("/api/ingestion/exports/e", json=over).status_code == 409
    assert c.put("/api/ingestion/exports/e?replace_existing=true", json=over).status_code == 200
    assert c.put("/api/ingestion/exports/e", json=body).status_code == 200


def test_an_export_never_takes_over_another_pipeline(client):
    c, ws, _ = client
    (ws / "pipelines" / "mine.yaml").write_text("tasks:\n- key: a\n  type: python\n  entrypoint: x.y:run\n")
    body = {"connection": "reporting", "tables": [table()]}
    assert c.put("/api/ingestion/exports/mine", json=body).status_code == 409
    assert c.delete("/api/ingestion/exports/mine").status_code == 404
    assert c.post("/api/ingestion/exports/mine/runs").status_code == 404


def test_a_run_calls_the_task(client, monkeypatch):
    c, _, _ = client
    seen = []

    def run(connection, tables, ctx=None):
        seen.append((ctx.connection(connection)["kind"], tables))
        return {"rows": 3}

    monkeypatch.setattr(db_export, "run", run)
    c.put("/api/ingestion/exports/e", json={"connection": "warehouse", "tables": [table(schema="sales")]})
    started = c.post("/api/ingestion/exports/e/runs")
    assert started.status_code == 202
    for _ in range(200):
        done = c.get(f"/api/runs/{started.json()['id']}").json()
        if done["status"] in ("SUCCEEDED", "FAILED"):
            break
        time.sleep(0.05)
    assert done["status"] == "SUCCEEDED", done
    assert seen == [("clickhouse", [table(schema="sales")])]


def test_exports_need_both_tabs(tmp_path: Path):
    app, _ = _app(tmp_path, auth=True)
    with TestClient(app) as admin:
        first = {"username": "root", "password": "Adm1n-pass-word!"}
        assert admin.post("/api/auth/setup", json=first).status_code < 300
        for name, tabs in {"both": ["ingestion", "catalog"], "one": ["ingestion"], "cat": ["catalog"]}.items():
            made = admin.post("/api/users", json={"username": name, "password": "Us3r-pass-word!", "tabs": tabs})
            assert made.status_code < 300, made.text
        for name, code in {"both": 200, "one": 403, "cat": 403}.items():
            user = TestClient(app)
            assert user.post("/api/auth/login",
                             json={"username": name, "password": "Us3r-pass-word!"}).status_code == 200
            assert user.get("/api/ingestion/exports").status_code == code, name


def test_nothing_is_ingested_from_clickhouse(client):
    c, _, _ = client
    r = c.put("/api/ingestion/jobs/j", json={"connection": "warehouse", "tables": [{"source": "a.b", "target": "b"}]})
    assert r.status_code == 422 and "only exported" in r.json()["detail"]


# ------------------------------------------------------------ the task
def test_run_exports_every_table_it_can(monkeypatch):
    class Ref:
        def __init__(self, name):
            self.name = name

    class Runtime:
        read = property(lambda self: self)
        get_spark = lambda self, ctx: self  # noqa: E731
        table = lambda self, *a: a[0] if len(a) == 1 else Ref("tenant1." + ".".join(a))  # noqa: E731
        tenant_catalog = lambda self, ctx, schemas, catalog: self  # noqa: E731

    class Ctx:
        lines: list[str] = []
        log = lines.append

        def connection(self, name):
            return {"kind": "postgresql", "jdbc_url": "jdbc:x", "password": "s3cret"}

    def send(conn, df, schema, name, keys):
        sent.append(keys)
        if name == "bad":
            raise RuntimeError("login with s3cret failed")
        return 7, "table created"

    sent: list = []
    monkeypatch.setattr(db_export, "workspace_runtime", Runtime)
    monkeypatch.setattr(db_export, "flat", lambda df: df)
    monkeypatch.setattr(db_export, "to_database", send)
    out = db_export.run("reporting", [table()], ctx=Ctx())
    assert out == {"tables": {"public.balances": 7}, "rows": 7, "connection": "reporting"}
    with pytest.raises(RuntimeError, match="1 of 2 tables") as e:
        db_export.run("reporting", [table("bad"), table()], ctx=Ctx())
    assert "s3cret" not in str(e.value) and "s3cret" not in "".join(Ctx.lines)
    assert sum("7 rows" in line for line in Ctx.lines) == 2  # the good table was exported both times
    db_export.run("reporting", [{**table(), "mode": "merge", "keys": ["id"]}, table("other")], ctx=Ctx())
    assert sent[-2:] == [["id"], None]
    with pytest.raises(RuntimeError, match="needs the key columns"):
        db_export.run("reporting", [{**table(), "mode": "merge"}], ctx=Ctx())
    with pytest.raises(ValueError, match="only gold"):
        db_export.run("reporting", [table(source="tenant1.bronze.x")], ctx=Ctx())


class FakeHouse(clickhouse.ClickHouse):
    """Records the statements; its table has the columns given. ``bad``: the key check that finds rows."""

    bad = ""

    def __init__(self, engine: str | None, have=(), fail: bool = False):
        super().__init__("http://ch:8123")
        self.engine, self.have, self.fail, self.sql = engine, have, fail, []

    def execute(self, sql, timeout=None):
        self.sql.append(sql)
        if "HAVING" in sql or "IS NULL" in sql:
            return "1" if self.bad and self.bad in sql else "0"
        return "1" if " IN (SELECT" in sql else "2" if "count()" in sql else ""

    def rows(self, sql):
        if "system.databases" in sql:
            return [{"1": 1}]
        if "system.tables" in sql:
            return [{"engine": self.engine}] if self.engine else []
        return [{"name": n, "type": t} for n, t in self.have]

    def insert_parquet(self, table, path):
        if self.fail:
            raise clickhouse.ClickHouseError("disk full")


@pytest.fixture
def parquet(tmp_path: Path) -> list[Path]:
    file = tmp_path / "rows.parquet"
    pq.write_table(pa.table({"id": pa.array([1, 2], pa.int64()), "name": ["a", None]}), file)
    return [file]


def test_clickhouse_swaps_whole_tables(parquet):
    new = FakeHouse(None)
    assert clickhouse.load(new, parquet, "sales", "t") == {"rows": 2, "replaced": False, "updated": 0}
    assert any("`id` Nullable(Int64), `name` Nullable(String)" in s for s in new.sql)
    assert any(s.startswith("RENAME TABLE") for s in new.sql)
    same = FakeHouse("MergeTree", [("id", "Nullable(Int64)"), ("name", "Nullable(String)")])
    assert clickhouse.load(same, parquet, "sales", "t")["replaced"]
    assert "CREATE TABLE `sales`.`t__prooflix_new` AS `sales`.`t`" in same.sql  # keeps its sorting key
    assert any(s.startswith("EXCHANGE TABLES") for s in same.sql)


def test_clickhouse_leaves_the_old_table_after_a_failure(parquet):
    ch = FakeHouse("MergeTree", fail=True)
    with pytest.raises(clickhouse.ClickHouseError, match="disk full"):
        clickhouse.load(ch, parquet, "sales", "t")
    assert not any(s.startswith(("EXCHANGE", "RENAME")) for s in ch.sql)
    assert ch.sql[-1] == "DROP TABLE IF EXISTS `sales`.`t__prooflix_new`"
    with pytest.raises(clickhouse.ClickHouseError, match="is a view"):
        clickhouse.load(FakeHouse("MaterializedView"), parquet, "sales", "t")


def test_clickhouse_merges_by_key(parquet):
    cols = [("id", "Int64"), ("name", "Nullable(String)")]
    ch = FakeHouse("MergeTree", cols)
    assert clickhouse.load(ch, parquet, "sales", "t", ["id"]) == {"rows": 2, "replaced": True, "updated": 1}
    kept = next(i for i, s in enumerate(ch.sql) if s.startswith("INSERT INTO"))
    assert "WHERE (`id`) NOT IN" in ch.sql[kept] and "transform_null_in = 1" in ch.sql[kept]
    assert ch.sql[kept + 1].startswith("EXCHANGE TABLES")
    for bad, message in {"HAVING": "same key", "IS NULL": "no value"}.items():
        ch = FakeHouse("MergeTree", cols)
        ch.bad = bad
        with pytest.raises(clickhouse.ClickHouseError, match=message):
            clickhouse.load(ch, parquet, "sales", "t", ["id"])
        assert not any(s.startswith("EXCHANGE") for s in ch.sql)
    with pytest.raises(clickhouse.ClickHouseError, match="different columns"):
        clickhouse.load(FakeHouse("MergeTree", [*cols, ("theirs", "String")]), parquet, "sales", "t", ["id"])


def test_column_types_keep_the_values():
    types = pytest.importorskip("pyspark.sql.types")
    fields = types.StructType().add("at", "timestamp").add("n", "decimal(12,2)").add("Text", "string").fields
    assert db_export.column_types("mysql", fields) == "`at` DATETIME(6), `n` DECIMAL(12, 2), `Text` LONGTEXT"
    assert db_export.column_types("oracle", fields, {"Text"}) == \
        '"at" TIMESTAMP(6), "n" NUMBER(12, 2), "Text" CLOB'
    assert db_export.column_types("mysql", fields, collations={"Text": "latin1_bin"}).endswith("LONGTEXT COLLATE latin1_bin")
    with pytest.raises(ValueError, match="no type"):
        db_export.column_types("sqlserver", types.StructType().add("x", types.DayTimeIntervalType()).fields)
