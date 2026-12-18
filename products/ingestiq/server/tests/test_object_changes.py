"""What actions change is seen by every read; creating, deleting, restoring and linking objects; Studio's buttons."""

from __future__ import annotations

import copy

import pytest

from prooflix import object_apps, ontology
from tests.test_object_sets import ACCOUNT, CUSTOMER, SHARED, _login, client, ws  # noqa: F401  (fixtures)

EVERYONE = {"allowed": ["role:user"], "require_reason": False}
ACTIONS = [
    {"api_name": "freeze", "parameters": [{"property": "status"}], **EVERYONE},
    {"api_name": "move", "parameters": [{"property": "owner_id"}], **EVERYONE},
    {"api_name": "open_account", "kind": "create", **EVERYONE,
     "parameters": [{"property": "account_id", "required": False}, {"property": "owner_id"},
                    {"property": "balance", "required": False}]},
    {"api_name": "close", "kind": "delete", "allowed": ["user:olga"]},
]


@pytest.fixture
def c(client):  # noqa: F811
    assert client.post("/api/users", json={"username": "ann", "password": "Correct-horse-9", "tabs": ["apps"]})
    modified = client.get("/api/ontology/types/Account").json()["modified"]
    r = client.post("/api/ontology/publish", json={"type": {**ACCOUNT, "actions": ACTIONS}, "modified": modified})
    assert r.status_code == 200, r.text
    customer = copy.deepcopy(CUSTOMER)
    customer["links"].append(SHARED)
    customer["actions"] = [{"api_name": "pair", "kind": "link", "link": "shares_device", **EVERYONE},
                           {"api_name": "unpair", "kind": "unlink", "link": "shares_device", **EVERYONE}]
    modified = client.get("/api/ontology/types/Customer").json()["modified"]
    r = client.post("/api/ontology/publish", json={"type": customer, "modified": modified})
    assert r.status_code == 200, r.text
    _login(client, "olga")
    return client


def _run(c, set_):
    r = c.post("/api/ontology/sets/run", json={"set": set_})
    assert r.status_code == 200, r.text
    return [o["pk"] for o in r.json()["objects"]], r.json()


def _act(c, key, action, **body):
    return c.post(f"/api/ontology/objects/Account/{key}/actions/{action}", json=body)


def test_action_rules():
    def account(**a):
        return ontology.parse({**ACCOUNT, "actions": [{"api_name": "x", **a}]})

    for bad, why in (({}, "at least one property"), ({"kind": "delete", "parameters": [{"property": "status"}]}, "sets no"),
                     ({"parameters": [{"property": "account_id"}]}, "primary key"),
                     ({"kind": "link", "link": "nope"}, "one of the type's links"),
                     ({"kind": "delete", "link": "owner"}, "only link and unlink")):
        with pytest.raises(ValueError, match=why):
            account(**bad)
    with pytest.raises(ValueError, match="edits the property"):
        ontology.parse({**CUSTOMER, "actions": [{"api_name": "x", "kind": "link", "link": "accounts"}]})


def test_filters_numbers_and_links_see_edits(c):
    frozen = {"type": "Account", "filters": [{"property": "status", "op": "eq", "value": "frozen"}]}
    assert _run(c, frozen)[0] == []
    assert _act(c, "A2", "freeze", values={"status": "frozen"}).status_code == 200
    keys, body = _run(c, frozen)
    assert keys == ["A2"] and "prooflix_" not in body["sql"]  # the SQL shown names only tables
    # a link on a property follows the edit
    assert _act(c, "A2", "move", values={"owner_id": "3"}).status_code == 200
    noa = {"type": "Customer", "filters": [{"property": "customer_id", "op": "eq", "value": 3}],
           "steps": [{"link": "accounts"}]}
    assert sorted(_run(c, noa)[0]) == ["A2", "A4"]
    links = c.get("/api/ontology/objects/Customer/3").json()["links"]
    assert next(k for k in links if k["name"] == "accounts")["count"] == 2
    _login(c, "boss")
    total = c.post("/api/ontology/apps/aggregate", json={"set": noa, "metric": "sum", "property": "balance"}).json()
    assert total["rows"][0]["value"] == 115000


def test_create_delete_and_restore(c):
    url = "/api/ontology/objects/Account"
    made = c.post(f"{url}/create", json={"action": "open_account", "values": {"owner_id": "3", "balance": "70"}})
    assert made.status_code == 201, made.text
    key = made.json()["object"]["pk"]
    assert len(key) == 12 and made.json()["object"]["properties"]["balance"] == 70  # the column's type
    named = {"account_id": "N1", "owner_id": "3"}
    assert c.post(f"{url}/create", json={"action": "open_account", "values": named}).json()["object"]["pk"] == "N1"
    assert c.post(f"{url}/create", json={"action": "open_account", "values": named}).status_code == 409
    assert c.post(f"{url}/create", json={"action": "open_account", "values": {**named, "account_id": "A1"}}
                  ).status_code == 409
    assert c.post(f"{url}/create", json={"action": "freeze", "values": {"status": "x"}}).status_code == 422
    assert _act(c, "A1", "open_account", values=named).status_code == 422
    everything = _run(c, {"type": "Account"})[0]
    assert sorted(everything) == sorted(["A1", "A2", "A3", "A4", "N1", key])
    assert c.get("/api/ontology/objects/search", params={"q": "N1"}).json()["groups"]
    assert _act(c, "N1", "freeze", values={"status": "frozen"}).json()["object"]["properties"]["status"] == "frozen"

    assert _act(c, "A1", "close").status_code == 422  # it asks for a reason
    assert _act(c, "A1", "close", reason="closed").json() == {"object": None}
    assert _act(c, "N1", "close", reason="closed").status_code == 200
    gone = c.get(f"{url}/A1")
    assert gone.status_code == 410 and "deleted by olga" in gone.json()["detail"]
    assert gone.headers["cache-control"] == "no-store"  # a browser would go on saying so after a restore
    assert c.get(f"{url}/nope").status_code == 404
    assert _act(c, "A1", "freeze", values={"status": "x"}).status_code == 404
    assert sorted(_run(c, {"type": "Account"})[0]) == sorted(["A2", "A3", "A4", key])
    assert c.post(f"{url}/create", json={"action": "open_account", "values": named}).status_code == 409  # not reused
    assert [r["event"] for r in c.get(f"{url}/N1/history").json()["runs"]] == ["deleted", None, "created"]

    _login(c, "dana")  # may not delete, so may not restore
    assert _act(c, "A2", "close", reason="x").status_code == 403
    assert c.post(f"{url}/N1/restore", json={}).status_code == 403
    _login(c, "olga")
    for k in ("A1", "N1"):
        assert c.post(f"{url}/{k}/restore", json={"reason": "a mistake"}).status_code == 200
        assert c.post(f"{url}/{k}/restore", json={}).status_code == 409
    assert c.get(f"{url}/N1").json()["object"]["properties"]["status"] == "frozen"


def test_a_created_object_gives_way_to_its_row(c, ws):  # noqa: F811
    import pyarrow as pa
    import pyarrow.parquet as pq

    c.post("/api/ontology/objects/Account/create", json={"action": "open_account", "values": {
        "account_id": "N1", "owner_id": "3", "balance": 5}})
    pq.write_table(pa.table({"account_id": ["A1", "N1"], "owner_ref": [1, 3], "status": ["active", "new"],
                             "balance": [1.0, 5.0]}), ws / "data/tenant1/silver/accounts/part-0.parquet")
    assert _run(c, {"type": "Account"})[0] == ["A1", "N1"]
    assert c.get("/api/ontology/objects/Account/N1").json()["object"]["properties"]["status"] == "new"


def test_a_number_key_must_be_given(c):
    customer = {**CUSTOMER, "actions": [{"api_name": "add", "kind": "create", "parameters": [{"property": "city"}]}]}
    checks = c.post("/api/ontology/check", json={"type": customer, "steps": ["actions"]}).json()
    assert not checks["ok"] and any("add it to the action's parameters" in x["detail"] for x in checks["checks"])


def test_link_and_unlink(c):
    def shared(key, link="shares_device"):
        r = c.get(f"/api/ontology/objects/Customer/{key}/links/{link}")
        return sorted(o["pk"] for o in r.json()["objects"])

    def act(key, action, to):
        return c.post(f"/api/ontology/objects/Customer/{key}/actions/{action}", json={"values": {"to": to}}).status_code

    assert shared(1) == ["2"]
    assert act(1, "pair", "3") == 200 and act(1, "unpair", "2") == 200
    assert shared(1) == ["3"] and sorted(shared(3, "shared_with")) == ["1", "2"]
    around = {"type": "Customer", "filters": [{"property": "customer_id", "op": "eq", "value": 1}],
              "steps": [{"link": "shares_device"}]}
    assert _run(c, around)[0] == ["3"]
    assert act(1, "pair", "99") == 404 and act(1, "pair", "") == 422
    run = c.get("/api/ontology/objects/Customer/1/history").json()["runs"][0]
    assert run["links"] == [{"link": "shares_device", "to": "2", "linked": False}] and run["values"] == {}


def test_ai_proposes_only_edits(c):
    from types import SimpleNamespace

    from prooflix.api import ontology as objects_api
    from prooflix.api.deps import CatalogPaths
    from prooflix.object_assist import ToolError

    modified = c.get("/api/ontology/types/Account").json()["modified"]
    _login(c, "boss")
    assert c.post("/api/ontology/publish", json={"type": {**ACCOUNT, "ai": True, "actions": ACTIONS},
                                                 "modified": modified}).status_code == 200
    request = SimpleNamespace(app=c.app, state=SimpleNamespace(user=c.app.state.users.get("olga")))
    s = c.app.state.settings
    engine = objects_api._Engine(CatalogPaths(s.workspace, s.catalog_dir))
    _, tools = objects_api.object_tools(request, engine)
    assert [a["name"] for a in tools["list_object_types"]({})["types"][0]["actions"]] == ["freeze", "move"]
    with pytest.raises(ToolError, match="can't be proposed"):
        tools["propose_action"]({"type": "Account", "key": "A1", "action": "close", "reason": "x"})
    engine.close()


def test_studio_runs_actions_with_the_viewers_access(c):
    table = {"id": "t", "kind": "table", "set": {"type": "Account"}, "actions": ["freeze", "fn:x"], "details": True}
    assert object_apps.AppDef.model_validate({"widgets": [table]}).widgets[0].details
    with pytest.raises(ValueError, match="one button"):
        object_apps.AppDef.model_validate({"widgets": [{**table, "actions": ["freeze", "freeze"]}]})

    _login(c, "ann")  # the Studio tab only
    base = "/api/ontology/apps"
    assert _act(c, "A1", "freeze", values={"status": "frozen"}).status_code == 403
    one = {"type": "Account", "key": "A1"}
    r = c.post(f"{base}/action", json={**one, "action": "freeze", "values": {"status": "frozen"}})
    assert r.status_code == 200 and r.json()["object"]["properties"]["status"] == "frozen"
    assert c.post(f"{base}/action", json={**one, "action": "close", "reason": "x"}).status_code == 403
    assert c.post(f"{base}/restore", json=one).status_code == 403
    new = c.post(f"{base}/action", json={"type": "Account", "action": "open_account", "values": {"owner_id": "1"}})
    assert new.status_code == 200 and new.json()["object"]["pk"]
    detail = c.post(f"{base}/object", json=one).json()
    assert detail["object"]["pk"] == "A1" and [k["name"] for k in detail["links"]] == ["owner"]
    owner = c.post(f"{base}/linked", json={**one, "link": "owner"}).json()["objects"][0]
    assert owner["pk"] == "1" and owner["properties"]["email"] == ontology.MASK
    assert c.post(f"{base}/history", json=one).json()["runs"][0]["by"] == "ann"
    assert c.get(f"{base}/functions", params={"type": "Account"}).json() == []
    assert c.post(f"{base}/function", json={**one, "name": "nope"}).status_code == 404
    _login(c, "dana")  # no Studio tab
    assert c.post(f"{base}/action", json={**one, "action": "freeze", "values": {"status": "x"}}).status_code == 403
