"""What a pipeline's steps can call (steps.py, api/step_catalog.py), and the files Ingestion's flows left."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from prooflix.config import Settings
from prooflix.main import create_app
from prooflix.steps import workspace_functions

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


CODE = {"kind": "code", "key": "enrich", "entrypoint": "bank.enrich:accounts",
        "arguments": {"run_date": "2026-12-10", "min_balance": 2000}, "after": []}
HELLO = "name: Mine\ntasks:\n  - key: hello\n    type: shell\n    command: echo hi\n"
BRONZE = ("name: Bronze\nparameters:\n  source_dir: source\n  file_format: avro\n"
          "  tables: {type: list, default: []}\n  from_date: {type: date}\n"
          "tasks:\n  - key: ingest\n    type: shell\n    command: echo read\n")
# as the Ingestion tab's Flows wrote them, before pipelines had an Add step menu
FLOW = """# Managed by the Ingestion tab: a flow of steps: ingest tables, run workspace code, run pipelines.
# Configure it there: saving the flow rewrites this file.
name: Daily bank
description: A flow of 2 steps (Ingestion tab).
schedule:
  cron: "0 2 * * *"
  timezone: UTC
tasks:
- key: ingest_core
  type: python
  entrypoint: prooflix.tasks.jdbc_ingest:run
  parameters:
    connection: bankdb
    start_date: null
    tables:
    - {source: core.accounts, target: accounts, columns: [], keys: [id], watermark: updated_at, format: null}
- key: enrich
  type: python
  entrypoint: bank.enrich:accounts
  parameters: {run_date: '2026-12-10'}
  depends_on: [ingest_core]
"""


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
    (ws / "pipelines" / "bronze.yaml").write_text(BRONZE)
    cat = c.get("/api/pipelines/-/step-catalog").json()  # a pipeline that isn't there yet
    assert cat["project"] == "" and cat["ingest_ready"] is True
    assert "bank.enrich:accounts" in {f["entrypoint"] for f in cat["functions"]}
    silver = next(p for p in cat["pipelines"] if p["id"] == "silver_accounts")
    assert silver["parameters"]["run_date"] == {"type": "date", "required": True}
    assert cat["folder_readers"] == [{"id": "bronze", "name": "Bronze", "source_dir": "source", "file_format": "avro"}]
    mine = c.get("/api/pipelines/silver_accounts/step-catalog").json()
    assert "silver_accounts" not in {p["id"] for p in mine["pipelines"]}  # it doesn't run itself
    paths = {r.path for r in c.app.routes if hasattr(r, "path")}
    assert not [x for x in paths if x.startswith("/api/ingestion/") and ("flow" in x or "step" in x)]


def test_outputs_are_suggested_from_the_newest_run(client):
    c, ws = client
    (ws / "pipelines" / "mine.yaml").write_text(HELLO)
    assert c.post("/api/pipelines/mine/steps", json={"step": CODE}).status_code == 201
    run = _wait(c, c.post("/api/pipelines/mine/runs", json={}).json()["id"])
    assert run["status"] == "SUCCEEDED" and run["tasks"]["enrich"]["output"] == {"rows": 200, "run_date": "2026-12-10"}
    functions = c.get("/api/pipelines/mine/step-catalog").json()["functions"]
    assert next(f for f in functions if f["entrypoint"] == CODE["entrypoint"])["outputs"] == ["rows", "run_date"]


@pytest.mark.parametrize("step, message", [
    ({**CODE, "entrypoint": "bank.enrich:missing"}, "no function bank.enrich:missing in src/"),
    ({**CODE, "entrypoint": "os:system"}, "no function os:system"),
    ({**CODE, "entrypoint": "prooflix.tasks.jdbc_ingest:run"}, "runs workspace code"),
    ({**CODE, "arguments": {"ctx": 1}}, "ctx is given by Prooflix"),
    ({"kind": "search", "key": "s", "types": ["Nope"]}, "no published type with Fast search on: Nope"),
    ({"kind": "search", "key": "s", "types": ["A", "A"]}, "listed twice"),
])
def test_refused_steps(client, step, message):
    c, ws = client
    (ws / "pipelines" / "mine.yaml").write_text(HELLO)
    r = c.post("/api/pipelines/mine/steps", json={"step": step})
    assert r.status_code == 422 and message in r.text, r.text
    assert (ws / "pipelines" / "mine.yaml").read_text() == HELLO


def test_a_step_whose_function_is_gone_can_still_be_edited(client):
    c, ws = client
    (ws / "pipelines" / "mine.yaml").write_text(HELLO)
    assert c.post("/api/pipelines/mine/steps", json={"step": CODE}).status_code == 201
    (ws / "src" / "bank" / "enrich.py").write_text("")
    assert c.put("/api/pipelines/mine/steps/enrich", json={"step": {**CODE, "retries": 1}}).status_code == 200


def test_a_former_flow_is_an_ordinary_pipeline(client):
    c, ws = client
    path = ws / "pipelines" / "daily_bank.yaml"
    path.write_text(FLOW)
    d = c.get("/api/pipelines/daily_bank").json()
    assert d["valid"] is True and d["schedule"]["cron"] == "0 2 * * *"
    listed = c.get("/api/pipelines/daily_bank/ingest-steps").json()
    assert listed["refused"] is None and listed["generated"] is False
    assert [s["key"] for s in listed["steps"]] == ["ingest_core"]
    assert [s["key"] for s in listed["other_steps"]] == ["enrich"]
    # neither a job nor a source card, and its tables are taken
    assert c.get("/api/ingestion/jobs").json()["jobs"] == []
    assert {s["method"]: s for s in c.get("/api/ingestion/methods").json()}["database"]["pipelines"] == 0
    job = {"connection": "bankdb", "tables": [{"source": "core.accounts", "target": "accounts"}]}
    r = c.put("/api/ingestion/jobs/other", json=job)
    assert r.status_code == 409 and "The pipeline daily_bank already writes bronze.accounts" in r.text
    assert path.read_text() == FLOW  # reading it changed nothing

    # the first change drops the comment that said its screen rewrites the file; the rest stays as it was
    body = FLOW.split("\n", 2)[2]
    assert c.post("/api/pipelines/daily_bank/steps", json={"step": {
        **CODE, "key": "again", "after": ["enrich"]}}).status_code == 201
    text = path.read_text()
    assert text.startswith(body) and "Managed by" not in text


@pytest.mark.parametrize("change", ["details", "schedule"])
def test_a_former_flows_details_and_schedule(client, change):
    c, ws = client
    path = ws / "pipelines" / "daily_bank.yaml"
    path.write_text(FLOW)
    if change == "details":
        r = c.put("/api/pipelines/daily_bank/details", json={"name": "Bank", "description": None})
    else:
        r = c.put("/api/pipelines/daily_bank/schedule", json={"cron": "0 3 * * *", "timezone": "UTC", "enabled": True})
    assert r.status_code == 200, r.text
    assert "Managed by" not in path.read_text() and "entrypoint: bank.enrich:accounts" in path.read_text()


def test_a_former_flow_of_one_step_isnt_a_job(client):
    c, ws = client
    (ws / "pipelines" / "one.yaml").write_text(FLOW.split("- key: enrich")[0])
    assert c.get("/api/ingestion/jobs").json()["jobs"] == []
    assert c.post("/api/ingestion/jobs/one/runs", json={}).status_code == 404  # not run as a job
    job = {"connection": "bankdb", "tables": [{"source": "x.y", "target": "z"}]}
    assert c.put("/api/ingestion/jobs/one", json=job).status_code == 409


def test_steps_need_their_tabs(tmp_path: Path):
    ws = _workspace(tmp_path)
    (ws / "pipelines" / "mine.yaml").write_text(HELLO)
    settings = Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "catalog", auth=True)
    search = {"kind": "search", "key": "rebuild_search"}
    with TestClient(create_app(settings)) as c:
        c.post("/api/auth/setup", json={"username": "boss", "password": GOOD})
        for name, tabs in (("modeler", ["pipelines", "ontology"]), ("dev", ["pipelines"]), ("ing", ["ingestion"])):
            c.post("/api/users", json={"username": name, "password": GOOD, "tabs": tabs})
        c.post("/api/auth/logout")

        c.post("/api/auth/login", json={"username": "ing", "password": GOOD})
        assert c.get("/api/pipelines/mine/step-catalog").status_code == 403
        assert c.post("/api/pipelines/mine/steps", json={"step": CODE}).status_code == 403
        c.post("/api/auth/logout")

        c.post("/api/auth/login", json={"username": "dev", "password": GOOD})
        catalog = c.get("/api/pipelines/mine/step-catalog").json()
        assert catalog["functions"] and catalog["can_search"] is False and catalog["search_types"] == []
        r = c.post("/api/pipelines/mine/steps", json={"step": search})
        assert r.status_code == 403 and "need the Object Model tab" in r.text
        assert c.post("/api/pipelines/mine/steps", json={"step": CODE}).status_code == 201
        c.post("/api/auth/logout")

        c.post("/api/auth/login", json={"username": "modeler", "password": GOOD})
        assert c.get("/api/pipelines/mine/step-catalog").json()["can_search"] is True
        assert c.post("/api/pipelines/mine/steps", json={"step": search}).status_code == 201
