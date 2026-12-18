"""Functions on objects: read from source, published by admins, run isolated with the caller's access."""

from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from prooflix import object_assist, object_functions as fx, ontology
from prooflix.config import Settings
from prooflix.main import create_app
from tests.test_object_assist import ACCOUNT, CUSTOMER, GOOD, FakeClaude, _use

CODE = '''
import os
from prooflix_functions import function

@function(on="Customer", returns="number", label="Big accounts", description="Accounts over 1,000")
def big_accounts(customer, objects):
    print("checking", customer.key)
    return sum(1 for a in objects.links(customer, "accounts") if (a.balance or 0) > 1000)

@function(on="Customer", returns="string")
def contact(customer, objects):
    return customer.email

@function(on="Customer", returns="json")
def environment(customer, objects):
    return sorted(k for k in os.environ if "SECRET" in k or "ANTHROPIC" in k or "PROOFLIX" in k)

@function(on="Customer", kind="action", label="Freeze all", params={"status": "string"}, allowed=["role:user"])
def freeze_all(customer, objects, edits, status="frozen"):
    for a in objects.links(customer, "accounts"):
        edits.set(a, "status", status)

@function(on="Customer", kind="action", allowed=["user:olga"])
def olga_only(customer, objects, edits):
    edits.set(customer, "city", "Haifa")

@function(on="Customer", kind="action")
def bad_edit(customer, objects, edits):
    edits.set(customer, "nope", 1)
'''


def _write(folder: Path, table: pa.Table) -> None:
    folder.mkdir(parents=True)
    pq.write_table(table, folder / "part-0.parquet")


@pytest.fixture
def client(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PROOFLIX_TEST_SECRET", "hunter2")  # the server's environment never reaches a function
    ws = tmp_path / "ws"
    (ws / "pipelines").mkdir(parents=True)
    (ws / "functions").mkdir()
    (ws / "functions" / "risk.py").write_text(CODE)
    data = ws / "data" / "tenant1" / "silver"
    _write(data / "customers", pa.table({"customer_id": [1, 2], "full_name": ["Dana Cohen", "Avi Levi"],
                                          "city": ["Haifa", "Eilat"], "email": ["d@x.io", "a@x.io"]}))
    _write(data / "accounts", pa.table({"account_id": ["A1", "A2", "A3"], "owner_ref": [1, 1, 2],
                                         "status": ["active"] * 3, "balance": [100.0, 25000.0, 5000.0]}))
    settings = Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "catalog",
                        auth=True, database_url=f"sqlite:///{tmp_path / 'db.sqlite'}")
    with TestClient(create_app(settings)) as c:
        c.post("/api/auth/setup", json={"username": "boss", "password": GOOD})
        for name, tabs in (("dana", ["objects"]), ("olga", ["ontology", "objects"])):
            c.post("/api/users", json={"username": name, "password": GOOD, "tabs": tabs})
        assert c.post("/api/ontology/publish", json={"type": ACCOUNT}).status_code == 200
        assert c.post("/api/ontology/publish", json={"type": CUSTOMER}).status_code == 200
        c.ws = ws
        yield c


def _login(c, name):
    c.post("/api/auth/logout")
    assert c.post("/api/auth/login", json={"username": name, "password": GOOD}).status_code == 200


def test_parse_reads_settings_without_running():
    defs, problems = fx.parse("m", CODE)
    assert [d.name for d in defs] == ["big_accounts", "contact", "environment", "freeze_all", "olga_only", "bad_edit"]
    assert defs[3].params == {"status": "string"} and defs[3].allowed == ["role:user"]
    _, problems = fx.parse("m", 'from prooflix_functions import function\n@function(on="customer")\ndef f(o, objs): 1\n'
                                '@function(on="Customer", returns=len("x"))\ndef g(o, objs): 1\n'
                                '@function(on="Customer", kind="action", params={"x": "string"})\ndef h(o, objs, e): 1\n'
                                'def bad(:\n')
    assert any("line" in p for p in problems)
    _, problems = fx.parse("m", 'from prooflix_functions import function\n@function(on="customer")\ndef f(o, objs): 1\n'
                                '@function(on="Customer", returns=len("x"))\ndef g(o, objs): 1\n'
                                '@function(on="Customer", kind="action", params={"x": "string"})\ndef h(o, objs, e): 1\n')
    assert len(problems) == 3 and "object type" in problems[0] and "plain values" in problems[1]
    assert "aren't arguments" in problems[2]


def test_publish_flow_and_admin_only(client):
    c = client
    mods = c.get("/api/ontology/functions").json()
    assert mods["available"] and [(m["module"], m["state"], len(m["functions"])) for m in mods["modules"]] == [
        ("risk", "new", 6)]
    # unpublished code runs only as an admin's test, and changes nothing
    t = c.post("/api/ontology/functions/risk/test", json={"function": "big_accounts", "key": "1"}).json()
    assert t["value"] == 1 and "checking 1" in t["output"]
    t = c.post("/api/ontology/functions/risk/test", json={"function": "freeze_all", "key": "1"}).json()
    assert [e["key"] for e in t["edits"]] == ["A1", "A2"]
    assert c.get("/api/ontology/objects/Account/A1").json()["object"]["properties"]["status"] == "active"
    assert c.post("/api/ontology/objects/Customer/1/functions").json()["values"] == {}  # nothing published yet

    _login(c, "olga")  # the Object Model tab, not an admin
    assert c.post("/api/ontology/functions/risk/test", json={"function": "big_accounts", "key": "1"}).status_code == 403
    assert c.post("/api/ontology/functions/risk/publish").status_code == 403
    _login(c, "boss")
    assert c.post("/api/ontology/functions/risk/publish").json()["version"] == 1
    assert c.get("/api/ontology/functions").json()["modules"][0]["state"] == "published"

    # editing the file changes nothing until it's published again
    (c.ws / "functions" / "risk.py").write_text(CODE.replace("> 1000", "> 0"))
    assert c.get("/api/ontology/functions").json()["modules"][0]["state"] == "changed"
    assert c.post("/api/ontology/objects/Customer/1/functions").json()["values"]["big_accounts"]["value"] == 1
    assert c.delete("/api/ontology/functions/risk/publish").status_code == 200
    assert c.post("/api/ontology/objects/Customer/1/functions").json()["values"] == {}
    events = {e["event"] for e in c.get("/api/ontology/audit").json()}
    assert {"function_published", "function_unpublished"} <= events


def test_read_values_with_the_callers_access(client):
    c = client
    c.post("/api/ontology/functions/risk/publish")
    values = c.post("/api/ontology/objects/Customer/1/functions").json()["values"]
    assert values["big_accounts"]["value"] == 1 and values["contact"]["value"] == "d@x.io"  # an admin
    assert values["environment"]["value"] == []  # no secrets in the function's process
    _login(c, "dana")  # may not see sensitive values: neither may her functions
    values = c.post("/api/ontology/objects/Customer/1/functions").json()["values"]
    assert values["contact"]["value"] == ontology.MASK and values["big_accounts"]["value"] == 1
    listed = {f["name"]: f for f in c.get("/api/ontology/objects/functions?type=Customer").json()}
    assert listed["freeze_all"]["can_run"] and not listed["olga_only"]["can_run"] and listed["contact"]["can_run"]


def test_action_functions_preview_then_apply(client):
    c = client
    c.post("/api/ontology/functions/risk/publish")
    _login(c, "dana")
    url = "/api/ontology/objects/Customer/1/functions"
    blank = c.post(f"{url}/freeze_all", json={"params": {"status": ""}}).json()  # empty: the default applies
    assert {e["value"] for e in blank["edits"]} == {"frozen"}
    preview = c.post(f"{url}/freeze_all", json={"params": {"status": "frozen"}}).json()
    assert preview["applied"] is False and [e["key"] for e in preview["edits"]] == ["A1", "A2"]
    assert c.get("/api/ontology/objects/Account/A1").json()["object"]["properties"]["status"] == "active"
    done = c.post(f"{url}/freeze_all", json={"params": {"status": "frozen"}, "reason": "fraud", "apply": True}).json()
    assert done["applied"] and c.get("/api/ontology/objects/Account/A2").json()["object"]["properties"]["status"] == \
        "frozen"
    assert c.get("/api/ontology/objects/Account/A2/history").json()["runs"][0]["action"] == "fn:freeze_all"
    assert c.post(f"{url}/olga_only", json={}).status_code == 403
    assert c.post(f"{url}/freeze_all", json={"params": {"nope": 1}}).status_code == 422
    _login(c, "boss")
    r = c.post(f"{url}/bad_edit", json={})
    assert r.status_code == 422 and "no property nope" in r.json()["detail"]
    assert c.post(f"{url}/big_accounts", json={}).status_code == 422  # a read function isn't run this way


def test_runs_are_bounded(client, monkeypatch):
    c = client
    (c.ws / "functions" / "slow.py").write_text('from prooflix_functions import function\n'
                                                '@function(on="Customer")\ndef spin(c, o):\n    while True: pass\n')
    monkeypatch.setattr(fx, "TIME_LIMIT", 2)
    r = c.post("/api/ontology/functions/slow/test", json={"function": "spin", "key": "1"}).json()
    assert "longer than 2 s" in r["error"]


def test_ai_assist_calls_read_functions_masked(client, monkeypatch):
    c = client
    c.post("/api/ontology/functions/risk/publish")
    fake = FakeClaude([
        ("tool_use", [_use("t1", "list_object_types"), _use("t2", "call_function", type="Customer", key="1",
                                                             function="contact"),
                      _use("t3", "call_function", type="Customer", key="1", function="big_accounts"),
                      _use("t4", "call_function", type="Customer", key="1", function="freeze_all")]),
        ("end_turn", [{"text": "ok"}]),
    ])
    monkeypatch.setattr(object_assist, "_client", lambda s: fake)
    c.post("/api/ontology/objects/assist", json={"question": "risk?"})
    results = {r["tool_use_id"]: r for r in fake.requests[1]["messages"][-1]["content"]}
    customer = next(t for t in json.loads(results["t1"]["content"])["types"] if t["type"] == "Customer")
    assert {f["name"] for f in customer["functions"]} == {"big_accounts", "contact", "environment"}
    assert json.loads(results["t2"]["content"])["value"] == ontology.MASK  # even for an admin
    assert json.loads(results["t3"]["content"])["value"] == 1
    assert results["t4"]["is_error"]  # action functions aren't AI tools


def test_edit_modules_in_the_gui(client):
    c = client
    tpl = c.get("/api/ontology/functions-template?type=Customer").json()["code"]
    assert fx.parse("m", tpl) == (fx.parse("m", tpl)[0], []) and 'on="Customer"' in tpl
    saved = c.put("/api/ontology/functions/notes", json={"code": tpl, "base": None}).json()
    assert saved["problems"] == [] and [f["name"] for f in saved["functions"]] == ["customer_summary"]
    assert (c.ws / "functions" / "notes.py").read_text() == tpl
    assert c.put("/api/ontology/functions/notes", json={"code": tpl, "base": None}).status_code == 409  # exists
    t = c.post("/api/ontology/functions/notes/test", json={"function": "customer_summary", "key": "1"}).json()
    assert t["value"] == "Dana Cohen (1)"

    got = c.get("/api/ontology/functions/notes").json()
    assert got["sha"] == saved["sha"]
    broken = c.put("/api/ontology/functions/notes", json={"code": tpl + "\ndef oops(:\n", "base": got["sha"]}).json()
    assert broken["problems"] and "line" in broken["problems"][0]  # saved, with its problems shown
    stale = c.put("/api/ontology/functions/notes", json={"code": tpl, "base": got["sha"]})
    assert stale.status_code == 409 and "changed since" in stale.json()["detail"]

    for bad in ("Notes", "../x", "a-b"):
        assert c.put(f"/api/ontology/functions/{bad}", json={"code": "", "base": None}).status_code in (404, 405, 422)
    assert c.put("/api/ontology/functions/big", json={"code": "#" * (fx.MAX_CODE + 1), "base": None}).status_code \
        == 422
    (c.ws / "functions" / "linked.py").symlink_to(c.ws / "functions" / "risk.py")
    assert c.put("/api/ontology/functions/linked", json={"code": "", "base": fx.sha(CODE)}).status_code == 422

    _login(c, "olga")  # the Object Model tab, not an admin
    assert c.put("/api/ontology/functions/notes", json={"code": tpl, "base": broken["sha"]}).status_code == 403
    assert c.delete(f"/api/ontology/functions/notes?base={broken['sha']}").status_code == 403
    _login(c, "boss")

    c.post("/api/ontology/functions/risk/publish")
    assert c.delete(f"/api/ontology/functions/risk?base={fx.sha(CODE)}").status_code == 409  # published
    # with unpublish: still the code seen, else nothing changes; then it stops running and the file goes
    assert c.delete("/api/ontology/functions/risk?base=nope&unpublish=true").status_code == 409
    assert "risk" in {m["module"] for m in c.get("/api/ontology/functions").json()["modules"] if m["published"]}
    assert c.delete("/api/ontology/functions/notes?base=nope").status_code == 409
    assert c.delete(f"/api/ontology/functions/notes?base={broken['sha']}").json()["deleted"]
    assert not (c.ws / "functions" / "notes.py").exists()
    assert c.delete(f"/api/ontology/functions/risk?base={fx.sha(CODE)}&unpublish=true").json()["deleted"]
    assert not (c.ws / "functions" / "risk.py").exists()
    assert "risk" not in {m["module"] for m in c.get("/api/ontology/functions").json()["modules"]}
    events = [e["event"] for e in c.get("/api/ontology/audit").json()]
    assert events.count("function_saved") == 2 and events.count("function_deleted") == 2
    assert "function_unpublished" in events


def test_new_module_creates_the_folder(tmp_path):
    fx.save_module(tmp_path, "first", "x = 1\n", None)
    assert (tmp_path / "functions" / "first.py").read_text() == "x = 1\n"
    with pytest.raises(fx.ModuleConflict):
        fx.delete_module(tmp_path, "first", "other")


def test_a_studio_button_runs_an_action_function(client):
    c = client
    assert c.post("/api/ontology/functions/risk/publish").status_code == 200
    assert c.post("/api/users", json={"username": "ann", "password": GOOD, "tabs": ["apps"]}).status_code < 300
    _login(c, "ann")  # the Studio tab only
    assert "freeze_all" in {f["name"] for f in c.get("/api/ontology/apps/functions?type=Customer").json()}
    run = {"type": "Customer", "key": "1", "name": "freeze_all", "params": {"status": "frozen"}, "reason": "x"}
    r = c.post("/api/ontology/apps/function", json={**run, "apply": False})
    assert r.status_code == 200 and [e["key"] for e in r.json()["edits"]] == ["A1", "A2"], r.text
    assert c.post("/api/ontology/apps/object", json={"type": "Account", "key": "A1"}
                  ).json()["object"]["properties"]["status"] == "active"
    assert c.post("/api/ontology/apps/function", json={**run, "apply": True}).json()["applied"]
    assert c.post("/api/ontology/apps/object", json={"type": "Account", "key": "A1"}
                  ).json()["object"]["properties"]["status"] == "frozen"
    assert c.post("/api/ontology/apps/function", json={**run, "name": "olga_only", "apply": True}).status_code == 403
