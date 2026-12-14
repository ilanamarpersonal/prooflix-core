"""Automations: objects that enter a set notify channels and get an action, run as the automation's owner."""

from __future__ import annotations

import time

import pyarrow as pa
import pyarrow.parquet as pq

from prooflix import object_automations as oa
from tests.test_functions import _login, client  # noqa: F401  (client is a fixture)

BIG = {"type": "Account", "filters": [{"property": "balance", "op": "gt", "value": 1000}]}
FROZEN = {"type": "Account", "filters": [{"property": "status", "op": "eq", "value": "frozen"}]}


def _accounts(c, balances: list[float]) -> None:
    folder = c.ws / "data" / "tenant1" / "silver" / "accounts"
    pq.write_table(pa.table({"account_id": ["A1", "A2", "A3"], "owner_ref": [1, 1, 2], "status": ["active"] * 3,
                             "balance": balances}), folder / "part-0.parquet")


def _check(c, aid: int) -> dict:
    a = c.app.state.automations  # nothing queued in these tests: they are created disabled
    assert not a.queued
    store = oa.store_for(c.app.state.settings)
    return oa.check(c.app, store.get_automation(str(c.ws.resolve()), aid))


def _make(c, name, set_, **effects) -> int:
    body = {"name": name, "enabled": False, "automation": {"trigger": {"kind": "enters_set", "set": set_}, **effects}}
    r = c.post("/api/ontology/automations", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_objects_entering_a_set_notify_and_get_an_action(client):  # noqa: F811
    c = client
    sent = []
    c.app.state.alert_store.save_channel("ops", "webhook", "Ops", {"url": "https://example.invalid/hook"})
    c.app.state.alerts.sender = lambda ch, ev: sent.append(ev)

    _login(c, "olga")  # the Object Model tab, a user (the freeze action allows role:user)
    freeze = _make(c, "Freeze big accounts", BIG, action={"kind": "action", "name": "freeze",
                                                          "values": {"status": "frozen"}},
                   notify={"channels": ["ops"], "severity": "critical", "message": "Check these"})
    watch = _make(c, "Frozen accounts", FROZEN, notify={})
    listed = c.get("/api/ontology/automations").json()
    assert [a["name"] for a in listed["automations"]] == ["Freeze big accounts", "Frozen accounts"]
    assert listed["channels"] == [{"id": "ops", "name": "Ops", "kind": "webhook"}]

    # the first check only notes what is in the set already
    first = _check(c, freeze)
    assert first["state"] == "baseline" and first["members"] == 2 and not sent
    assert _check(c, watch)["state"] == "baseline"
    assert _check(c, freeze) == {**_check(c, freeze), "state": "done", "entered": 0}

    # a pipeline changes the table: A1 enters, is frozen as olga, and the channel hears of it
    _accounts(c, [2000.0, 25000.0, 5000.0])
    fired = _check(c, freeze)
    assert fired["state"] == "done" and fired["entered"] == 1 and fired["acted"] == 1
    assert fired["objects"] == [{"key": "A1", "title": "A1"}]
    a1 = c.get("/api/ontology/objects/Account/A1").json()["object"]
    assert a1["properties"]["status"] == "frozen"
    history = c.get("/api/ontology/objects/Account/A1/history").json()["runs"]
    assert history[0]["by"] == "olga" and history[0]["reason"] == "Entity Guard “Freeze big accounts”"
    event = c.app.state.alert_store.history()[0]
    assert event["source"] == "automation" and event["severity"] == "critical" and event["rule"] == "Freeze big accounts"
    assert event["fields"]["Objects"] == "A1" and event["fields"]["Message"] == "Check these"
    assert event["fields"]["Action"] == "applied to 1"
    time.sleep(0.3)
    assert sent and sent[0]["rule"] == "Freeze big accounts"

    # the action's edit makes A1 enter "frozen accounts", whose table still says active
    entered = _check(c, watch)
    assert entered["entered"] == 1 and entered["objects"][0]["key"] == "A1" and entered["acted"] == 0

    runs = c.get(f"/api/ontology/automations/{freeze}").json()["runs"]
    assert [r["state"] for r in runs] == ["done", "done", "done", "baseline"]

    # a changed set starts again from what is in it now
    body = c.get(f"/api/ontology/automations/{freeze}").json()
    d = body["automation"]
    d["trigger"]["set"] = {**BIG, "filters": [{"property": "balance", "op": "gt", "value": 3000}]}
    assert c.put(f"/api/ontology/automations/{freeze}", json={"name": body["name"], "enabled": False,
                                                              "automation": d}).status_code == 200
    assert _check(c, freeze)["state"] == "baseline"

    # someone else's automations: not listed, not reachable; admins see all
    _login(c, "boss")
    assert len(c.get("/api/ontology/automations").json()["automations"]) == 2
    mine = _make(c, "Boss watch", FROZEN, notify={})
    _login(c, "olga")
    assert c.get(f"/api/ontology/automations/{mine}").status_code == 404
    assert c.delete(f"/api/ontology/automations/{mine}").status_code == 404
    _login(c, "dana")  # the Objects tab only
    assert c.get("/api/ontology/automations").status_code == 403

    # it runs with its owner's access now: a disabled owner stops it
    _login(c, "boss")
    assert c.put("/api/users/olga", json={"disabled": True}).status_code == 200
    stopped = _check(c, freeze)
    assert stopped["state"] == "failed" and "olga is no longer a user" in stopped["detail"]

    assert c.delete(f"/api/ontology/automations/{freeze}").status_code == 204
    events = [e["event"] for e in c.get("/api/ontology/audit").json()]
    assert {"automation_saved", "automation_fired", "automation_deleted"} <= set(events)


def test_what_an_automation_may_be(client):  # noqa: F811
    c = client
    assert c.post("/api/ontology/functions/risk/publish").status_code == 200
    base = {"name": "x", "enabled": False}
    trig = {"trigger": {"set": BIG}}
    cases = [
        ({"trigger": {"set": BIG}}, 422),  # no effect
        ({"trigger": {"set": BIG, "schedule": "every hour"}, "notify": {}}, 422),
        ({"trigger": {"set": {"type": "Nope"}}, "notify": {}}, 422),
        ({**trig, "action": {"name": "nope"}}, 404),
        ({**trig, "action": {"name": "freeze", "values": {"status": "melted"}}}, 422),
        ({**trig, "action": {"kind": "function", "name": "freeze_all"}}, 422),  # on Customer, not Account
        ({**trig, "notify": {"channels": ["nope"]}}, 422),
    ]
    for d, code in cases:
        r = c.post("/api/ontology/automations", json={**base, "automation": d})
        assert r.status_code == code, (d, r.text)

    # an action function on the set's type, as its owner
    cust = {"type": "Customer", "filters": [{"property": "city", "op": "eq", "value": "Tel Aviv"}]}
    aid = _make(c, "Freeze movers", cust, action={"kind": "function", "name": "freeze_all",
                                                  "values": {"status": "frozen"}})
    assert _check(c, aid)["state"] == "baseline"
    data = c.ws / "data" / "tenant1" / "silver" / "customers"
    pq.write_table(pa.table({"customer_id": [1, 2], "full_name": ["Dana Cohen", "Avi Levi"],
                             "city": ["Haifa", "Tel Aviv"], "email": ["d@x.io", "a@x.io"]}), data / "part-0.parquet")
    fired = _check(c, aid)
    assert fired["entered"] == 1 and fired["acted"] == 1, fired
    assert c.get("/api/ontology/objects/Account/A3").json()["object"]["properties"]["status"] == "frozen"


def test_a_new_enabled_automation_is_checked_at_once(client):  # noqa: F811
    c = client
    r = c.post("/api/ontology/automations", json={"name": "Now", "automation": {"trigger": {"set": BIG},
                                                                                 "notify": {}}})
    aid = r.json()["id"]
    for _ in range(100):
        a = c.get(f"/api/ontology/automations/{aid}").json()
        if a["last"] and a["last"]["state"] != "running" and not a["running"]:
            break
        time.sleep(0.05)
    assert a["last"]["state"] == "baseline" and a["next"]
    assert c.post(f"/api/ontology/automations/{aid}/check").json() == {"queued": True}
