"""Apps on the object model: saved, shared, and run with the viewer's own access (the Apps tab)."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from prooflix import object_apps, ontology
from prooflix.config import Settings
from prooflix.main import create_app
from tests.test_object_sets import ACCOUNT, CUSTOMER, GOOD, SHARED, _login, ws  # noqa: F401  (ws is a fixture)

TABLE = {"id": "accounts", "kind": "table", "title": "Accounts", "layout": {"x": 0, "y": 2, "w": 12, "h": 8},
         "set": {"type": "Customer", "steps": [{"link": "accounts"}]}, "columns": ["balance"], "sort": "balance",
         "desc": True}
FILTER = {"id": "city", "kind": "filter", "title": "City", "layout": {"x": 0, "y": 0, "w": 3, "h": 2},
          "type": "Customer", "property": "city", "control": "select", "targets": ["accounts"]}
APP = {"widgets": [FILTER, TABLE, {"id": "note", "kind": "text", "text": "Big accounts first"}]}


@pytest.fixture
def client(tmp_path: Path, ws: Path):  # noqa: F811
    settings = Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "catalog",
                        auth=True, database_url=f"sqlite:///{tmp_path / 'db.sqlite'}")
    with TestClient(create_app(settings)) as c:
        c.post("/api/auth/setup", json={"username": "boss", "password": GOOD})
        for name, tabs in (("ann", ["apps"]), ("bob", ["apps"]), ("dana", ["objects"])):
            c.post("/api/users", json={"username": name, "password": GOOD, "tabs": tabs})
        assert c.post("/api/ontology/publish", json={"type": ACCOUNT}).status_code == 200
        customer = copy.deepcopy(CUSTOMER)
        customer["links"].append(SHARED)
        assert c.post("/api/ontology/publish", json={"type": customer}).status_code == 200
        yield c


def test_app_definitions_are_checked():
    assert len(object_apps.AppDef.model_validate(APP).widgets) == 3
    with pytest.raises(ValueError, match="unique"):
        object_apps.AppDef.model_validate({"widgets": [TABLE, TABLE]})
    with pytest.raises(ValueError, match="isn't a table"):
        object_apps.AppDef.model_validate({"widgets": [FILTER]})
    with pytest.raises(ValueError, match="12 columns"):
        object_apps.AppDef.model_validate({"widgets": [TABLE | {"layout": {"x": 8, "w": 6}}]})
    with pytest.raises(ValueError):
        object_apps.AppDef.model_validate({"widgets": [{"id": "x", "kind": "script", "code": "rm -rf /"}]})


def test_apps_run_with_the_viewers_access(client):
    c = client
    _login(c, "ann")  # only the Apps tab: the app routes are hers, the Objects tab's aren't
    assert c.post("/api/ontology/sets/run", json={"set": {"type": "Customer"}}).status_code == 403
    types = {t["api_name"] for t in c.get("/api/ontology/apps/types").json()}
    assert types == {"Customer", "Account"}

    # a table with the filter in it, sorted by balance, biggest first
    s = {"type": "Customer", "filters": [{"property": "city", "op": "in", "value": ["Haifa"]}],
         "steps": [{"link": "accounts"}]}
    r = c.post("/api/ontology/apps/run", json={"set": s, "sort": "balance", "desc": True}).json()
    assert [o["pk"] for o in r["objects"]] == ["A2", "A1", "A3"] and r["total"] == 3 and not r["more"]
    page = c.post("/api/ontology/apps/run", json={"set": s, "sort": "balance", "limit": 2, "offset": 2}).json()
    assert [o["pk"] for o in page["objects"]] == ["A2"] and page["total"] == 3
    assert c.post("/api/ontology/apps/run", json={"set": s, "sort": "nope"}).status_code == 422

    # a list filter's choices
    values = c.post("/api/ontology/apps/values", json={"type": "Customer", "property": "city"}).json()
    assert values == {"values": [{"value": "Eilat", "count": 1}, {"value": "Haifa", "count": 2}], "more": False}

    # sensitive stays sensitive: masked in tables, not sortable, not a filter's list
    customers = c.post("/api/ontology/apps/run", json={"set": {"type": "Customer"}}).json()["objects"]
    assert {o["properties"]["email"] for o in customers} == {ontology.MASK}
    assert c.post("/api/ontology/apps/run", json={"set": {"type": "Customer"}, "sort": "email"}).status_code == 422
    assert c.post("/api/ontology/apps/values", json={"type": "Customer", "property": "email"}).status_code == 422


def test_apps_are_private_or_shared(client):
    c = client
    _login(c, "ann")
    mine = c.post("/api/ontology/apps", json={"name": "Mine", "app": APP}).json()
    shared = c.post("/api/ontology/apps", json={"name": "Team", "shared": True, "app": APP}).json()
    assert mine["app"]["widgets"][1]["sort"] == "balance"
    assert c.post("/api/ontology/apps", json={"name": "Bad", "app": {"widgets": [FILTER]}}).status_code == 422
    assert {x["name"] for x in c.get("/api/ontology/apps").json()["apps"]} == {"Mine", "Team"}

    _login(c, "bob")
    assert [x["name"] for x in c.get("/api/ontology/apps").json()["apps"]] == ["Team"]
    assert c.get(f"/api/ontology/apps/{shared['id']}").json()["name"] == "Team"
    assert c.get(f"/api/ontology/apps/{mine['id']}").status_code == 404  # private: not even seen
    assert c.put(f"/api/ontology/apps/{shared['id']}", json={"name": "x", "app": APP}).status_code == 403
    assert c.delete(f"/api/ontology/apps/{shared['id']}").status_code == 403

    _login(c, "dana")  # no Apps tab
    assert c.get("/api/ontology/apps").status_code == 403

    _login(c, "boss")
    renamed = c.put(f"/api/ontology/apps/{shared['id']}", json={"name": "Team app", "shared": True, "app": APP})
    assert renamed.json()["name"] == "Team app" and renamed.json()["owner"] == "ann"
    assert c.delete(f"/api/ontology/apps/{mine['id']}").status_code == 204
    events = [x["event"] for x in c.get("/api/ontology/audit").json()]
    assert events.count("app_saved") == 3 and events.count("app_deleted") == 1
