"""Ingestion flows (flows.py, api/flows.py): steps that ingest tables, run workspace code or run a pipeline."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from prooflix.config import Settings
from prooflix.flows import workspace_functions
from prooflix.main import create_app

GOOD = "Secret123"

ENRICH = '''
"""Bank enrichment."""
from datetime import date
from typing import Optional


def accounts(run_date: date, min_balance: int = 1000, flag_closed: bool = False, tags: list[str] | None = None,
             note: Optional[str] = None, limit=10 * 2, ctx=None) -> dict:
    """Flag accounts above a balance for the run date.

    More detail that the catalog leaves out.
    """
    if ctx is not None:
        ctx.log(f"enriching {run_date}")
    return {"rows": min_balance // 10, "run_date": str(run_date)}


async def count(table: str, *, where: "str" = "") -> dict:
    return {"rows": 3}


def _private():
    pass


class Helper:
    def method(self):
        pass
'''


def _workspace(root: Path) -> Path:
    ws = root / "ws"
    (ws / "pipelines").mkdir(parents=True)
    (ws / "src" / "runtime").mkdir(parents=True)
    (ws / "src" / "runtime" / "spark_session.py").write_text("def get_spark(ctx=None):\n    return None\n")
    (ws / "src" / "bank").mkdir()
    (ws / "src" / "bank" / "__init__.py").write_text("")
    (ws / "src" / "bank" / "enrich.py").write_text(ENRICH)
    (ws / "src" / "broken.py").write_text("def oops(:\n")
    (ws / "pipelines" / "silver_accounts.yaml").write_text(
        "name: Silver accounts\nparameters:\n  run_date: {type: date, required: true}\n  rows: {type: integer}\n"
        "tasks:\n  - key: build\n    type: shell\n    command: echo built\n"
        "outputs:\n  tables: 2\n")
    return ws


@pytest.fixture
def client(tmp_path: Path, monkeypatch):
    ws = _workspace(tmp_path)
    monkeypatch.setattr("prooflix.tasks.jdbc_ingest.run",
                        lambda connection, tables, start_date=None, from_date=None, to_date=None, ctx=None:
                        {"rows": 52310, "tables": {t["target"]: 1 for t in tables}})
    settings = Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "catalog")
    with TestClient(create_app(settings)) as c:
        c.put("/api/ingestion/connections/bankdb",
              json={"kind": "postgresql", "host": "db", "database": "bank", "user": "u", "password": "pw"})
        yield c, ws


INGEST = {"kind": "ingest", "key": "ingest_core", "connection": "bankdb", "start_date": "2024-01-01",
          "tables": [{"source": "core.accounts", "target": "accounts", "watermark": "updated_at",
                      "columns": ["id", "updated_at"], "keys": ["id"]}]}
CODE = {"kind": "code", "key": "enrich", "entrypoint": "bank.enrich:accounts",
        "arguments": {"run_date": "${params.run_date}", "min_balance": 2000}, "retries": 2, "timeout_seconds": 600}
PIPE = {"kind": "pipeline", "key": "build_silver", "pipeline": "silver_accounts",
        "parameters": {"run_date": "${params.run_date}", "rows": "${tasks.enrich.output.rows}"}}
FLOW = {"name": "Daily bank flow", "parameters": {"run_date": {"type": "date", "default": "2026-12-09"}},
        "schedule": {"cron": "0 2 * * *", "timezone": "UTC", "enabled": True}, "steps": [INGEST, CODE, PIPE]}


def _wait(c, run_id):
    for _ in range(300):
        run = c.get(f"/api/runs/{run_id}").json()
        if run["status"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
            return run
        time.sleep(0.02)
    raise AssertionError("the run didn't finish")


def test_catalog_reads_functions_without_importing_them(tmp_path: Path):
    ws = _workspace(tmp_path)
    (ws / "src" / "bank" / "boom.py").write_text("raise SystemExit('imported!')\ndef never(x: int): pass\n")
    functions, problems = workspace_functions(ws)
    by = {f["entrypoint"]: f for f in functions}
    assert "bank.boom:never" in by  # read, not run
    assert "bank.enrich:_private" not in by and not any("Helper" in e or "method" in e for e in by)
    accounts = by["bank.enrich:accounts"]
    assert accounts["description"] == "Flag accounts above a balance for the run date."
    assert accounts["takes_ctx"] is True and accounts["file"] == "src/bank/enrich.py"
    args = {a["name"]: a for a in accounts["arguments"]}
    assert "ctx" not in args
    assert (args["run_date"]["type"], args["run_date"]["required"]) == ("date", True)
    assert (args["min_balance"]["type"], args["min_balance"]["default"]) == ("integer", 1000)
    assert args["flag_closed"]["type"] == "boolean" and args["tags"]["type"] == "list"
    assert args["note"]["type"] == "string"
    assert args["limit"]["type"] == "any" and args["limit"]["default_text"] == "10 * 2"
    count = {a["name"]: a for a in by["bank.enrich:count"]["arguments"]}
    assert count["where"]["type"] == "string" and count["where"]["default"] == ""
    assert by["runtime.spark_session:get_spark"]["arguments"] == []
    assert problems and "src/broken.py line 1" in problems[0]


def test_step_catalog_route(client):
    c, ws = client
    cat = c.get("/api/ingestion/step-catalog").json()
    assert cat["project"] == "" and cat["ingest_ready"] is True
    assert "bank.enrich:accounts" in {f["entrypoint"] for f in cat["functions"]}
    silver = next(p for p in cat["pipelines"] if p["id"] == "silver_accounts")
    assert silver["parameters"]["run_date"] == {"type": "date", "required": True}
    assert silver["is_flow"] is False


def test_save_read_run_and_delete_a_flow(client):
    c, ws = client
    r = c.put("/api/ingestion/flows/daily_bank?create_only=true", json=FLOW)
    assert r.status_code == 201, r.text
    flow = r.json()
    assert flow["schedule"]["cron"] == "0 2 * * *" and flow["schedule"]["next_run"] and flow["errors"] == []

    text = (ws / "pipelines" / "daily_bank.yaml").read_text()
    assert text.startswith("# Managed by the Ingestion tab: a flow of steps") and "pw" not in text
    doc = yaml.safe_load(text)
    tasks = {t["key"]: t for t in doc["tasks"]}
    assert tasks["ingest_core"]["entrypoint"] == "prooflix.tasks.jdbc_ingest:run" and "depends_on" not in tasks["ingest_core"]
    assert tasks["enrich"] == {"key": "enrich", "type": "python", "entrypoint": "bank.enrich:accounts",
                               "parameters": CODE["arguments"], "depends_on": ["ingest_core"], "retries": 2,
                               "timeout_seconds": 600}
    assert tasks["build_silver"]["type"] == "pipeline" and tasks["build_silver"]["depends_on"] == ["enrich"]

    # read back as it was saved
    got = c.get("/api/ingestion/flows/daily_bank").json()
    assert [s["kind"] for s in got["steps"]] == ["ingest", "code", "pipeline"]
    assert all(s["after"] is None for s in got["steps"])
    assert got["steps"][0]["tables"][0]["keys"] == ["id"] and got["steps"][1]["arguments"] == CODE["arguments"]
    assert got["parameters"] == FLOW["parameters"]
    assert [f["id"] for f in c.get("/api/ingestion/flows").json()] == ["daily_bank"]

    # a flow is not a job, and has its own method card
    assert c.get("/api/ingestion/jobs").json()["jobs"] == []
    stats = {s["method"]: s for s in c.get("/api/ingestion/methods").json()}
    assert "flow" not in stats and stats["database"]["pipelines"] == 0  # a flow isn't a source card

    # a run: the step's output reaches the pipeline step
    r = c.post("/api/ingestion/flows/daily_bank/runs", json={"parameters": {"run_date": "2026-12-10"}})
    assert r.status_code == 202, r.text
    run = _wait(c, r.json()["id"])
    assert run["status"] == "SUCCEEDED", run
    assert run["tasks"]["enrich"]["output"] == {"rows": 200, "run_date": "2026-12-10"}
    assert run["tasks"]["build_silver"]["status"] == "SUCCEEDED" and run["outputs"] == {}
    assert c.post("/api/ingestion/flows/daily_bank/runs", json={"parameters": {"run_date": "nope"}}).status_code == 422

    # outputs are suggested from the newest successful run
    cat = c.get("/api/ingestion/step-catalog?flow=daily_bank").json()
    accounts = next(f for f in cat["functions"] if f["entrypoint"] == "bank.enrich:accounts")
    assert accounts["outputs"] == ["rows", "run_date"]
    assert "daily_bank" not in {p["id"] for p in cat["pipelines"]}  # a flow doesn't call itself

    assert c.delete("/api/ingestion/flows/daily_bank").status_code == 204
    assert c.get("/api/ingestion/flows/daily_bank").status_code == 404


def test_after_runs_steps_side_by_side(client):
    c, ws = client
    second = {**CODE, "key": "count", "entrypoint": "bank.enrich:count", "arguments": {"table": "accounts"},
              "after": ["ingest_core"]}
    parallel = {**CODE, "key": "first", "after": []}
    r = c.put("/api/ingestion/flows/fan", json={"parameters": FLOW["parameters"],
                                                "steps": [INGEST, {**CODE}, second, parallel]})
    assert r.status_code == 201, r.text
    tasks = {t["key"]: t for t in yaml.safe_load((ws / "pipelines" / "fan.yaml").read_text())["tasks"]}
    assert tasks["count"]["depends_on"] == ["ingest_core"] and "depends_on" not in tasks["first"]
    steps = {s["key"]: s for s in c.get("/api/ingestion/flows/fan").json()["steps"]}
    assert steps["count"]["after"] == ["ingest_core"] and steps["first"]["after"] == [] and steps["enrich"]["after"] is None


@pytest.mark.parametrize("change, status, message", [
    ({"steps": [CODE, {**CODE}]}, 422, "Two steps are called enrich"),
    ({"steps": [{**CODE, "after": ["later"]}, {**PIPE, "key": "later"}]}, 422, "isn't a step before it"),
    ({"steps": [{**CODE, "entrypoint": "bank.enrich:missing"}]}, 422, "no function bank.enrich:missing in src/"),
    ({"steps": [{**CODE, "entrypoint": "prooflix.tasks.jdbc_ingest:run"}]}, 422, "runs workspace code"),
    ({"steps": [{**CODE, "entrypoint": "os:system"}]}, 422, "no function os:system"),
    ({"steps": [{**CODE, "arguments": {"ctx": 1}}]}, 422, "ctx is given by Prooflix"),
    ({"steps": [{**INGEST, "connection": "nope"}]}, 422, "No connection named 'nope'"),
    ({"steps": [{**INGEST, "method": "stream"}]}, 422, "A Kafka step reads a Kafka connection"),
    ({"steps": [INGEST, {**INGEST, "key": "again"}]}, 422, "Two steps write bronze.accounts"),
    ({"steps": [INGEST, {**INGEST, "key": "again", "tables": [{**INGEST["tables"][0], "target": "accounts_2"}]}]},
     422, "is ingested twice (ingest_core and again)"),
    ({"steps": [{**INGEST, "tables": [INGEST["tables"][0], {**INGEST["tables"][0], "target": "accounts_2"}]}]},
     422, "is ingested twice"),
    ({"steps": [{**PIPE, "pipeline": "nowhere"}]}, 422, "unknown pipeline 'nowhere'"),
    ({"steps": [{**PIPE, "parameters": {"rows": 1}}]}, 422, "run_date"),
    ({"steps": [{**PIPE, "pipeline": "bad"}]}, 422, "itself"),
    ({"steps": []}, 422, ""),
])
def test_bad_flows_are_refused(client, change, status, message):
    c, ws = client
    r = c.put("/api/ingestion/flows/bad", json={**FLOW, **change})
    assert r.status_code == status, r.text
    assert message in r.text
    assert not (ws / "pipelines" / "bad.yaml").exists()


def test_flows_and_jobs_dont_share_ids_or_bronze_tables(client):
    c, ws = client
    job = {"connection": "bankdb", "tables": [{"source": "core.accounts", "target": "accounts"}]}
    assert c.put("/api/ingestion/jobs/ingest_bank", json=job).status_code == 201
    r = c.put("/api/ingestion/flows/daily_bank", json={"steps": [INGEST]})
    assert r.status_code == 409 and "The job ingest_bank already writes bronze.accounts" in r.text
    assert c.put("/api/ingestion/flows/ingest_bank", json={"steps": [CODE]}).status_code == 409  # a job's id
    assert c.put("/api/ingestion/flows/silver_accounts", json={"steps": [CODE]}).status_code == 409  # a pipeline's

    one = {"steps": [{**INGEST, "tables": [{**INGEST["tables"][0], "target": "customers"}]}]}
    assert c.put("/api/ingestion/flows/one_step", json=one).status_code == 201
    # a one-step flow is still a flow, not a job
    assert [j["id"] for j in c.get("/api/ingestion/jobs").json()["jobs"]] == ["ingest_bank"]
    r = c.put("/api/ingestion/jobs/ingest_customers", json={**job, "tables": [{"source": "c", "target": "customers"}]})
    assert r.status_code == 409 and "The flow one_step already writes bronze.customers" in r.text
    assert c.put("/api/ingestion/jobs/one_step", json={**job, "tables": [{"source": "c", "target": "x"}]}).status_code == 409
    assert c.post("/api/ingestion/jobs/one_step/runs", json={}).status_code == 404  # not run as a job


def test_a_called_flow_cant_be_deleted(client):
    c, ws = client
    assert c.put("/api/ingestion/flows/inner", json={"steps": [{**CODE, "arguments": {"run_date": "2026-01-01"}}]}).status_code == 201
    assert c.put("/api/ingestion/flows/outer", json={"steps": [{**PIPE, "pipeline": "inner", "parameters": {}}]}).status_code == 201
    assert c.delete("/api/ingestion/flows/inner").status_code == 409
    assert next(p for p in c.get("/api/ingestion/step-catalog").json()["pipelines"] if p["id"] == "inner")["is_flow"]


def test_flows_belong_to_the_ingestion_tab(tmp_path: Path):
    ws = _workspace(tmp_path)
    settings = Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "catalog", auth=True)
    with TestClient(create_app(settings)) as c:
        assert c.get("/api/ingestion/flows").status_code == 401
        c.post("/api/auth/setup", json={"username": "boss", "password": GOOD})
        c.post("/api/users", json={"username": "dev", "password": GOOD, "tabs": ["ingestion", "pipelines"]})
        c.post("/api/users", json={"username": "ing", "password": GOOD, "tabs": ["ingestion"]})
        c.post("/api/users", json={"username": "cat", "password": GOOD, "tabs": ["catalog"]})
        c.post("/api/auth/logout")

        # Ingestion and Pipelines: code and pipeline steps
        c.post("/api/auth/login", json={"username": "dev", "password": GOOD})
        assert c.get("/api/ingestion/step-catalog").json()["can_code"] is True
        r = c.put("/api/ingestion/flows/mine", json={"steps": [{**CODE, "arguments": {"run_date": "2026-01-01"}}]})
        assert r.status_code == 201, r.text
        assert c.post("/api/ingestion/flows/mine/runs", json={}).status_code == 202
        c.post("/api/auth/logout")

        # Ingestion only: ingest steps; a flow that runs code can be seen, not saved, changed, run or deleted
        c.post("/api/auth/login", json={"username": "ing", "password": GOOD})
        catalog = c.get("/api/ingestion/step-catalog").json()
        assert catalog["can_code"] is False and catalog["functions"] == [] and catalog["pipelines"] == []
        assert c.get("/api/ingestion/flows").status_code == 200
        refused = "need the Pipelines tab"
        r = c.put("/api/ingestion/flows/other", json={"steps": [CODE]})
        assert r.status_code == 403 and refused in r.text
        assert refused in c.post("/api/ingestion/flows/other/preview", json={"steps": [CODE]}).json()["errors"][0]
        assert c.put("/api/ingestion/flows/mine", json={"steps": [INGEST]}).status_code == 403
        assert c.post("/api/ingestion/flows/mine/runs", json={}).status_code == 403
        assert c.delete("/api/ingestion/flows/mine").status_code == 403
        assert (ws / "pipelines" / "mine.yaml").exists()
        c.post("/api/auth/logout")

        c.post("/api/auth/login", json={"username": "cat", "password": GOOD})
        assert c.get("/api/ingestion/flows").status_code == 403
        assert c.get("/api/ingestion/step-catalog").status_code == 403
        assert c.put("/api/ingestion/flows/theirs", json={"steps": [CODE]}).status_code == 403
        assert c.post("/api/ingestion/flows/mine/runs", json={}).status_code == 403


def test_preview_validates_without_saving(client):
    c, ws = client
    r = c.post("/api/ingestion/flows/draft/preview", json=FLOW)
    assert r.status_code == 200 and r.json()["errors"] == []
    assert r.json()["yaml"].startswith("# Managed by the Ingestion tab: a flow of steps") and "bank.enrich:accounts" in r.json()["yaml"]
    assert not (ws / "pipelines" / "draft.yaml").exists()
    bad = {**FLOW, "steps": [{**CODE, "entrypoint": "bank.enrich:missing"}, {**PIPE, "pipeline": "nowhere"}]}
    errors = c.post("/api/ingestion/flows/draft/preview", json=bad).json()["errors"]
    assert any("no function bank.enrich:missing" in e for e in errors) and any("unknown pipeline 'nowhere'" in e for e in errors)
    assert "isn't a flow" in c.post("/api/ingestion/flows/silver_accounts/preview", json=FLOW).json()["errors"][0]


def test_rebuild_fast_search_steps(tmp_path: Path):
    ws = _workspace(tmp_path)
    settings = Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "catalog", auth=True)
    step = {"kind": "search", "key": "rebuild_search"}
    with TestClient(create_app(settings)) as c:
        c.post("/api/auth/setup", json={"username": "boss", "password": GOOD})
        c.post("/api/users", json={"username": "modeler", "password": GOOD, "tabs": ["ingestion", "ontology"]})
        c.post("/api/users", json={"username": "ing", "password": GOOD, "tabs": ["ingestion"]})
        c.post("/api/auth/logout")

        c.post("/api/auth/login", json={"username": "modeler", "password": GOOD})
        assert c.get("/api/ingestion/step-catalog").json()["can_search"] is True
        twice = c.put("/api/ingestion/flows/idx", json={"steps": [{**step, "types": ["Account", "Account"]}]})
        assert twice.status_code == 422 and "listed twice" in twice.text
        r = c.put("/api/ingestion/flows/idx", json={"steps": [step]})  # no types: every type with Fast search on
        assert r.status_code == 201, r.text
        task = yaml.safe_load((ws / "pipelines" / "idx.yaml").read_text())["tasks"][0]
        assert task == {"key": "rebuild_search", "type": "python", "entrypoint": "prooflix.tasks.fast_search:rebuild",
                        "parameters": {"types": [], "full": False}}
        c.post("/api/auth/logout")

        # without the Object Model tab: not added, changed, run or deleted
        c.post("/api/auth/login", json={"username": "ing", "password": GOOD})
        catalog = c.get("/api/ingestion/step-catalog").json()
        assert catalog["can_search"] is False and catalog["search_types"] == []
        refused = "need the Object Model tab"
        r = c.put("/api/ingestion/flows/other", json={"steps": [step]})
        assert r.status_code == 403 and refused in r.text
        assert refused in c.post("/api/ingestion/flows/other/preview", json={"steps": [step]}).json()["errors"][0]
        assert c.post("/api/ingestion/flows/idx/runs", json={}).status_code == 403
        assert c.delete("/api/ingestion/flows/idx").status_code == 403


BRONZE = ("name: Bronze\nparameters:\n  source_dir: source\n  file_format: avro\n"
          "  tables: {type: list, default: []}\n  from_date: {type: date}\n"
          "tasks:\n  - key: ingest\n    type: shell\n    command: echo read\n")
FOLDER = {"kind": "ingest", "key": "ingest_folder", "method": "folder", "pipeline": "bronze",
          "tables": [{"source": "accounts", "target": "accounts"}, {"source": "cities", "target": "cities"}]}


def test_shared_folder_steps(client):
    c, ws = client
    (ws / "pipelines" / "bronze.yaml").write_text(BRONZE)
    readers = c.get("/api/ingestion/step-catalog").json()["folder_readers"]
    assert readers == [{"id": "bronze", "name": "Bronze", "source_dir": "source", "file_format": "avro"}]

    r = c.put("/api/ingestion/flows/folders", json={"steps": [FOLDER, CODE | {"arguments": {"run_date": "2026-01-01"}}]})
    assert r.status_code == 201, r.text
    task = yaml.safe_load((ws / "pipelines" / "folders.yaml").read_text())["tasks"][0]
    assert task == {"key": "ingest_folder", "type": "pipeline", "pipeline": "bronze",
                    "parameters": {"tables": ["accounts", "cities"]}}
    step = c.get("/api/ingestion/flows/folders").json()["steps"][0]
    assert (step["kind"], step["method"], step["pipeline"], step["connection"]) == ("ingest", "folder", "bronze", "")
    assert [t["target"] for t in step["tables"]] == ["accounts", "cities"]
    run = _wait(c, c.post("/api/ingestion/flows/folders/runs", json={}).json()["id"])
    assert run["status"] == "SUCCEEDED", run

    # no sub-folder chosen: all of them, new ones included
    assert c.put("/api/ingestion/flows/folders", json={"steps": [{**FOLDER, "tables": []}]}).status_code == 200
    assert yaml.safe_load((ws / "pipelines" / "folders.yaml").read_text())["tasks"][0]["parameters"] == {}
    assert c.get("/api/ingestion/flows/folders").json()["steps"][0]["tables"] == []

    # its tables are bronze tables like any other ingest step's
    assert c.put("/api/ingestion/flows/folders", json={"steps": [FOLDER]}).status_code == 200
    r = c.put("/api/ingestion/flows/again", json={"steps": [{**FOLDER, "key": "again"}]})
    assert r.status_code == 409 and "The flow folders already writes bronze.accounts" in r.text

    # a Run pipeline step of Bronze that sets more than the tables stays one
    run_pipe = {"kind": "pipeline", "key": "redo", "pipeline": "bronze", "parameters": {"from_date": "2026-01-01"}}
    assert c.put("/api/ingestion/flows/redo", json={"steps": [run_pipe]}).status_code == 201
    assert c.get("/api/ingestion/flows/redo").json()["steps"][0]["kind"] == "pipeline"


@pytest.mark.parametrize("change, message", [
    ({"pipeline": "silver_accounts"}, "doesn't read the shared folder"),
    ({"pipeline": None}, "choose the pipeline that reads the shared folder"),
    ({"connection": "bankdb"}, "reads no connection"),
    ({"tables": [{"source": "Bad-Name", "target": "x"}]}, "can't be a bronze table name"),
])
def test_bad_shared_folder_steps(client, change, message):
    c, ws = client
    (ws / "pipelines" / "bronze.yaml").write_text(BRONZE)
    r = c.put("/api/ingestion/flows/bad", json={"steps": [{**FOLDER, **change}]})
    assert r.status_code == 422 and message in r.text, r.text


def test_shared_folder_steps_need_only_the_ingestion_tab(tmp_path: Path):
    ws = _workspace(tmp_path)
    (ws / "pipelines" / "bronze.yaml").write_text(BRONZE)
    settings = Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "catalog", auth=True)
    with TestClient(create_app(settings)) as c:
        c.post("/api/auth/setup", json={"username": "boss", "password": GOOD})
        c.post("/api/users", json={"username": "ing", "password": GOOD, "tabs": ["ingestion"]})
        c.post("/api/auth/logout")
        c.post("/api/auth/login", json={"username": "ing", "password": GOOD})
        assert [r["id"] for r in c.get("/api/ingestion/step-catalog").json()["folder_readers"]] == ["bronze"]
        assert c.put("/api/ingestion/flows/mine", json={"steps": [FOLDER]}).status_code == 201
        assert c.post("/api/ingestion/flows/mine/runs", json={}).status_code == 202
        assert c.delete("/api/ingestion/flows/mine").status_code == 204
