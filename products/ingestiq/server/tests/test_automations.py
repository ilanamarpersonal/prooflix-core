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
    # its checks a page at a time, newest first, with how many there are
    page = c.get(f"/api/ontology/automations/{freeze}/runs?offset=1&limit=2").json()
    assert c.get(f"/api/ontology/automations/{freeze}").json()["run_count"] == 4
    assert page["total"] == 4 and [r["id"] for r in page["runs"]] == [r["id"] for r in runs[1:3]]
    assert c.get(f"/api/ontology/automations/{freeze}/runs?limit=101").status_code == 422

    # its checks can be deleted: some (it carries on), or all (its next check starts again: a baseline)
    url = f"/api/ontology/automations/{freeze}"
    assert c.post(f"{url}/runs/delete", json={}).status_code == 422
    assert c.post(f"{url}/runs/delete", json={"ids": [runs[1]["id"]]}).json() == {"deleted": 1}
    assert [r["id"] for r in c.get(f"{url}/runs").json()["runs"]] == [runs[0]["id"]] + [r["id"] for r in runs[2:]]
    assert c.post(f"{url}/runs/delete", json={"all": True}).json() == {"deleted": 3}
    assert c.get(url).json()["run_count"] == 0
    assert _check(c, freeze)["state"] == "baseline"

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
    assert c.get(f"/api/ontology/automations/{mine}/runs").status_code == 404
    assert c.post(f"/api/ontology/automations/{mine}/runs/delete", json={"all": True}).status_code == 404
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


def test_an_insight_digest_tells_what_stands_out(client, monkeypatch):  # noqa: F811
    """A digest measures metrics in total and per segment, compares with the last one, and sends what stands out
    (with AI Assist's summary for a type open to it: only the aggregates go to Claude)."""
    from prooflix import object_assist
    from tests.test_functions import ACCOUNT

    c = client
    _login(c, "boss")
    got = c.get("/api/ontology/types/Account").json()
    t = {**got["type"], "ai": True, "metrics": [
        {"api_name": "total_balance", "label": "Total balance", "agg": "sum", "property": "balance", "unit": "ILS"},
        {"api_name": "avg_balance", "label": "Average balance", "agg": "avg", "property": "balance"}]}
    assert c.post("/api/ontology/publish", json={"type": t, "modified": got["modified"]}).status_code == 200
    assert ACCOUNT["api_name"] == "Account"
    sent = []
    c.app.state.alerts.sender = lambda ch, ev: sent.append(ev)
    c.app.state.alert_store.save_channel("ops", "webhook", "Ops", {"url": "https://example.invalid/hook"})
    told = []
    monkeypatch.setattr(object_assist, "write_digest",
                        lambda s, name, dg: told.append(dg) or "Owner 1's balance doubled.")

    def make(**digest):
        body = {"name": "Daily balances", "enabled": False, "automation": {
            "trigger": {"kind": "digest", "set": {"type": "Account"}, "schedule": "0 7 * * *",
                        "digest": {"measures": ["", "total_balance"], "segment_by": "owner_id", **digest}},
            "notify": {"channels": ["ops"], "severity": "info"}}}
        return c.post("/api/ontology/automations", json=body)

    # what a digest may be
    assert make(measures=["nope"]).status_code == 422
    assert make(segment_by="nope").status_code == 422
    r = c.post("/api/ontology/automations", json={"name": "x", "enabled": False, "automation": {
        "trigger": {"kind": "digest", "set": {"type": "Account"}, "digest": {"measures": [""]}},
        "notify": {}, "action": {"name": "freeze", "values": {"status": "frozen"}}}})
    assert r.status_code == 422 and "runs no action" in r.text
    r = make()
    assert r.status_code == 201, r.text
    aid = r.json()["id"]

    # the first digest: today's values, always sent
    first = _check(c, aid)
    assert first["state"] == "done" and first["members"] == 3 and "First digest" in first["detail"]
    dg = first["digest"]
    assert dg["values"]["total_balance"]["shown"] == "30,100 ILS" and dg["findings"] == [] and dg["sent"]
    assert dg["values"]["objects"]["segments"] == {"1": 2.0, "2": 1.0}
    assert dg["summary"] == "Owner 1's balance doubled." and told[0]["members"] == 3
    event = c.app.state.alert_store.history()[0]
    assert event["line"].startswith("Daily balances: First digest") and event["fields"]["Summary"]
    assert "Total balance: 30,100 ILS" in event["fields"]["Now"]

    # owner 1's balance doubles: the total and that segment stand out, with the objects behind each
    _accounts(c, [100.0, 50000.0, 5000.0])
    second = _check(c, aid)["digest"]
    texts = [f["text"] for f in second["findings"]]
    assert "Total balance up: 30,100 ILS → 55,100 ILS (+83%)" in texts
    assert "Total balance up in owner id 1: 25,100 ILS → 50,100 ILS (+100%)" in texts
    seg = next(f for f in second["findings"] if f["segment"] == "1")
    assert seg["set"] == {"type": "Account", "steps": [],
                          "filters": [{"property": "owner_id", "op": "in", "value": ["1"]}]}
    assert second["headline"] == "2 things stand out" and second["previous"] == dg["at"]
    assert c.app.state.alert_store.history()[0]["fields"]["Stands out"].startswith("• Total balance up")

    # nothing moved: nothing sent
    before = len(c.app.state.alert_store.history())
    quiet = _check(c, aid)
    assert quiet["digest"]["headline"] == "Nothing stands out" and not quiet["digest"]["sent"]
    assert len(c.app.state.alert_store.history()) == before

    # the checks keep each digest; a new threshold keeps the history, new measures start over
    runs = c.get(f"/api/ontology/automations/{aid}").json()["runs"]
    assert [bool(x["digest"]) for x in runs] == [True, True, True]
    body = c.get(f"/api/ontology/automations/{aid}").json()
    d = body["automation"]
    d["trigger"]["digest"]["threshold"] = 50
    assert c.put(f"/api/ontology/automations/{aid}", json={"name": body["name"], "enabled": False,
                                                           "automation": d}).status_code == 200
    assert "First digest" not in _check(c, aid)["detail"]
    d["trigger"]["digest"]["measures"] = ["avg_balance"]
    assert c.put(f"/api/ontology/automations/{aid}", json={"name": body["name"], "enabled": False,
                                                           "automation": d}).status_code == 200
    assert "First digest" in _check(c, aid)["detail"]


def test_a_digest_finds_outlier_segments():
    """An average far from the other segments' stands out without any history."""
    from prooflix import ontology

    t = ontology.ObjectType.model_validate({
        "api_name": "Account", "source": {"table": "t.s.a"}, "primary_key": "id", "title": "id",
        "properties": [{"api_name": "id", "column": "id"}, {"api_name": "branch", "column": "branch"},
                       {"api_name": "balance", "column": "balance"}],
        "metrics": [{"api_name": "avg_balance", "label": "Average balance", "agg": "avg", "property": "balance"}]})
    rows = {"total": [("All", None, 100.0, 1)],
            "seg": [(b, None, v, 6) for b, v in (("A", 100.0), ("B", 101.0), ("C", 99.0), ("D", 100.0),
                                                  ("E", 102.0), ("F", 300.0))]}

    class Engine:
        def query(self, sql):
            if "groups_total" not in sql:  # how many objects
                return ["n"], [(6,)]
            return ["g", "s", "v", "n"], rows["total" if "'All'" in sql else "seg"]

    from prooflix.object_sets import ObjectSet, compile as compile_set

    s = ObjectSet.model_validate({"type": "Account"})
    stages = compile_set(s, {"Account": t}, None)
    dg = oa.digest(Engine(), s, stages, [t], oa.Digest(measures=["avg_balance"], segment_by="branch"), None)
    assert [(f["kind"], f["segment"]) for f in dg["findings"]] == [("outlier", "F")]
    assert "far above the others" in dg["findings"][0]["text"]


def test_activity_lists_what_every_kind_of_guard_did(client):  # noqa: F811
    """Actions (done or failed), objects that entered a guard that only notifies, and digests: your own guards', an
    admin's all; kept after the checks or the guard are deleted."""
    c = client
    url = "/api/ontology/automations/activity"
    c.app.state.alert_store.save_channel("ops", "webhook", "Ops", {"url": "https://example.invalid/hook"})
    c.app.state.alerts.sender = lambda ch, ev: None
    _login(c, "olga")
    freeze = _make(c, "Freeze big", BIG, action={"kind": "action", "name": "freeze", "values": {"status": "frozen"},
                                                 "reason": "Too big"}, notify={"channels": ["ops"]})
    watch = _make(c, "Frozen", FROZEN, notify={})
    r = c.post("/api/ontology/automations", json={"name": "Daily", "enabled": False, "automation": {
        "trigger": {"kind": "digest", "set": {"type": "Account"}, "digest": {"measures": [""]}}, "notify": {}}})
    daily = r.json()["id"]
    assert _check(c, freeze)["state"] == _check(c, watch)["state"] == "baseline"
    empty = c.get(url).json()
    assert empty["activity"] == [] and empty["total"] == 0 and len(empty["guards"]) == 3

    _accounts(c, [2000.0, 25000.0, 5000.0])  # A1 enters
    assert _check(c, freeze)["acted"] == 1
    assert _check(c, watch)["entered"] == 1
    totals = {a["id"]: (a["acted_total"], a["last"] and a["last"]["acted"])
              for a in c.get("/api/ontology/automations").json()["automations"]}
    assert totals == {freeze: (1, 1), watch: (0, 0), daily: (0, None)}
    assert _check(c, freeze)["entered"] == 0  # the latest check acted on none; the total stays
    again = next(a for a in c.get("/api/ontology/automations").json()["automations"] if a["id"] == freeze)
    assert again["acted_total"] == 1 and again["last"]["acted"] == 0
    assert _check(c, daily)["digest"]["sent"]
    assert not _check(c, daily)["digest"]["sent"]  # nothing new: not sent, not listed
    got = c.get(url).json()
    assert [(a["kind"], a["state"], a["name"], a["key"]) for a in got["activity"]] == [
        ("digest", "done", "Daily", None), ("entered", "done", "Frozen", "A1"), ("action", "done", "Freeze big", "A1")]
    acted = got["activity"][2]
    assert acted["type"] == "Account" and acted["title"] == "A1" and acted["detail"]["values"] == {"status": "frozen"}
    assert acted["detail"]["reason"] == "Too big" and acted["detail"]["notified"] is True
    assert "First digest" in got["activity"][0]["detail"]["headline"] and got["types"] == ["Account"]

    # filters and pages
    def keys(q):
        x = c.get(f"{url}?{q}")
        assert x.status_code == 200, x.text
        return x.json()["total"], [a["automation"] for a in x.json()["activity"]]

    assert keys(f"guard={watch}") == (1, [watch]) and keys("kind=digest") == (1, [daily])
    assert keys("state=failed") == (0, []) and keys("type=Nope") == (0, [])
    assert keys("offset=1&limit=1") == (3, [watch])
    assert keys("since=2000-01-01T00:00:00Z")[0] == 3 and keys("until=2000-01-01T02:00:00%2B02:00")[0] == 0
    for bad in ("kind=nope", "limit=101", "since=yesterday"):
        assert c.get(f"{url}?{bad}").status_code == 422

    # deleting its checks, or the guard, keeps what it did
    assert c.post(f"/api/ontology/automations/{freeze}/runs/delete", json={"all": True}).status_code == 200
    assert c.delete(f"/api/ontology/automations/{freeze}").status_code == 204
    gone = c.get(f"{url}?guard={freeze}").json()
    assert gone["total"] == 1 and gone["activity"][0]["deleted"] and gone["activity"][0]["name"] == "Freeze big"
    assert {"id": freeze, "name": "Freeze big", "deleted": True} in gone["guards"]
    every, kept = c.get(url).json(), c.get(f"{url}?deleted=false").json()  # left out when asked, never erased
    assert freeze in {a["automation"] for a in every["activity"]} and kept["total"] == every["total"] - 1
    assert freeze not in {a["automation"] for a in kept["activity"]}
    assert keys(f"deleted=false&guard={freeze}") == (0, []) and keys(f"deleted=false&guard={watch}") == (1, [watch])

    # others see theirs only; an admin sees all; without the tab, nothing
    _login(c, "boss")
    boss = _make(c, "Boss", BIG, notify={})
    assert _check(c, boss)["state"] == "baseline"
    _accounts(c, [10.0, 25000.0, 5000.0])
    _check(c, boss)
    _accounts(c, [2000.0, 25000.0, 5000.0])
    assert _check(c, boss)["entered"] == 1
    assert c.get(url).json()["total"] == 4
    _login(c, "olga")
    mine = c.get(url).json()
    assert mine["total"] == 3 and boss not in [g["id"] for g in mine["guards"]]
    assert c.get(f"{url}?guard={boss}").json()["total"] == 0
    _login(c, "dana")
    assert c.get(url).status_code == 403


def test_activity_of_action_functions_and_failures(client, monkeypatch):  # noqa: F811
    from prooflix.ontology_store import OntologyStore, StoreError

    c = client
    c.app.state.alerts.sender = lambda ch, ev: None
    url = "/api/ontology/automations/activity"
    assert c.post("/api/ontology/functions/risk/publish").status_code == 200
    cust = {"type": "Customer", "filters": [{"property": "city", "op": "eq", "value": "Tel Aviv"}]}
    aid = _make(c, "Freeze movers", cust, action={"kind": "function", "name": "freeze_all",
                                                  "values": {"status": "frozen"}})
    big = _make(c, "Freeze big", BIG, action={"kind": "action", "name": "freeze", "values": {"status": "frozen"}})
    note = _make(c, "Tell me", BIG, notify={})
    for a in (aid, big, note):
        assert _check(c, a)["state"] == "baseline"
    data = c.ws / "data" / "tenant1" / "silver" / "customers"
    pq.write_table(pa.table({"customer_id": [1, 2], "full_name": ["Dana Cohen", "Avi Levi"],
                             "city": ["Haifa", "Tel Aviv"], "email": ["d@x.io", "a@x.io"]}), data / "part-0.parquet")
    assert _check(c, aid)["acted"] == 1
    row = c.get(url).json()["activity"][0]
    assert row["type"] == "Customer" and row["key"] == "2" and row["detail"]["change_count"] == 1
    assert row["detail"]["changes"] == [{"type": "Account", "key": "A3", "property": "status", "value": "frozen"}]

    # an action that fails, and a notification that does, say so on the object
    _accounts(c, [2000.0, 25000.0, 5000.0])

    def down(*a, **k):
        raise StoreError("the database is down")

    with monkeypatch.context() as m:
        m.setattr(OntologyStore, "apply_edit", down)
        failed = _check(c, big)
    assert failed["state"] == "failed" and failed["acted"] == 0 and failed["errors"] == 1
    row = c.get(f"{url}?state=failed").json()["activity"][0]
    assert row["kind"] == "action" and row["key"] == "A1" and row["detail"]["error"] == "the database is down"
    listed = {a["id"]: a["acted_total"] for a in c.get("/api/ontology/automations").json()["automations"]}
    assert listed == {aid: 1, big: 0, note: 0}  # a failed one isn't counted

    def broken(*a, **k):
        raise RuntimeError("no channel answers")

    with monkeypatch.context() as m:
        m.setattr(oa, "_notify", broken)
        assert _check(c, note)["errors"] == 1
    row = c.get(f"{url}?guard={note}").json()["activity"][0]
    assert row["state"] == "failed" and "no channel answers" in row["detail"]["error"]


def test_more_objects_than_a_check_acts_on_are_counted(client, monkeypatch):  # noqa: F811
    c = client
    c.app.state.alerts.sender = lambda ch, ev: None
    monkeypatch.setattr(oa, "MAX_ACT", 1)
    _accounts(c, [1.0, 1.0, 1.0])
    aid = _make(c, "Freeze big", BIG, action={"kind": "action", "name": "freeze", "values": {"status": "frozen"}})
    assert _check(c, aid)["state"] == "baseline"
    _accounts(c, [2000.0, 3000.0, 4000.0])
    assert _check(c, aid)["acted"] == 1
    rows = c.get("/api/ontology/automations/activity").json()["activity"]
    assert [(r["kind"], r["key"]) for r in rows] == [("entered", None), ("action", "A1")]
    assert rows[0]["detail"] == {"count": 2, "more": True}


def test_activity_starts_with_what_the_audit_log_has(tmp_path):
    """Before guards recorded their activity, their effects were only in the audit log: they are brought over once."""
    from prooflix.ontology_store import OntologyStore

    url = f"sqlite:{tmp_path / 'om.db'}"
    old = OntologyStore(url)
    aid = old.save_automation("ws", None, "Big", "", "olga", True, {})
    old.audit("ws", "olga", "action", "Account", "A1", {"action": "freeze", "reason": "r", "automation": aid,
                                                        "values": {"status": "frozen"}})
    old.audit("ws", "olga", "action", "Account", "A2", {"action": "freeze", "reason": 'by hand "automation": 1'})
    old.audit("ws", "olga", "automation_fired", "Account", None, {"automation": aid, "name": "Big", "entered": 1,
                                                                   "acted": 1, "errors": 0})
    old.audit("ws", "olga", "automation_fired", "Account", None, {"automation": 9, "name": "Gone", "digest": True,
                                                                   "findings": 2})
    for _ in range(2):  # opened again: not brought over twice
        rows, total = OntologyStore(url).automation_activity("ws")
        assert total == 2
        assert [(r["kind"], r["name"], r["key"]) for r in rows] == [("digest", "Gone", None), ("action", "Big", "A1")]
        assert rows[0]["detail"]["headline"] == "2 things stood out"


def _guard(c, trigger: dict, **effects) -> int:
    r = c.post("/api/ontology/automations", json={"name": trigger["kind"], "enabled": False,
                                                  "automation": {"trigger": trigger, **effects}})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_objects_leaving_a_set_and_changing(client):  # noqa: F811
    c = client
    leaves = _guard(c, {"kind": "leaves_set", "set": BIG}, notify={},
                    action={"name": "freeze", "values": {"status": "frozen"}})
    changes = _guard(c, {"kind": "changes", "set": {"type": "Account"}, "watch": ["status", "balance"]},
                     action={"name": "freeze", "values": {"status": "active"}})
    assert _check(c, leaves)["state"] == _check(c, changes)["state"] == "baseline"
    _accounts(c, [100.0, 10.0, 5000.0])
    left = _check(c, leaves)  # A2 left, and is frozen
    assert left["entered"] == left["acted"] == 1 and left["objects"] == [{"key": "A2", "title": "A2"}]
    event = c.app.state.alert_store.history()[0]
    assert event["fields"]["Left"].startswith("1 ") and "left the set" in event["line"]

    changed = _check(c, changes)
    assert changed["entered"] == changed["acted"] == 1
    row = c.get("/api/ontology/automations/activity", params={"guard": changes}).json()["activity"][0]
    assert row["kind"] == "action" and row["detail"]["changed"] == [
        {"property": "status", "before": "active", "after": "frozen"},
        {"property": "balance", "before": "25000.0", "after": "10.0"}]
    assert _check(c, changes)["entered"] == 0  # its own action doesn't fire it again

    store = oa.store_for(c.app.state.settings)
    store.apply_edit(str(c.ws.resolve()), "Account", "A3", "x", {"$object": "deleted"}, "", "boss")
    gone = _check(c, leaves)  # a deleted object leaves; there is nothing to act on
    assert gone["entered"] == 1 and gone["acted"] == 0 and gone["errors"] == 0
    row = c.get("/api/ontology/automations/activity", params={"kind": "left"}).json()["activity"][0]
    assert row["key"] == "A3" and row["detail"]["gone"]


def test_a_number_crossing_a_line(client):  # noqa: F811
    c = client
    aid = _guard(c, {"kind": "threshold", "set": BIG, "threshold": {"op": "gte", "value": 3}}, notify={})
    first = _check(c, aid)
    assert first["state"] == "baseline" and first["threshold"]["value"] == 2
    _accounts(c, [2000.0, 25000.0, 5000.0])
    assert _check(c, aid)["entered"] == 1
    assert c.app.state.alert_store.history()[0]["fields"]["Crossed"].endswith("at least 3")
    assert _check(c, aid)["entered"] == 0  # still past it
    _accounts(c, [2.0, 25000.0, 5000.0])
    assert _check(c, aid)["entered"] == 0  # back
    _accounts(c, [2000.0, 25000.0, 5000.0])
    assert _check(c, aid)["entered"] == 1
    assert c.get("/api/ontology/automations/activity", params={"kind": "threshold"}).json()["total"] == 2


def test_what_the_new_triggers_may_be(client):  # noqa: F811
    c = client
    for trigger, effects in (
        ({"kind": "changes", "set": BIG}, {"notify": {}}),  # nothing to watch
        ({"kind": "changes", "set": BIG, "watch": ["nope"]}, {"notify": {}}),
        ({"kind": "changes", "set": {"type": "Customer"}, "watch": ["email"]}, {"notify": {}}),  # sensitive
        ({"kind": "threshold", "set": BIG}, {"notify": {}}),
        ({"kind": "threshold", "set": BIG, "threshold": {"value": 1, "measure": "nope"}}, {"notify": {}}),
        ({"kind": "threshold", "set": BIG, "threshold": {"value": 1}}, {"action": {"name": "freeze"}}),
        ({"kind": "enters_set", "set": BIG, "watch": ["status"]}, {"notify": {}}),
    ):
        r = c.post("/api/ontology/automations", json={"name": "x", "enabled": False,
                                                      "automation": {"trigger": trigger, **effects}})
        assert r.status_code == 422, (trigger, r.text)


def _run_current(c, aid: int) -> dict:
    store = oa.store_for(c.app.state.settings)
    return oa.check(c.app, store.get_automation(str(c.ws.resolve()), aid), "boss", current=True)


def test_run_on_the_objects_in_the_set_now(client, monkeypatch):  # noqa: F811
    c = client
    sent = []
    c.app.state.alerts.sender = lambda ch, ev: sent.append(ev)
    _login(c, "olga")
    _accounts(c, [2000.0, 25000.0, 5000.0])
    freeze = {"name": "freeze", "values": {"status": "frozen"}}
    aid = _guard(c, {"kind": "changes", "set": BIG, "watch": ["status", "balance"]}, action=freeze, notify={})
    url = f"/api/ontology/automations/{aid}"
    assert _check(c, aid)["state"] == "baseline"
    plan = c.get(f"{url}/current").json()
    assert plan["members"] == plan["todo"] == 3 and plan["keys"] == ["A1", "A2", "A3"]
    assert plan["kind"] == "edit" and plan["values"] == {"status": "frozen"} and plan["type"] == "Account"

    # at most MAX_ACT at a time: running it again does the rest, then there is nothing left
    _accounts(c, [2000.0, 25000.0, 6000.0])  # A3 changes before the next check: it must still fire
    with monkeypatch.context() as m:
        m.setattr(oa, "MAX_ACT", 2)
        ran = _run_current(c, aid)
    assert ran["state"] == "done" and ran["acted"] == 2 and ran["entered"] == 0 and "1 more to do" in ran["detail"]
    assert c.get("/api/ontology/objects/Account/A1").json()["object"]["properties"]["status"] == "frozen"
    assert c.get(f"{url}/current").json()["keys"] == ["A3"]
    assert not c.app.state.alert_store.history() and not sent  # no notification
    rows = c.get("/api/ontology/automations/activity").json()["activity"]
    assert [(r["kind"], r["state"], r["key"]) for r in rows] == [("action", "done", "A2"), ("action", "done", "A1")]
    assert all(r["detail"]["current"] for r in rows)
    history = c.get("/api/ontology/objects/Account/A1/history").json()["runs"]
    assert history[0]["by"] == "olga" and history[0]["reason"].startswith("Entity Guard")

    # what it did doesn't fire the guard; what changed otherwise since its last check does
    fired = _check(c, aid)
    assert fired["entered"] == 1 and fired["objects"] == [{"key": "A3", "title": "A3"}]
    again = _run_current(c, aid)
    assert again["state"] == "done" and again["acted"] == 0 and "3 had the values already" in again["detail"]

    # what was confirmed must still be so; one at a time
    assert c.post(f"{url}/current", json={"todo": 3}).status_code == 409
    assert c.post(f"{url}/current", json={"todo": 0}).status_code == 422
    _login(c, "boss")
    events = [e for e in c.get("/api/ontology/audit").json() if e["event"] == "automation_fired"]
    assert any(e["detail"].get("trigger") == "current" and e["detail"]["by"] == "boss" for e in events)


def test_run_on_current_objects_of_a_guard_never_checked(client):  # noqa: F811
    c = client
    aid = _make(c, "Freeze big", BIG, action={"name": "freeze", "values": {"status": "frozen"}})
    url = f"/api/ontology/automations/{aid}"
    n = c.get(f"{url}/current").json()["todo"]
    assert n == 2 and c.post(f"{url}/current", json={"todo": n}).json() == {"queued": True}
    for _ in range(100):
        if not c.app.state.automations.queued:
            break
        time.sleep(0.05)
    last = c.get(url).json()["last"]
    assert last["acted"] == 2 and last["state"] == "done" and last["members"] == 2
    assert _check(c, aid)["entered"] == 0  # those there then haven't entered since

    c.app.state.automations.queued.add((str(c.ws.resolve()), aid))
    _accounts(c, [2000.0, 25000.0, 5000.0])
    assert c.post(f"{url}/current", json={"todo": 1}).status_code == 409  # being checked
    c.app.state.automations.queued.clear()


def test_run_on_current_objects_needs_an_action_and_the_guard(client):  # noqa: F811
    c = client
    act = {"name": "freeze", "values": {"status": "frozen"}}
    note = _make(c, "Tell me", BIG, notify={})
    leaves = _guard(c, {"kind": "leaves_set", "set": BIG}, action=act)
    for aid in (note, leaves):
        assert c.get(f"/api/ontology/automations/{aid}/current").status_code == 422
        assert c.post(f"/api/ontology/automations/{aid}/current", json={"todo": 1}).status_code == 422
    _login(c, "boss")
    mine = _make(c, "Boss", BIG, action=act)
    _login(c, "olga")
    assert c.get(f"/api/ontology/automations/{mine}/current").status_code == 404
    assert c.post(f"/api/ontology/automations/{mine}/current", json={"todo": 2}).status_code == 404
