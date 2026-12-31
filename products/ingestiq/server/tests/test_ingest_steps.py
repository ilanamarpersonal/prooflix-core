"""Ingestion steps in ordinary pipelines (ingest_steps.py, pipelines/task_yaml.py, api/ingest_steps.py)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from prooflix.config import Settings
from prooflix.main import create_app
from prooflix.pipelines.task_yaml import TaskEditError, insert_task, remove_task, replace_task, set_depends_on

GOOD = "Secret123"

E2E = '''# E2E: bronze, then silver, then gold.
name: E2E
parameters:
  tenant_id:
    type: identifier
    default: tenant1

tasks:
  # Call bronze as a sub-pipeline.
  - key: run_bronze
    type: pipeline
    pipeline: bronze
    parameters:
      tenant_id: ${params.tenant_id}

  # Then silver:
  # only once bronze succeeded.
  - key: run_silver
    type: shell
    command: |
      # not a comment of the file
      echo silver
    depends_on: [run_bronze]   # waits

  # Then gold.
  - key: run_gold
    type: shell
    command: echo "${tasks.run_bronze.output.rows}"
    depends_on:
      - run_silver
      - run_bronze

outputs:
  rows: ${tasks.run_bronze.output.rows}
'''
BRONZE = ("name: Bronze\nparameters:\n  tenant_id: {type: identifier, default: tenant1}\n  source_dir: source\n"
          "  tables: {type: list, default: []}\n  from_date: {type: date}\n"
          "tasks:\n  - key: ingest\n    type: shell\n    command: echo read\noutputs:\n  rows: 1\n")
DB = {"kind": "ingest", "key": "ingest_bank", "method": "query", "connection": "bankdb", "after": [],
      "tables": [{"source": "core.loans", "target": "loans", "watermark": "updated_at", "keys": ["id"]}]}
CDC = {**DB, "key": "follow", "method": "cdc", "tables": [{"source": "core.cards", "target": "cards", "keys": ["id"]}]}
FOLDER = {"kind": "ingest", "key": "run_bronze", "method": "folder", "pipeline": "bronze", "after": [],
          "tables": [{"source": "accounts", "target": "accounts"}]}
URL = "/api/pipelines/e2e/ingest-steps"
TASKS = "/api/pipelines/e2e/tasks"


def _workspace(root: Path) -> Path:
    ws = root / "ws"
    (ws / "pipelines").mkdir(parents=True)
    (ws / "src" / "runtime").mkdir(parents=True)
    (ws / "src" / "runtime" / "spark_session.py").write_text("def get_spark(ctx=None):\n    return None\n")
    (ws / "pipelines" / "bronze.yaml").write_text(BRONZE)
    (ws / "pipelines" / "e2e.yaml").write_text(E2E)
    for table in ("accounts", "cities"):
        (ws / "source" / table).mkdir(parents=True)
    return ws


@pytest.fixture
def client(tmp_path: Path):
    ws = _workspace(tmp_path)
    settings = Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "catalog")
    with TestClient(create_app(settings)) as c:
        c.put("/api/ingestion/connections/bankdb",
              json={"kind": "postgresql", "host": "db", "database": "bank", "user": "u", "password": "pw"})
        yield c, ws


def _file(ws: Path, name: str = "e2e") -> tuple[str, dict[str, dict]]:
    text = (ws / "pipelines" / f"{name}.yaml").read_text()
    return text, {t["key"]: t for t in yaml.safe_load(text)["tasks"]}


# ------------------------------------------------------------------ the text
def test_edits_change_only_the_lines_of_their_task():
    new = {"key": "x", "type": "shell", "command": "echo x"}
    for index in range(4):
        text = insert_task(E2E, new, index)
        assert [t["key"] for t in yaml.safe_load(text)["tasks"]].index("x") == index
        assert [line for line in text.split("\n") if line not in E2E.split("\n")] == [
            "  - {key: x, type: shell, command: echo x}"] or "- key: x" in text
        assert remove_task(text, "x") == E2E  # and back, byte for byte
    text = replace_task(E2E, "run_silver", new)
    assert "# Then silver:\n  # only once bronze" in text and "# Then gold.\n  - key: run_gold" in text


def test_depends_on_in_every_layout():
    text = set_depends_on(E2E, "run_bronze", ["run_x"])  # it had none
    assert "      tenant_id: ${params.tenant_id}\n    depends_on: [run_x]\n\n  # Then silver:" in text
    assert set_depends_on(text, "run_bronze", []) == E2E
    text = set_depends_on(E2E, "run_gold", ["run_silver"])  # a block list
    assert "    depends_on: [run_silver]\n\noutputs:" in text
    flow = "tasks:\n- {key: a, type: shell, command: x}\n- {key: b, type: shell, command: y, depends_on: [a]}\n"
    assert yaml.safe_load(set_depends_on(flow, "b", []))["tasks"][1] == {"key": "b", "type": "shell", "command": "y"}
    first = "tasks:\n- depends_on: [b]\n  key: a\n- key: b\n"
    assert yaml.safe_load(set_depends_on(first, "a", []))["tasks"][0] == {"depends_on": [], "key": "a"}


def test_a_layout_it_cant_edit_is_refused():
    for text in ("tasks: [{key: a}]\n", "tasks:\n  -\n    key: a\n", "name: x\n"):
        with pytest.raises(TaskEditError):
            insert_task(text, {"key": "b"}, 1)
    # an indicator of 4 columns, a last block scalar with a # line of its own
    text = "tasks:\n    -   key: a\n        command: |\n            echo\n\n            # done\n"
    assert yaml.safe_load(insert_task(text, {"key": "b"}, 1))["tasks"][1] == {"key": "b"}


# ------------------------------------------------------------------ the routes
def test_add_a_method_as_a_step(client):
    c, ws = client
    listed = c.get(URL).json()
    assert listed["refused"] is None
    assert [(s["key"], s["method"], s["pipeline"], s["tables"]) for s in listed["steps"]] == [
        ("run_bronze", "folder", "bronze", [])]

    r = c.post(URL, json={"step": DB, "before": ["run_silver"]})
    assert r.status_code == 201, r.text
    assert {"source": "ingest_bank", "target": "run_silver"} in r.json()["graph"]["edges"]
    text, tasks = _file(ws)
    assert list(tasks) == ["run_bronze", "ingest_bank", "run_silver", "run_gold"]
    assert tasks["ingest_bank"]["entrypoint"] == "prooflix.tasks.jdbc_ingest:run"
    assert tasks["ingest_bank"]["parameters"]["tenant_id"] == "${params.tenant_id}"  # the run's tenant
    assert tasks["run_silver"]["depends_on"] == ["run_bronze", "ingest_bank"]
    assert "depends_on" not in tasks["ingest_bank"]
    for comment in ("# E2E: bronze", "# Call bronze", "# Then silver:\n  # only once", "# Then gold."):
        assert comment in text
    assert c.get("/api/pipelines/e2e").json()["valid"]
    # shown again by the form as it was saved
    step = next(s for s in c.get(URL).json()["steps"] if s["key"] == "ingest_bank")
    assert (step["method"], step["connection"], step["tables"][0]["target"]) == ("query", "bankdb", "loans")

    assert c.delete(f"{TASKS}/ingest_bank").status_code == 200
    assert _file(ws)[1] == {t["key"]: t for t in yaml.safe_load(E2E)["tasks"]}


def test_change_the_method_of_a_step(client):
    c, ws = client
    r = c.put(f"{URL}/run_bronze", json={"step": {**DB, "key": "run_bronze"}, "before": ["run_silver", "run_gold"]})
    assert r.status_code == 200, r.text
    text, tasks = _file(ws)
    assert tasks["run_bronze"]["type"] == "python" and "pipeline" not in tasks["run_bronze"]
    assert "${tasks.run_bronze.output.rows}" in text and "# Call bronze" in text
    # back to the shared folder, some sub-folders only: its tenant again
    r = c.put(f"{URL}/run_bronze", json={"step": FOLDER, "before": ["run_silver", "run_gold"]})
    assert r.status_code == 200, r.text
    assert _file(ws)[1]["run_bronze"]["parameters"] == {"tables": ["accounts"], "tenant_id": "${params.tenant_id}"}


def test_a_change_keeps_what_the_form_doesnt_show(client):
    c, ws = client
    path = ws / "pipelines" / "e2e.yaml"
    path.write_text(E2E.replace("      tenant_id: ${params.tenant_id}", "      tenant_id: tenant9\n      from_date: 2026-01-01"))
    r = c.put(f"{URL}/run_bronze", json={"step": FOLDER, "before": ["run_silver", "run_gold"]})
    assert r.status_code == 200, r.text
    p = _file(ws)[1]["run_bronze"]["parameters"]
    assert p["tenant_id"] == "tenant9" and str(p["from_date"]) == "2026-01-01" and p["tables"] == ["accounts"]


def test_a_renamed_step_is_followed(client):
    c, ws = client
    r = c.put(f"{URL}/run_bronze", json={"step": {**FOLDER, "key": "landing"}, "before": ["run_silver", "run_gold"]})
    assert r.status_code == 200, r.text
    text, tasks = _file(ws)
    assert "run_bronze" not in text and tasks["run_gold"]["depends_on"] == ["run_silver", "landing"]
    assert "rows: ${tasks.landing.output.rows}" in text


def test_removing_a_step_in_the_middle_keeps_the_order(client):
    c, ws = client
    assert c.post(URL, json={"step": {**DB, "after": ["run_bronze"]}, "before": ["run_silver"]}).status_code == 201
    text = _file(ws)[0].replace("depends_on: [run_bronze, ingest_bank]", "depends_on: [ingest_bank]")
    (ws / "pipelines" / "e2e.yaml").write_text(text)
    assert c.delete(f"{TASKS}/ingest_bank").status_code == 200
    assert _file(ws)[1]["run_silver"]["depends_on"] == ["run_bronze"]


@pytest.mark.parametrize("step, before, status, message", [
    ({**DB, "connection": "nowhere"}, [], 422, "No connection named"),
    ({**DB, "key": "run_gold"}, [], 409, "already has a step called run_gold"),
    ({**DB, "after": ["missing"]}, [], 422, "No other step called missing"),
    ({**DB, "after": ["run_silver"]}, ["run_silver"], 422, "cycle"),
    ({**DB, "tables": []}, [], 422, "add a table"),
    ({**FOLDER, "key": "again", "pipeline": "e2e"}, [], 422, "doesn't read the shared folder"),
    # run_bronze reads every sub-folder of source/, accounts included
    ({**DB, "tables": [{"source": "core.accounts", "target": "accounts"}]}, [], 409, "run_bronze already writes bronze.accounts"),
    ({**FOLDER, "key": "again"}, [], 409, "run_bronze already writes bronze.accounts"),
])
def test_refused_steps_change_nothing(client, step, before, status, message):
    c, ws = client
    r = c.post(URL, json={"step": step, "before": before})
    assert r.status_code == status and message in r.text, r.text
    assert _file(ws)[0] == E2E


def test_a_used_step_cant_be_removed(client):
    c, ws = client
    r = c.delete(f"{TASKS}/run_bronze")  # the outputs use its rows
    assert r.status_code == 422 and "run_bronze" in r.text and _file(ws)[0] == E2E
    assert c.delete(f"{TASKS}/nothing").status_code == 404
    assert c.get("/api/pipelines/nothing/ingest-steps").status_code == 404


def test_cdc_steps(client, monkeypatch):
    c, ws = client
    dropped = []
    monkeypatch.setattr("prooflix.tasks.cdc_ingest.drop_slot", lambda conn, job: dropped.append(job))
    assert c.post(URL, json={"step": CDC, "before": []}).status_code == 201
    assert "tenant_id" not in _file(ws)[1]["follow"]["parameters"]  # one log position for the pipeline
    other = {**CDC, "key": "more", "tables": [{"source": "core.x", "target": "x", "keys": ["id"]}]}
    r = c.post(URL, json={"step": other})
    assert r.status_code == 409 and "add the tables to it" in r.text
    assert c.put(f"{URL}/follow", json={"step": {**CDC, "retries": 1}}).status_code == 200 and dropped == []
    assert c.delete(f"{TASKS}/follow").status_code == 200 and dropped == ["e2e"]


def test_jobs_see_a_pipelines_tables(client):
    c, ws = client
    assert c.post(URL, json={"step": DB}).status_code == 201
    job = {"connection": "bankdb", "tables": [{"source": "core.loans", "target": "loans"}]}
    r = c.put("/api/ingestion/jobs/mine", json=job)
    assert r.status_code == 409 and "The pipeline e2e already writes bronze.loans" in r.text


def test_generated_pipelines_are_changed_on_their_screen(client):
    c, ws = client
    job = {"connection": "bankdb", "tables": [{"source": "core.loans", "target": "loans"}]}
    assert c.put("/api/ingestion/jobs/mine", json=job).status_code == 201
    url = "/api/pipelines/mine/ingest-steps"
    assert "the Ingestion tab" in c.get(url).json()["refused"]
    assert c.post(url, json={"step": {**DB, "key": "b"}}).status_code == 409


def test_they_need_both_tabs(tmp_path: Path):
    ws = _workspace(tmp_path)
    settings = Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "catalog", auth=True)
    with TestClient(create_app(settings)) as c:
        c.post("/api/auth/setup", json={"username": "boss", "password": GOOD})
        for name, tabs in (("both", ["ingestion", "pipelines"]), ("pipe", ["pipelines"]), ("ing", ["ingestion"])):
            c.post("/api/users", json={"username": name, "password": GOOD, "tabs": tabs})
        change = {"step": {**FOLDER, "retries": 1}, "before": ["run_silver", "run_gold"]}
        for name, status in (("both", 200), ("pipe", 403), ("ing", 403)):
            c.post("/api/auth/logout")
            c.post("/api/auth/login", json={"username": name, "password": GOOD})
            assert c.put(f"{URL}/run_bronze", json=change).status_code == status, name
            if name == "pipe":
                assert "Ingestion tab" in c.get(URL).json()["refused"]
                assert c.delete(f"{TASKS}/run_bronze").status_code == 403
                assert c.post(URL, json={"step": DB}).status_code == 403


def test_the_tasks_write_the_tenants_catalog():
    from types import SimpleNamespace

    from prooflix.tasks import bronze_catalog

    rt = SimpleNamespace(tenant_catalog=lambda ctx, schemas, **kw: kw)
    assert bronze_catalog(rt, None, "bronze", "tenant2") == {"catalog": "tenant2"}
    assert bronze_catalog(rt, None, "bronze", None) == {}  # the workspace's default


def test_an_ingestion_steps_code_is_prooflixs_own(client):
    c, ws = client
    assert c.post(URL, json={"step": DB}).status_code == 201
    code = c.get("/api/pipelines/e2e/tasks/ingest_bank/code")
    assert code.status_code == 200, code.text
    assert code.json()["path"] is None and "def run(" in code.json()["content"] and code.json()["line"] > 1


def test_any_step_can_be_removed(client):
    c, ws = client
    r = c.delete(f"{TASKS}/run_silver")
    assert r.status_code == 200, r.text
    text = (ws / "pipelines" / "e2e.yaml").read_text()
    assert "run_silver" not in text and "# Then gold." in text and "# Then silver" not in text
    # what waited for it now waits for what it waited for
    assert next(t for t in yaml.safe_load(text)["tasks"] if t["key"] == "run_gold")["depends_on"] == ["run_bronze"]
    assert c.delete(f"{TASKS}/run_gold").status_code == 200
    r = c.delete(f"{TASKS}/run_bronze")
    assert r.status_code == 422 and "run_bronze" in r.text  # the pipeline's outputs use it


def test_the_only_step_can_be_removed_and_another_added(client):
    c, ws = client
    path, url = ws / "pipelines" / "mine.yaml", "/api/pipelines/mine"
    path.write_text("name: Mine\n\n# what it does\ntasks:  # in order\n  # the first\n  - key: go\n    type: shell\n"
                    "    command: echo go\n\n# the end\n")
    r = c.delete(f"{url}/tasks/go")
    assert r.status_code == 200 and r.json()["valid"] and r.json()["graph"]["nodes"] == [], r.text
    assert path.read_text() == "name: Mine\n\n# what it does\ntasks: []  # in order\n\n# the end\n"
    r = c.post(f"{url}/runs")
    assert r.status_code == 422 and "no steps yet" in r.text
    r = c.post(f"{url}/ingest-steps", json={"step": DB})
    assert r.status_code == 201, r.text
    text = path.read_text()
    assert text.startswith("name: Mine\n\n# what it does\ntasks:  # in order\n  - key: ingest_bank\n")
    assert text.endswith("\n\n# the end\n")


def test_the_only_step_stays_when_the_pipeline_must_run(client):
    c, ws = client
    r = c.delete("/api/pipelines/bronze/tasks/ingest")
    assert r.status_code == 409 and "e2e runs this pipeline" in r.text
    (ws / "pipelines" / "nightly.yaml").write_text(
        "schedule: {cron: '0 1 * * *'}\ntasks:\n  - {key: go, type: shell, command: echo go}\n")
    r = c.delete("/api/pipelines/nightly/tasks/go")
    assert r.status_code == 422 and "pause or remove its schedule" in r.text


def test_only_an_admin_deletes_a_step(tmp_path: Path):
    ws = _workspace(tmp_path)
    before = (ws / "pipelines" / "e2e.yaml").read_text()
    settings = Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "catalog", auth=True)
    with TestClient(create_app(settings)) as c:
        c.post("/api/auth/setup", json={"username": "boss", "password": GOOD})
        c.post("/api/users", json={"username": "ann", "password": GOOD, "tabs": ["ingestion", "pipelines"]})
        for name, status in (("ann", 403), ("boss", 200)):
            c.post("/api/auth/logout")
            c.post("/api/auth/login", json={"username": name, "password": GOOD})
            r = c.delete(f"{TASKS}/run_silver")
            assert r.status_code == status, r.text
            if name == "ann":
                assert "Only an admin" in r.text and (ws / "pipelines" / "e2e.yaml").read_text() == before


SILVER = {"kind": "pipeline", "key": "run_clean", "pipeline": "clean", "parameters": {"tenant_id": "${params.tenant_id}"},
          "after": ["run_gold"]}
CLEAN = ("name: Clean\nparameters:\n  tenant_id: {type: identifier, default: tenant1}\n"
         "tasks:\n  - key: go\n    type: shell\n    command: echo go\noutputs:\n  rows: 1\n")


def test_steps_that_run_another_pipeline(client):
    c, ws = client
    (ws / "pipelines" / "clean.yaml").write_text(CLEAN)
    url = "/api/pipelines/e2e/steps"
    r = c.post(url, json={"step": SILVER})
    assert r.status_code == 201, r.text
    text = (ws / "pipelines" / "e2e.yaml").read_text()
    task = yaml.safe_load(text)["tasks"][-1]
    assert task == {"key": "run_clean", "type": "pipeline", "pipeline": "clean", "depends_on": ["run_gold"],
                    "parameters": {"tenant_id": "${params.tenant_id}"}}
    assert "# Then silver:" in text  # the rest stays
    got = c.get(URL).json()
    assert [s["key"] for s in got["other_steps"]] == ["run_clean"] and got["folder_readers"] == ["bronze"]
    assert [s["key"] for s in got["steps"]] == ["run_bronze"]
    # changed: its name, its place, its parameters
    change = {**SILVER, "key": "tidy", "after": ["run_silver"], "parameters": {}}
    assert c.put(f"{url}/run_clean", json={"step": change, "before": ["run_gold"]}).status_code == 200
    tasks = {t["key"]: t for t in yaml.safe_load((ws / "pipelines" / "e2e.yaml").read_text())["tasks"]}
    assert tasks["tidy"] == {"key": "tidy", "type": "pipeline", "pipeline": "clean", "depends_on": ["run_silver"]}
    assert "tidy" in tasks["run_gold"]["depends_on"]


def test_what_a_pipeline_step_cant_be(client):
    c, ws = client
    (ws / "pipelines" / "clean.yaml").write_text(CLEAN)
    url, before = "/api/pipelines/e2e/steps", (ws / "pipelines" / "e2e.yaml").read_text()
    for step, status, words in (
        ({**SILVER, "pipeline": "bronze", "parameters": {}}, 409, "Ingest tables"),
        ({**SILVER, "pipeline": "nothing"}, 422, "nothing"),
        ({**SILVER, "pipeline": "e2e", "parameters": {}}, 422, "e2e"),  # itself
        ({**SILVER, "key": "run_gold", "after": []}, 409, "already has a step"),
        ({**SILVER, "after": ["nobody"]}, 422, "nobody"),
        ({**SILVER, "parameters": {"typo": 1}}, 422, "typo"),
    ):
        r = c.post(url, json={"step": step})
        assert r.status_code == status and words in r.text, (step, r.text)
    assert c.put(f"{url}/run_silver", json={"step": SILVER}).status_code == 409  # a shell step
    assert c.put(f"{url}/nobody", json={"step": SILVER}).status_code == 404
    assert (ws / "pipelines" / "e2e.yaml").read_text() == before


def test_a_step_added_to_tasks_on_one_line(client):
    c, ws = client
    (ws / "pipelines" / "clean.yaml").write_text(CLEAN)
    (ws / "pipelines" / "mine.yaml").write_text(
        "name: My pipeline\nparameters:\n  who: world\n\ntasks:\n  - {key: ingest_folder, type: pipeline, pipeline: bronze}\n")
    step = {**SILVER, "parameters": {}, "after": ["ingest_folder"]}
    assert c.post("/api/pipelines/mine/steps", json={"step": step}).status_code == 201
    tasks = yaml.safe_load((ws / "pipelines" / "mine.yaml").read_text())["tasks"]
    assert [t["key"] for t in tasks] == ["ingest_folder", "run_clean"] and tasks[1]["depends_on"] == ["ingest_folder"]


def test_steps_that_run_workspace_code_or_rebuild_the_search(client):
    c, ws = client
    (ws / "src" / "checks.py").write_text("def rows(table: str, least: int = 1):\n    \"\"\"Count.\"\"\"\n")
    catalog = c.get("/api/pipelines/e2e/step-catalog").json()
    assert "checks:rows" in [f["entrypoint"] for f in catalog["functions"]]
    assert "e2e" not in [p["id"] for p in catalog["pipelines"]]
    assert "e2e" in [p["id"] for p in c.get("/api/pipelines/-/step-catalog").json()["pipelines"]]

    url = "/api/pipelines/e2e/steps"
    code = {"kind": "code", "key": "count", "entrypoint": "checks:rows", "arguments": {"table": "a"}, "after": ["run_gold"]}
    assert c.post(url, json={"step": code}).status_code == 201
    search = {"kind": "search", "key": "find", "types": [], "full": True, "after": ["count"]}
    r = c.post(url, json={"step": search})
    assert r.status_code == 201, r.text
    _, tasks = _file(ws)
    assert tasks["count"] == {"key": "count", "type": "python", "entrypoint": "checks:rows",
                              "parameters": {"table": "a"}, "depends_on": ["run_gold"]}
    assert tasks["find"]["entrypoint"] == "prooflix.tasks.fast_search:rebuild"
    assert [(s["key"], s["kind"]) for s in c.get(URL).json()["other_steps"]] == [("count", "code"), ("find", "search")]
    changed = {**code, "arguments": {"table": "b", "least": 2}}
    assert c.put(f"{url}/count", json={"step": changed, "before": ["find"]}).status_code == 200
    assert _file(ws)[1]["count"]["parameters"] == {"table": "b", "least": 2}
    for bad in ({**code, "key": "x", "entrypoint": "prooflix.tasks.jdbc_ingest:run"}, {**code, "key": "x", "kind": "shell"}):
        assert c.post(url, json={"step": bad}).status_code == 422
