"""Database connections and ingestion jobs (the Ingestion tab)."""

from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from prooflix.config import Settings
from prooflix.connections import KINDS, MASK, Connection, ConnectionStore, _clean
from prooflix.engine.context import TaskContext
from prooflix.ingestion import ENTRYPOINT
from prooflix.main import create_app


def test_jdbc_urls_per_type():
    oracle = Connection("o", "oracle", "db", 1521, "FREEPDB1", "u", options={"connect_by": "service"})
    assert oracle.jdbc_url == "jdbc:oracle:thin:@//db:1521/FREEPDB1"
    oracle.options = {"connect_by": "sid"}
    assert oracle.jdbc_url == "jdbc:oracle:thin:@db:1521:FREEPDB1"
    mssql = Connection("s", "sqlserver", "db", 1433, "bank", "u", options={"encrypt": True})
    assert mssql.jdbc_url == "jdbc:sqlserver://db:1433;databaseName=bank;encrypt=true;trustServerCertificate=false"
    assert Connection("m", "mysql", "db", 3306, "bank", "u").jdbc_url == "jdbc:mysql://db:3306/bank?permitMysqlScheme"
    assert Connection("p", "postgresql", "db", 5432, "bank", "u").jdbc_url == "jdbc:postgresql://db:5432/bank"
    assert {k: v.driver for k, v in KINDS.items()} == {
        "oracle": "oracle.jdbc.OracleDriver",
        "sqlserver": "com.microsoft.sqlserver.jdbc.SQLServerDriver",
        "mysql": "org.mariadb.jdbc.Driver",
        "postgresql": "org.postgresql.Driver",
        "kafka": "", "clickhouse": "", "s3": "", "azure": "", "gcs": "",
    }
    kafka = Connection("k", "kafka", "broker", 9092, "", "")
    assert kafka.jdbc_url == "broker:9092"  # a Kafka connection's address is its bootstrap server


@pytest.mark.parametrize(
    ("kind", "type_", "scale", "ok"),
    [
        ("postgresql", "TIMESTAMP WITHOUT TIME ZONE", None, True),
        ("postgresql", "TEXT", None, False),
        ("mysql", "INT(11) UNSIGNED", 0, True),
        ("mysql", "DATETIME(6)", None, True),
        ("mysql", "DECIMAL(12,2)", 2, False),
        ("sqlserver", "DATETIME2", None, True),
        ("sqlserver", "TIMESTAMP", None, False),  # rowversion
        ("oracle", "NUMBER", 0, True),
        ("oracle", "NUMBER", 2, False),
        ("oracle", "TIMESTAMP(6)", 6, True),
    ],
)
def test_watermark_columns(kind, type_, scale, ok):
    assert KINDS[kind].watermark(type_, scale) is ok


def test_store_keeps_password_private(tmp_path: Path):
    store = ConnectionStore(tmp_path)
    store.save(Connection("bankdb", "oracle", "db", 1521, "XE", "u", "s3cret",
                          {"connect_by": "sid", "encrypt": True}))  # encrypt isn't an Oracle field
    assert stat.S_IMODE((tmp_path / "connections.json").stat().st_mode) == 0o600
    assert store.get("bankdb").options == {"connect_by": "sid"}
    assert store.get("bankdb").public()["password"] == MASK
    store.save(Connection("bankdb", "oracle", "db2", 1521, "XE", "u", MASK, {"connect_by": "sid"}))
    assert store.get("bankdb").password == "s3cret" and store.get("bankdb").host == "db2"
    with pytest.raises(ValueError):
        store.save(Connection("Bad Name", "oracle", "db", 1, "x", "u"))
    assert store.delete("bankdb") and store.get("bankdb") is None


def test_errors_never_show_the_password():
    assert "s3cret" not in _clean(RuntimeError("login failed for password s3cret"), "s3cret")
    assert _clean(Exception({"M": "password authentication failed", "C": "28P01"}), "x") == \
        "password authentication failed"


def test_task_context_connection():
    ctx = TaskContext("r", "r", "p", "t", 1, Path("."), _connections=lambda n: {"name": n} if n == "a" else None)
    assert ctx.connection("a") == {"name": "a"}
    with pytest.raises(KeyError, match="Ingestion tab"):
        ctx.connection("b")


@pytest.fixture
def client(tmp_path: Path, monkeypatch):
    ws = tmp_path / "ws"
    (ws / "pipelines").mkdir(parents=True)
    (ws / "src" / "runtime").mkdir(parents=True)
    (ws / "src" / "runtime" / "spark_session.py").write_text("def get_spark(ctx=None):\n    return None\n")

    # the platform task needs Spark; here it only shows what it was given
    def run(connection, tables, start_date=None, from_date=None, to_date=None, ctx=None):
        return ctx.connection(connection)["jdbc_url"]

    monkeypatch.setattr("prooflix.tasks.jdbc_ingest.run", run)
    settings = Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "catalog")
    with TestClient(create_app(settings)) as c:
        yield c, ws


JOB = {
    "name": "Bank",
    "connection": "bankdb",
    "start_date": "2024-06-01",
    "schedule": {"cron": "0 2 * * *", "timezone": "UTC", "enabled": True},
    "tables": [{"source": "core.accounts", "target": "bankdb_accounts", "columns": ["id", "updated_at"],
                "watermark": "updated_at"}],
}


def test_connection_and_job_api(client):
    c, ws = client
    kinds = c.get("/api/ingestion/kinds").json()
    assert [k["kind"] for k in kinds] == ["oracle", "sqlserver", "mysql", "postgresql", "kafka", "clickhouse", "s3", "azure",
                                         "gcs"]
    oracle_fields = [f["key"] for f in kinds[0]["fields"]]
    assert "connect_by" in oracle_fields and "encrypt" not in oracle_fields

    r = c.put("/api/ingestion/connections/bankdb", json={
        "kind": "postgresql", "host": "db", "database": "bank", "user": "u", "password": "pw"})
    assert r.status_code == 200 and r.json()["port"] == 5432 and r.json()["password"] == MASK

    assert c.put("/api/ingestion/jobs/ingest_bank?create_only=true", json={**JOB, "connection": "nope"}).status_code == 422
    r = c.put("/api/ingestion/jobs/ingest_bank?create_only=true", json=JOB)
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["schedule"]["cron"] == "0 2 * * *" and job["schedule"]["next_run"]
    doc = yaml.safe_load((ws / "pipelines" / "ingest_bank.yaml").read_text())
    assert doc["tasks"][0]["entrypoint"] == ENTRYPOINT
    assert doc["tasks"][0]["parameters"]["tables"][0]["watermark"] == "updated_at"
    assert "pw" not in (ws / "pipelines" / "ingest_bank.yaml").read_text()

    # saving again with no schedule removes it; the id can't be created twice
    assert c.put("/api/ingestion/jobs/ingest_bank?create_only=true", json=JOB).status_code == 409
    r = c.put("/api/ingestion/jobs/ingest_bank", json={**JOB, "schedule": None})
    assert r.json()["schedule"] is None
    assert [j["id"] for j in c.get("/api/ingestion/jobs").json()["jobs"]] == ["ingest_bank"]

    # the connection is in use
    assert c.delete("/api/ingestion/connections/bankdb").status_code == 409

    # a run hands the task the connection through ctx.connection
    run = c.post("/api/pipelines/ingest_bank/runs", json={}).json()
    for _ in range(100):
        run = c.get(f"/api/runs/{run['id']}").json()
        if run["status"] in ("SUCCEEDED", "FAILED"):
            break
        import time
        time.sleep(0.05)
    assert run["status"] == "SUCCEEDED", run
    assert json.dumps(run).count("jdbc:postgresql://db:5432/bank") >= 1

    assert c.delete("/api/ingestion/jobs/ingest_bank").status_code == 204
    assert c.delete("/api/ingestion/connections/bankdb").status_code == 204


def test_watermark_must_be_copied(client):
    c, _ = client
    c.put("/api/ingestion/connections/bankdb", json={"kind": "mysql", "host": "db", "database": "b", "user": "u"})
    bad = {**JOB, "tables": [{**JOB["tables"][0], "columns": ["id"]}]}
    assert c.put("/api/ingestion/jobs/ingest_bank", json=bad).status_code == 422


def test_jobs_take_keys_and_a_date_range(client):
    c, ws = client
    c.put("/api/ingestion/connections/bankdb", json={"kind": "mysql", "host": "db", "database": "b", "user": "u"})
    job = {**JOB, "tables": [{**JOB["tables"][0], "keys": ["id"]}]}
    assert c.put("/api/ingestion/jobs/ingest_bank", json=job).status_code == 201
    doc = yaml.safe_load((ws / "pipelines" / "ingest_bank.yaml").read_text())
    assert doc["parameters"] == {"from_date": None, "to_date": None}
    params = doc["tasks"][0]["parameters"]
    assert params["tables"][0]["keys"] == ["id"]
    assert params["from_date"] == "${params.from_date}"
    # a key that isn't copied is refused
    bad = {**JOB, "tables": [{**JOB["tables"][0], "keys": ["name"]}]}
    assert c.put("/api/ingestion/jobs/ingest_bank", json=bad).status_code == 422

    B = "/api/ingestion/jobs/ingest_bank/runs"
    assert c.post(B, json={"from_date": "2024-05-01", "to_date": "2024-04-01"}).status_code == 422
    assert c.post(B, json={"from_date": "May 1"}).status_code == 422
    assert c.post("/api/ingestion/jobs/nope/runs", json={"from_date": "2024-01-01"}).status_code == 404
    r = c.post(B, json={"from_date": "2024-04-01", "to_date": "2024-04-30"})
    assert r.status_code == 202, r.text
    assert r.json()["parameters"] == {"from_date": "2024-04-01", "to_date": "2024-04-30"}


def test_reset_runs_the_job_again_from_its_start_date(client):
    c, ws = client
    c.put("/api/ingestion/connections/bankdb", json={"kind": "mysql", "host": "db", "database": "b", "user": "u"})
    assert c.put("/api/ingestion/jobs/ingest_bank", json=JOB).status_code == 201
    r = c.post("/api/ingestion/jobs/ingest_bank/reset")
    assert r.status_code == 202, r.text
    assert r.json()["parameters"] == {"from_date": "2024-06-01", "to_date": None}
    # no start date (and no system start date): from the beginning
    other = [{**t, "target": t["target"] + "_any"} for t in JOB["tables"]]  # two jobs never share a bronze table
    assert c.put("/api/ingestion/jobs/ingest_any", json={**JOB, "start_date": None, "tables": other}).status_code == 201
    assert c.post("/api/ingestion/jobs/ingest_any/reset").json()["parameters"]["from_date"] == "1900-01-01"
    assert c.post("/api/ingestion/jobs/nope/reset").status_code == 404


def test_old_jobs_get_the_date_parameters(client):
    """A job saved before date ranges existed is written again with them when run for dates."""
    c, ws = client
    c.put("/api/ingestion/connections/bankdb", json={"kind": "mysql", "host": "db", "database": "b", "user": "u"})
    (ws / "pipelines" / "old_job.yaml").write_text(
        "name: old_job\ntasks:\n- key: ingest\n  type: python\n  entrypoint: bronze.jdbc_ingest:run\n"
        "  parameters:\n    connection: bankdb\n    start_date: null\n    tables:\n"
        "    - {source: core.t, target: t, columns: [], watermark: ts}\n"
    )
    r = c.post("/api/ingestion/jobs/old_job/runs", json={"to_date": "2024-01-31"})
    assert r.status_code == 202, r.text
    doc = yaml.safe_load((ws / "pipelines" / "old_job.yaml").read_text())
    assert "from_date" in doc["parameters"] and doc["tasks"][0]["parameters"]["tables"][0]["watermark"] == "ts"


# ------------------------------------------------------------ Database CDC and Kafka
from prooflix.connections import kafka_settings  # noqa: E402
from prooflix.tasks import PLATFORM_TASKS  # noqa: E402
from prooflix.tasks.cdc_ingest import (READERS, SNAPSHOT_SUFFIX, _mssql_position, _mysql_position,  # noqa: E402
                                       _pg_position, parse_test_decoding, slot_name)

KAFKA = {"kind": "kafka", "host": "broker", "port": 9092, "options": {"security_protocol": "PLAINTEXT"}}


def test_kafka_connection_needs_no_database_or_user(tmp_path: Path):
    store = ConnectionStore(tmp_path)
    saved = store.save(Connection("events", "kafka", "broker", 9092, "ignored", "", "",
                                  {"security_protocol": "SASL_SSL", "sasl_mechanism": "SCRAM-SHA-512"}))
    assert saved.database == ""
    with pytest.raises(ValueError, match="user"):  # a database still needs its user
        store.save(Connection("db", "mysql", "h", 3306, "bank", ""))
    s = kafka_settings({**saved.for_task(), "user": "app", "password": "pw"})
    assert s["bootstrap_servers"] == "broker:9092" and s["sasl_mechanism"] == "SCRAM-SHA-512"
    assert s["sasl_plain_username"] == "app"
    assert "sasl_mechanism" not in kafka_settings({**KAFKA, "user": "", "password": ""})


def test_cdc_and_kafka_jobs_are_pipelines_of_their_tasks(client):
    c, ws = client
    c.put("/api/ingestion/connections/bankdb", json={"kind": "mysql", "host": "db", "database": "b", "user": "u"})
    c.put("/api/ingestion/connections/events", json=KAFKA)
    cdc = {"method": "cdc", "connection": "bankdb",
           "tables": [{"source": "b.accounts", "target": "accounts", "keys": ["id"], "watermark": "x"}]}
    r = c.put("/api/ingestion/jobs/cdc_bank", json=cdc)
    assert r.status_code == 201, r.text
    assert r.json()["method"] == "cdc" and r.json()["tables"][0]["keys"] == ["id"]
    doc = yaml.safe_load((ws / "pipelines" / "cdc_bank.yaml").read_text())
    task = doc["tasks"][0]
    assert task["entrypoint"] == "prooflix.tasks.cdc_ingest:run" and task["entrypoint"] in PLATFORM_TASKS
    assert doc["parameters"] == {"resnapshot": False, "from_date": None, "to_date": None} and task["parameters"]["resnapshot"] == "${params.resnapshot}"
    assert "watermark" not in task["parameters"]["tables"][0]  # the log has every change: no watermark
    # updates and deletes are applied by key: a table without keys can't be captured
    no_keys = {**cdc, "tables": [{"source": "b.t", "target": "t"}]}
    assert c.put("/api/ingestion/jobs/cdc_x", json=no_keys).status_code == 422

    kafka = {"method": "stream", "connection": "events", "start_date": "2024-06-01",
             "tables": [{"source": "payments", "target": "payments"}]}
    r = c.put("/api/ingestion/jobs/kafka_events", json=kafka)
    assert r.status_code == 201, r.text
    assert r.json()["tables"][0]["format"] == "json"
    task = yaml.safe_load((ws / "pipelines" / "kafka_events.yaml").read_text())["tasks"][0]
    assert task["entrypoint"] == "prooflix.tasks.kafka_ingest:run"
    assert task["parameters"]["topics"] == [{"source": "payments", "target": "payments", "format": "json"}]
    assert task["parameters"]["start_date"] == "2024-06-01"
    methods = {j["id"]: j["method"] for j in c.get("/api/ingestion/jobs").json()["jobs"]}
    assert methods == {"cdc_bank": "cdc", "kafka_events": "stream"}


def test_a_method_reads_its_kind_of_connection(client):
    c, ws = client
    c.put("/api/ingestion/connections/bankdb", json={"kind": "mysql", "host": "db", "database": "b", "user": "u"})
    c.put("/api/ingestion/connections/ora", json={"kind": "oracle", "host": "db", "database": "XE", "user": "u"})
    c.put("/api/ingestion/connections/events", json=KAFKA)
    stream = {"method": "stream", "connection": "bankdb", "tables": [{"source": "t", "target": "t"}]}
    assert c.put("/api/ingestion/jobs/k", json=stream).status_code == 422
    assert c.put("/api/ingestion/jobs/q", json={**JOB, "connection": "events"}).status_code == 422
    cdc = {"method": "cdc", "connection": "ora", "tables": [{"source": "s.t", "target": "t", "keys": ["id"]}]}
    r = c.put("/api/ingestion/jobs/c", json=cdc)
    assert r.status_code == 422 and "Oracle" in r.json()["detail"]
    assert c.get("/api/ingestion/connections/events/tables").status_code == 422
    assert c.get("/api/ingestion/connections/bankdb/topics").status_code == 422
    kinds = {k["kind"]: (k["family"], k["cdc"]) for k in c.get("/api/ingestion/kinds").json()}
    assert kinds["kafka"] == ("stream", False) and kinds["mysql"] == ("database", True)
    assert kinds["oracle"] == ("database", False) and kinds["sqlserver"] == ("database", True)
    # SQL Server's change tables are read like the other logs
    c.put("/api/ingestion/connections/mssql", json={"kind": "sqlserver", "host": "db", "database": "bank", "user": "u"})
    r = c.put("/api/ingestion/jobs/cdc_mssql", json={**cdc, "connection": "mssql",
                                                      "tables": [{"source": "dbo.t", "target": "t", "keys": ["id"]}]})
    assert r.status_code == 201, r.text
    assert set(READERS) == {k for k, (family, can) in kinds.items() if can}


def test_reset_and_runs_of_cdc_and_kafka_jobs(client):
    c, ws = client
    c.put("/api/ingestion/connections/bankdb", json={"kind": "postgresql", "host": "db", "database": "b", "user": "u"})
    c.put("/api/ingestion/connections/events", json=KAFKA)
    c.put("/api/ingestion/jobs/cdc_bank", json={"method": "cdc", "connection": "bankdb",
                                                 "tables": [{"source": "public.t", "target": "t", "keys": ["id"]}]})
    c.put("/api/ingestion/jobs/kafka_events", json={"method": "stream", "connection": "events",
                                                     "tables": [{"source": "p", "target": "p"}]})
    started = [c.post("/api/ingestion/jobs/cdc_bank/reset").json(), c.post("/api/ingestion/jobs/kafka_events/reset").json()]
    assert started[0]["parameters"] == {"resnapshot": True, "from_date": None, "to_date": None} and started[1]["parameters"] == {"replay": True}
    r = c.post("/api/ingestion/jobs/kafka_events/runs", json={})
    assert r.status_code == 202
    started.append(r.json())
    assert c.post("/api/ingestion/jobs/cdc_bank/runs", json={"from_date": "2024-01-01"}).status_code == 422
    # a saved id of another method isn't replaced by a job of this one
    assert c.put("/api/ingestion/jobs/cdc_bank", json={"method": "stream", "connection": "events",
                                                        "tables": [{"source": "p", "target": "q"}]}).status_code == 409
    _wait(c, started)  # (they fail here: no database) finished before the next test imports a workspace runtime


def _wait(c, runs):
    import time

    for run in runs:
        for _ in range(500):
            if c.get(f"/api/runs/{run['id']}").json()["status"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
                break
            time.sleep(0.02)


def test_postgresql_change_lines():
    assert parse_test_decoding(
        "table public.accounts: INSERT: id[integer]:1 name[character varying]:'O''Neil' n[numeric]:null"
    ) == ("public", "accounts", "insert", {"id": "1", "name": "O'Neil", "n": None})
    assert parse_test_decoding("table public.t: UPDATE: old-key: id[integer]:1 new-tuple: id[integer]:2 "
                               "big[text]:unchanged-toast-datum") == ("public", "t", "update", {"id": "2"})
    assert parse_test_decoding('table "My S"."T": DELETE: "Id x"[integer]:3') == ("My S", "T", "delete", {"Id x": "3"})
    assert parse_test_decoding("table public.t: DELETE: (no-tuple-data)") == ("public", "t", "delete", {})
    assert parse_test_decoding("BEGIN 742") is None
    assert slot_name("Ingest-Bank") == "prooflix_ingest_bank"


def test_change_positions_sort_in_log_order():
    """Positions are compared as text: a snapshot sorts after every change it already contains."""
    snapshot = _mysql_position("binlog.000002", 1037)
    assert snapshot.endswith(SNAPSHOT_SUFFIX)
    assert _mysql_position("binlog.000002", 1037, 5) < snapshot < _mysql_position("binlog.000002", 1200, 0)
    assert _mysql_position("binlog.000002", 99999, 0) < _mysql_position("binlog.000010", 4, 0)
    assert _pg_position(26742640, 3) < _pg_position(26742640) < _pg_position(26742641, 0)
    lsn, next_lsn = bytes.fromhex("0000002a000004b80003"), bytes.fromhex("0000002a000004c00001")
    seq = bytes.fromhex("0000002a000004b80002")
    assert _mssql_position(lsn, seq, 1) < _mssql_position(lsn) < _mssql_position(next_lsn, seq, 0)
    assert _mssql_position(lsn, seq, 0) < _mssql_position(lsn, seq, 1)
    assert _mssql_position(None) == "0" * 20 + ":" + SNAPSHOT_SUFFIX  # no change captured yet


def test_a_continuous_job_is_a_continuous_pipeline(client):
    c, ws = client
    c.put("/api/ingestion/connections/events", json=KAFKA)
    body = {"method": "stream", "continuous": True, "connection": "events",
            "schedule": {"cron": "* * * * *", "timezone": "UTC", "enabled": True},
            "tables": [{"source": "p", "target": "p"}]}
    r = c.put("/api/ingestion/jobs/live", json=body)
    assert r.status_code == 201, r.text
    assert r.json()["continuous"] is True and r.json()["schedule"] is None  # it runs all the time instead
    doc = yaml.safe_load((ws / "pipelines" / "live.yaml").read_text())
    assert doc["continuous"] is True and "schedule" not in doc
    assert doc["tasks"][0]["parameters"]["continuous"] is True
    query = {**JOB, "continuous": True}
    c.put("/api/ingestion/connections/bankdb", json={"kind": "mysql", "host": "db", "database": "b", "user": "u"})
    assert c.put("/api/ingestion/jobs/q", json=query).status_code == 422  # a watermark copy runs in batches


def test_two_jobs_cant_write_one_bronze_table(client):
    c, ws = client
    c.put("/api/ingestion/connections/bankdb", json={"kind": "mysql", "host": "db", "database": "b", "user": "u"})
    assert c.put("/api/ingestion/jobs/first", json=JOB).status_code == 201
    target = JOB["tables"][0]["target"]
    cdc = {"method": "cdc", "connection": "bankdb", "tables": [{"source": "b.x", "target": target, "keys": ["id"]}]}
    r = c.put("/api/ingestion/jobs/second", json=cdc)
    assert r.status_code == 409 and "first" in r.json()["detail"]
    assert c.put("/api/ingestion/jobs/first", json=JOB).status_code == 200  # a job may rewrite its own tables


def test_cloud_storage_jobs_read_folders_of_a_bucket(client):
    c, ws = client
    r = c.put("/api/ingestion/connections/lake", json={"kind": "s3", "host": "minio.local", "port": 9000,
                                                        "database": "landing", "user": "key", "password": "secret",
                                                        "options": {"use_tls": False, "region": "eu-west-1"}})
    assert r.status_code == 200, r.text
    assert r.json()["jdbc_url"] == "s3://landing" and r.json()["options"] == {"use_tls": False, "region": "eu-west-1"}
    assert r.json()["password"] == MASK
    c.put("/api/ingestion/connections/bankdb", json={"kind": "mysql", "host": "db", "database": "b", "user": "u"})
    job = {"method": "files", "connection": "lake", "start_date": "2024-06-01",
           "tables": [{"source": "sales/2024", "target": "sales", "format": "csv"},
                      {"source": "", "target": "top", "format": "parquet"}]}
    r = c.put("/api/ingestion/jobs/files_lake", json=job)
    assert r.status_code == 201, r.text
    doc = yaml.safe_load((ws / "pipelines" / "files_lake.yaml").read_text())
    task = doc["tasks"][0]
    assert task["entrypoint"] == "prooflix.tasks.object_ingest:run" and task["entrypoint"] in PLATFORM_TASKS
    assert task["parameters"]["folders"][0] == {"source": "sales/2024", "target": "sales", "format": "csv"}
    assert task["parameters"]["start_date"] == "2024-06-01" and doc["parameters"] == {"reload": False}
    assert c.get("/api/ingestion/jobs").json()["jobs"][0]["tables"][1]["source"] == ""
    assert c.post("/api/ingestion/jobs/files_lake/reset").json()["parameters"] == {"reload": True}
    # a folder needs a format a file reader knows; a storage job reads a storage connection, and only it does
    bad = {**job, "tables": [{"source": "x", "target": "x", "format": "text"}]}
    assert c.put("/api/ingestion/jobs/files_x", json=bad).status_code == 422
    assert c.put("/api/ingestion/jobs/files_y", json={**job, "connection": "bankdb"}).status_code == 422
    assert c.put("/api/ingestion/jobs/q", json={**JOB, "connection": "lake"}).status_code == 422
    assert c.get("/api/ingestion/connections/bankdb/folders").status_code == 422
    r = c.put("/api/ingestion/jobs/files_live", json={**job, "continuous": True,
                                                      "tables": [{"source": "a", "target": "a", "format": "json"}]})
    assert r.status_code == 201 and r.json()["continuous"] is True


def test_storage_helpers():
    from prooflix.storage import format_of
    from prooflix.tasks.object_ingest import _in_folder

    assert format_of("a/b/part-0001.snappy.parquet") == "parquet" and format_of("x.csv.gz") == "csv"
    assert format_of("events.jsonl") == "json" and format_of("_SUCCESS") is None
    assert _in_folder("sales/2024/a.csv", "sales/2024") and not _in_folder("sales/2024/q1/a.csv", "sales/2024")
    assert _in_folder("a.csv", "") and not _in_folder("x/a.csv", "")


def test_file_upload_api(client, monkeypatch):
    from prooflix.tasks import PLATFORM_TASKS

    c, ws = client
    seen = {}

    def run_uploads(folders, reload=False, ctx=None):  # the real task needs Spark
        seen.update(folders=folders, reload=reload, root=ctx.workspace_root)
        return {"rows": 0}

    monkeypatch.setattr("prooflix.tasks.object_ingest.run_uploads", run_uploads)
    assert c.get("/api/ingestion/uploads").json() == []
    r = c.put("/api/ingestion/uploads/sales/files/jan.csv", content=b"id,amount\n1,10\n")
    assert r.status_code == 201 and r.json() == {"name": "jan.csv", "bytes": 15, "replaced": False}
    assert (ws / "data" / "_uploads" / "sales" / "jan.csv").read_bytes() == b"id,amount\n1,10\n"
    # the same name again replaces it only when asked; one format per table; plain names and known formats only
    assert c.put("/api/ingestion/uploads/sales/files/jan.csv", content=b"id\n2\n").status_code == 409
    r = c.put("/api/ingestion/uploads/sales/files/jan.csv?overwrite=true", content=b"id,amount\n2,20\n")
    assert r.status_code == 201 and r.json()["replaced"] is True
    assert c.put("/api/ingestion/uploads/sales/files/feb.json", content=b"{}").status_code == 422
    assert c.put("/api/ingestion/uploads/sales/files/notes.txt", content=b"x").status_code == 422
    assert c.put("/api/ingestion/uploads/sales/files/.hidden.csv", content=b"x").status_code == 422
    assert c.put("/api/ingestion/uploads/sales/files/empty.csv", content=b"").status_code == 422
    assert c.put("/api/ingestion/uploads/Bad-Table/files/a.csv", content=b"a\n1\n").status_code == 422
    assert c.put("/api/ingestion/uploads/sales/files/..%2Fx.csv", content=b"a\n").status_code in (404, 405, 422)
    assert not list((ws / "data" / "_uploads" / "sales").glob(".*"))  # no partial files left behind

    listed = c.get("/api/ingestion/uploads").json()
    assert listed[0]["table"] == "sales" and listed[0]["format"] == "csv" and listed[0]["job"] is None
    assert [f["name"] for f in listed[0]["files"]] == ["jan.csv"]

    assert c.post("/api/ingestion/uploads/empty/load", json={}).status_code == 422
    r = c.post("/api/ingestion/uploads/sales/load", json={"replace": True})
    assert r.status_code == 202, r.text
    assert r.json()["pipeline"] == "upload_sales" and r.json()["parameters"] == {"reload": True}
    doc = yaml.safe_load((ws / "pipelines" / "upload_sales.yaml").read_text())
    task = doc["tasks"][0]
    assert task["entrypoint"] == "prooflix.tasks.object_ingest:run_uploads" and task["entrypoint"] in PLATFORM_TASKS
    assert task["parameters"]["folders"] == [{"source": "sales", "target": "sales", "format": "csv"}]
    assert "connection" not in task["parameters"]
    job = next(j for j in c.get("/api/ingestion/jobs").json()["jobs"] if j["id"] == "upload_sales")
    assert job["method"] == "upload" and job["connection"] is None
    assert c.get("/api/ingestion/uploads").json()[0]["job"] == "upload_sales"
    for _ in range(50):
        if c.get(f"/api/runs/{r.json()['id']}").json()["status"] == "SUCCEEDED":
            break
        import time
        time.sleep(0.1)
    assert seen["reload"] is True and seen["root"] == ws.resolve()
    assert seen["folders"] == [{"source": "sales", "target": "sales", "format": "csv"}]
    assert c.post("/api/ingestion/jobs/upload_sales/reset").json()["parameters"] == {"reload": True}

    # the job form doesn't make upload jobs; another job can't write the uploaded table, nor uploads another's
    upload_job = {"method": "upload", "tables": [{"source": "x", "target": "x", "format": "csv"}]}
    assert c.put("/api/ingestion/jobs/upload_x", json=upload_job).status_code == 422
    c.put("/api/ingestion/connections/bankdb", json={"kind": "mysql", "host": "db", "database": "b", "user": "u"})
    other = {**JOB, "tables": [{"source": "core.sales", "target": "sales"}]}
    assert c.put("/api/ingestion/jobs/bank_sales", json=other).status_code == 409
    c.put("/api/ingestion/jobs/ingest_bank", json=JOB)
    assert c.put("/api/ingestion/uploads/bankdb_accounts/files/a.csv", content=b"a\n1\n").status_code == 409

    assert c.delete("/api/ingestion/uploads/sales/files/nope.csv").status_code == 404
    assert c.delete("/api/ingestion/uploads/sales/files/jan.csv").status_code == 204
    assert c.delete("/api/ingestion/uploads/sales").status_code == 204
    assert not (ws / "pipelines" / "upload_sales.yaml").exists() and not (ws / "data" / "_uploads" / "sales").exists()
    assert c.delete("/api/ingestion/uploads/sales").status_code == 404


def test_local_store_skips_partial_files(tmp_path: Path):
    from prooflix.storage import LocalStore

    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "a.csv").write_text("a\n1\n")
    (tmp_path / "t" / ".b.csv.part").write_text("a\n")
    store = LocalStore(tmp_path)
    assert [f.key for f in store.files("t/")] == ["t/a.csv"]
    store.download("t/a.csv", str(tmp_path / "copy.csv"))
    assert (tmp_path / "copy.csv").read_text() == "a\n1\n"
    assert list(LocalStore(tmp_path / "none").files()) == []


def test_method_stats_count_jobs_connections_and_runs(client, monkeypatch):
    c, ws = client
    monkeypatch.setattr("prooflix.tasks.jdbc_ingest.run",
                        lambda connection, tables, start_date=None, from_date=None, to_date=None, ctx=None:
                        {"tables": {"t": 7}, "rows": 7})
    c.put("/api/ingestion/connections/bankdb", json={"kind": "postgresql", "host": "db", "database": "b", "user": "u"})
    c.put("/api/ingestion/connections/events", json=KAFKA)
    c.put("/api/ingestion/jobs/ingest_bank", json=JOB)  # scheduled
    c.put("/api/ingestion/jobs/ingest_paused", json={**JOB, "tables": [{**JOB["tables"][0], "target": "paused_t"}],
                                                      "schedule": {**JOB["schedule"], "enabled": False}})
    (ws / "pipelines" / "bronze.yaml").write_text(
        "name: Bronze\nparameters:\n  source_dir: source\ntasks:\n  - key: a\n    type: python\n"
        "    entrypoint: m:f\n")
    run = c.post("/api/pipelines/ingest_bank/runs", json={}).json()
    _wait(c, [run])

    stats = {s["method"]: s for s in c.get("/api/ingestion/methods").json()}
    assert list(stats) == ["database", "folder", "cloud", "cdc", "kafka", "upload"]
    db = stats["database"]
    assert (db["pipelines"], db["scheduled"], db["paused"], db["connections"]) == (2, 1, 1, 1)
    assert (db["runs_24h"], db["failed_24h"], db["rows_24h"], db["running"]) == (1, 0, 7, 0)
    assert db["last_run"]["id"] == run["id"] and db["last_run"]["status"] == "SUCCEEDED"
    assert len(db["hours"]) == 24 and db["hours"][-1] == {"runs": 1, "failed": 0, "rows": 7}
    assert stats["cdc"]["connections"] == 1 and stats["kafka"]["connections"] == 1
    assert stats["folder"]["pipelines"] == 1 and stats["folder"]["last_run"] is None
    assert stats["cloud"] == {**stats["cloud"], "pipelines": 0, "connections": 0, "runs_24h": 0}


def test_cdc_jobs_replay_their_log_between_two_dates(client):
    c, ws = client
    c.put("/api/ingestion/connections/shop", json={"kind": "mysql", "host": "db", "database": "s", "user": "u"})
    c.put("/api/ingestion/connections/bankdb", json={"kind": "postgresql", "host": "db", "database": "b", "user": "u"})
    c.put("/api/ingestion/jobs/cdc_shop", json={"method": "cdc", "connection": "shop",
                                                 "tables": [{"source": "s.t", "target": "t", "keys": ["id"]}]})
    c.put("/api/ingestion/jobs/cdc_bank", json={"method": "cdc", "connection": "bankdb",
                                                 "tables": [{"source": "b.t", "target": "b", "keys": ["id"]}]})
    doc = yaml.safe_load((ws / "pipelines" / "cdc_shop.yaml").read_text())
    assert doc["parameters"] == {"resnapshot": False, "from_date": None, "to_date": None}
    assert doc["tasks"][0]["parameters"]["from_date"] == "${params.from_date}"
    r = c.post("/api/ingestion/jobs/cdc_shop/runs", json={"from_date": "2024-01-01", "to_date": "2024-01-31"})
    assert r.status_code == 202 and r.json()["parameters"]["from_date"] == "2024-01-01"
    r = c.post("/api/ingestion/jobs/cdc_bank/runs", json={"from_date": "2024-01-01"})
    assert r.status_code == 422 and "PostgreSQL" in r.json()["detail"]
    _wait(c, [c.get("/api/runs?limit=5").json()[0]])


def test_a_replay_fills_in_only_older_changes_in_the_range(monkeypatch):
    from datetime import date, datetime, timezone

    from prooflix.tasks import cdc_ingest as m

    applied = []
    monkeypatch.setattr(m, "_check_ours", lambda *a: None)
    monkeypatch.setattr(m, "_position", lambda rt, spark, ref: {"t": "f:500:0", "u": None}[ref.table])
    monkeypatch.setattr(m, "_apply", lambda spark, ref, keys, changes, tag, only_newer=False:
                        applied.append((ref.table, [c[1] for c in changes], only_newer)) or
                        {"inserted": len(changes), "updated": 0})

    class Ref:
        def __init__(self, table):
            self.table = table

    class Cat:
        def table(self, schema, name):
            return Ref(name)

    at = lambda d: datetime(2024, 1, d, 12, tzinfo=timezone.utc)  # noqa: E731

    class Reader:
        def earliest(self, since):
            self.asked = since
            return "f:4:0"

        def changes(self, start, tables):
            yield [("s", "t", "insert", "f:100:0", at(1), {}),   # before the range
                   ("s", "t", "update", "f:200:0", at(5), {}),   # in it
                   ("s", "t", "delete", "f:600:0", at(6), {}),   # past the table's position: the next run's
                   ("s", "t", "update", "f:300:0", at(20), {})], None  # after the range

    reader, logs = Reader(), []
    tables = [{"source": "s.t", "target": "t", "keys": ["id"]}, {"source": "s.u", "target": "u", "keys": ["id"]}]
    out = m._replay(reader, None, None, Cat(), "shop", tables, date(2024, 1, 2), date(2024, 1, 10), logs.append)
    assert reader.asked == datetime(2024, 1, 2, tzinfo=timezone.utc)
    assert applied == [("t", ["f:200:0"], True)]
    assert out["tables"] == {"t": {"inserted": 1, "updated": 0, "deleted": 0, "read": 1}}
    assert any("s.u: skipped" in line for line in logs)


@pytest.mark.parametrize("flags, mode", [(0xFFFF, "trust"), (0xF7FF, "disable")])
def test_mysql_is_encrypted_when_the_server_can(flags, mode):
    import socket
    import threading

    from prooflix.tasks.jdbc import driver_options

    server = socket.create_server(("127.0.0.1", 0))

    def greet():
        body = b"\x0a8.4.0\0" + b"\x01\0\0\0" + b"saltsalt" + b"\0" + flags.to_bytes(2, "little") + b"\xff" * 20
        with server.accept()[0] as s:
            s.sendall(len(body).to_bytes(3, "little") + b"\0" + body)

    threading.Thread(target=greet, daemon=True).start()
    conn = {"kind": "mysql", "host": "127.0.0.1", "port": server.getsockname()[1]}
    assert driver_options(conn) == {"allowLocalInfile": "false", "sslMode": mode}
    server.close()
    assert driver_options({"kind": "postgresql"}) == {}
