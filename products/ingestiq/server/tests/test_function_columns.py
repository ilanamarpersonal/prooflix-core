"""Read functions as columns (computed for the page, with the viewer's access) and scheduled read functions
(computed for every object, stored, sortable in Studio tables)."""

from __future__ import annotations

import time

import pytest

from prooflix import object_functions as fx, ontology
from tests.test_functions import _login, client  # noqa: F401  (client is a fixture)

SCHEDULED = '''
from prooflix_functions import function

@function(on="Customer", returns="number", label="Total balance", schedule="0 2 * * *")
def balance_total(customer, objects):
    return sum(a.balance or 0 for a in objects.links(customer, "accounts"))

@function(on="Customer", returns="string", schedule="30 1 * * *")
def masked_contact(customer, objects):
    return customer.email
'''


def _publish(c, module: str) -> None:
    assert c.post(f"/api/ontology/functions/{module}/publish").status_code == 200, module


def _wait_done(c, name: str) -> dict:
    for _ in range(100):
        mods = c.get("/api/ontology/functions").json()["modules"]
        state = next((m["schedules"][name] for m in mods if name in m.get("schedules", {})), None)
        if state and not state["running"] and state["last"] and state["last"]["state"] != "running":
            return state
        time.sleep(0.1)
    raise AssertionError(f"{name} didn't finish")


def test_a_schedule_is_only_for_read_functions_that_give_a_column():
    head = "from prooflix_functions import function\n"
    defs, problems = fx.parse("m", SCHEDULED)
    assert not problems and defs[0].schedule == "0 2 * * *" and defs[0].public()["schedule"] == "0 2 * * *"
    for bad, why in (('@function(on="Customer", returns="json", schedule="0 2 * * *")\ndef f(o, objs): 1\n', "only read"),
                     ('@function(on="Customer", kind="action", schedule="0 2 * * *")\ndef f(o, objs, e): 1\n',
                      "only read"),
                     ('@function(on="Customer", returns="number", schedule="every day")\ndef f(o, objs): 1\n',
                      "schedule")):
        _, problems = fx.parse("m", head + bad)
        assert len(problems) == 1 and why in problems[0], problems


def test_functions_as_columns_and_scheduled_values(client):  # noqa: F811
    c = client  # boss, an admin
    (c.ws / "functions" / "scores.py").write_text(SCHEDULED)
    _publish(c, "risk")
    _publish(c, "scores")  # its scheduled functions run as soon as they are published

    state = _wait_done(c, "balance_total")
    assert state["schedule"] == "0 2 * * *" and state["next"]
    assert state["last"]["state"] == "done", state["last"]["detail"]
    assert state["last"]["objects"] == 2 and state["last"]["errors"] == 0

    # the column choices: read functions that give a number, text or yes/no (not json)
    names = {f["name"] for f in c.get("/api/ontology/objects/column-functions?type=Customer").json()}
    assert names == {"big_accounts", "contact", "balance_total", "masked_contact"}

    # live ones run for the objects asked for; scheduled ones come from the stored values
    body = {"type": "Customer", "keys": ["1", "2"], "functions": ["big_accounts", "balance_total"]}
    r = c.post("/api/ontology/objects/function-values", json=body).json()
    assert r["values"] == {"1": {"big_accounts": 1, "balance_total": 25100.0},
                           "2": {"big_accounts": 1, "balance_total": 5000.0}}
    assert r["stored"] == ["balance_total"] and r["errors"] == {}

    # a stored value was computed with sensitive values masked, so it never carries one; a live one follows
    # the viewer's access (an admin sees the email)
    both = {"type": "Customer", "keys": ["1"], "functions": ["contact", "masked_contact"]}
    assert c.post("/api/ontology/objects/function-values", json=both).json()["values"]["1"] == {
        "contact": "d@x.io", "masked_contact": ontology.MASK}
    _login(c, "dana")  # the Objects tab, no sensitive access
    seen = c.post("/api/ontology/objects/function-values", json=both).json()["values"]["1"]
    assert seen == {"contact": ontology.MASK, "masked_contact": ontology.MASK}
    assert c.post("/api/ontology/objects/function-values", json={**both, "functions": ["environment"]}).status_code == 422
    assert c.post("/api/ontology/functions/balance_total/run").status_code == 403  # admins only
    assert c.post("/api/ontology/apps/function-values", json=both).status_code == 403  # no Studio tab

    # Studio tables: function columns in the definition, sorted by a scheduled function's stored values
    _login(c, "boss")
    accounts = {"type": "Customer"}
    for desc, order in ((True, ["1", "2"]), (False, ["2", "1"])):
        r = c.post("/api/ontology/apps/run", json={"set": accounts, "sort": "fn:balance_total", "desc": desc})
        assert [o["pk"] for o in r.json()["objects"]] == order and r.json()["total"] == 2
    assert c.post("/api/ontology/apps/run", json={"set": accounts, "sort": "fn:big_accounts"}).status_code == 422
    table = {"id": "t", "kind": "table", "set": accounts, "columns": ["city", "fn:balance_total"], "sort": "fn:balance_total"}
    assert c.post("/api/ontology/apps", json={"name": "Scores", "app": {"widgets": [table]}}).status_code == 201
    assert c.post("/api/ontology/apps/function-values", json=body).json()["values"]["2"]["balance_total"] == 5000.0

    # run now: queued once; unpublishing drops the stored values with the function
    assert c.post("/api/ontology/functions/balance_total/run").json() == {"queued": True}
    _wait_done(c, "balance_total")
    assert c.delete("/api/ontology/functions/scores/publish").status_code == 200
    assert c.post("/api/ontology/objects/function-values", json=body).status_code == 422
    events = [x["event"] for x in c.get("/api/ontology/audit").json()]
    assert "function_run" in events


def test_a_scheduled_run_refuses_a_type_too_big(client, monkeypatch):  # noqa: F811
    from prooflix import function_schedule

    monkeypatch.setattr(function_schedule, "MAX_OBJECTS", 1)
    c = client
    (c.ws / "functions" / "scores.py").write_text(SCHEDULED)
    _publish(c, "scores")
    last = _wait_done(c, "balance_total")["last"]
    assert last["state"] == "failed" and "at most 1" in last["detail"]


@pytest.mark.parametrize("last, due", [(None, True), ({"started": "2000-01-01T00:00:00+00:00"}, True)])
def test_next_run(last, due):
    from datetime import datetime, timezone

    from prooflix import function_schedule

    f = fx.parse("m", SCHEDULED)[0][0]
    nxt = function_schedule.next_run(f, last)
    assert (nxt <= datetime.now(timezone.utc)) is due
