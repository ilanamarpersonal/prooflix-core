"""Metrics: named business measures on an object type, checked in the wizard and used by Studio and AI Assist."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from prooflix import object_apps, ontology
from prooflix.config import Settings
from prooflix.main import create_app
from tests.test_object_sets import ACCOUNT, CUSTOMER, GOOD, _login, ws  # noqa: F401  (ws is a fixture)

METRICS = [
    {"api_name": "accounts", "label": "Accounts"},
    {"api_name": "total_balance", "label": "Total balance", "agg": "sum", "property": "balance",
     "format": "currency", "unit": "ILS"},
    {"api_name": "big", "label": "Big accounts", "filters": [{"property": "balance", "op": "gte", "value": 1000}]},
    {"api_name": "big_share", "label": "Big share", "agg": "ratio", "numerator": "big", "denominator": "accounts",
     "format": "percent", "decimals": 1},
    {"api_name": "owners", "agg": "count_distinct", "property": "owner_id"},
]
ACCOUNTS = {"type": "Customer", "steps": [{"link": "accounts"}]}


@pytest.fixture
def client(tmp_path: Path, ws: Path):  # noqa: F811
    settings = Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "catalog",
                        auth=True, database_url=f"sqlite:///{tmp_path / 'db.sqlite'}")
    with TestClient(create_app(settings)) as c:
        c.post("/api/auth/setup", json={"username": "boss", "password": GOOD})
        c.post("/api/users", json={"username": "ann", "password": GOOD, "tabs": ["apps"]})
        assert c.post("/api/ontology/publish", json={"type": ACCOUNT | {"metrics": METRICS}}).status_code == 200
        assert c.post("/api/ontology/publish", json={"type": CUSTOMER}).status_code == 200
        yield c


def _type(**extra) -> dict:
    return copy.deepcopy(ACCOUNT) | extra


def test_what_a_metric_may_be():
    t = ontology.ObjectType.model_validate(_type(metrics=METRICS))
    assert [m.api_name for m in t.metrics] == ["accounts", "total_balance", "big", "big_share", "owners"]
    assert t.metrics[0].property is None  # a count measures no property
    bad = [
        ([METRICS[0], METRICS[0]], "two metrics have the same name"),
        ([{"api_name": "s", "agg": "sum"}], "sum needs a property"),
        ([{"api_name": "s", "agg": "sum", "property": "nope"}], "'nope' isn't one of the properties"),
        ([{"api_name": "c", "filters": [{"property": "nope", "op": "eq", "value": 1}]}], "'nope' isn't one"),
        ([{"api_name": "r", "agg": "ratio", "numerator": "x", "denominator": "y"}], "numerator must be another"),
        ([METRICS[0], {"api_name": "r", "agg": "ratio", "numerator": "accounts", "denominator": "r"}],
         "denominator can't be a ratio"),
        ([METRICS[0], {"api_name": "r", "agg": "ratio", "numerator": "accounts", "denominator": "accounts",
                       "property": "balance"}], "a ratio has no property"),
        ([{"api_name": "c", "numerator": "accounts"}], "only a ratio"),
    ]
    for metrics, message in bad:
        with pytest.raises(ValueError, match=message):
            ontology.ObjectType.model_validate(_type(metrics=metrics))
    # sensitive properties are never measured or filtered on
    customer = copy.deepcopy(CUSTOMER)
    with pytest.raises(ValueError, match="email is sensitive"):
        ontology.ObjectType.model_validate(customer | {"metrics": [{"api_name": "m", "agg": "count_distinct",
                                                                     "property": "email"}]})
    assert ontology.show_metric(t.metrics[3], 0.125) == "12.5%"
    assert ontology.show_metric(t.metrics[1], 1234.6) == "1,235 ILS"
    assert ontology.show_metric(t.metrics[0], None).startswith("no value")


def test_the_wizard_shows_each_metrics_value(client):
    c = client
    checks = {x["name"]: x for x in c.post("/api/ontology/check", json={
        "type": _type(metrics=METRICS), "steps": ["metrics"]}).json()["checks"]}
    assert checks["Metric Big share"]["detail"] == "over every Account: 50.0%"
    assert checks["Metric Total balance"]["detail"] == "over every Account: 115,150 ILS"
    assert checks["Metric owners"]["detail"] == "over every Account: 3"
    # the average of text has no value: shown, so the builder sees it before publishing
    text = _type(metrics=[{"api_name": "avg_status", "agg": "avg", "property": "status"}])
    r = c.post("/api/ontology/check", json={"type": text, "steps": ["metrics"]}).json()
    shown = {x["name"]: x["detail"] for x in r["checks"]}
    assert shown["Metric avg_status"] == "over every Account: no value (no objects, or no numbers to measure)"
    # one that isn't valid isn't published
    assert c.post("/api/ontology/publish", json={"type": _type(metrics=[{"api_name": "s", "agg": "sum"}])}
                  ).status_code == 422


def test_studio_measures_with_a_metric(client):
    c = client
    _login(c, "ann")  # the Studio tab only: metrics run with her access, like any number or chart
    types = {t["api_name"]: t for t in c.get("/api/ontology/apps/types").json()}
    assert [m["api_name"] for m in types["Account"]["metrics"]][:2] == ["accounts", "total_balance"]

    total = c.post("/api/ontology/apps/aggregate", json={"set": ACCOUNTS, "measure": "total_balance"}).json()
    assert total["rows"] == [{"group": "All", "value": 115150.0}] and total["unit"] == "ILS"
    assert total["shown"] == {"label": "Total balance", "format": "currency", "decimals": 0}
    share = c.post("/api/ontology/apps/aggregate", json={"set": ACCOUNTS, "measure": "big_share"}).json()
    assert share["rows"] == [{"group": "All", "value": 0.5}] and share["shown"]["format"] == "percent"

    # per group: the filter of a metric applies inside each group (Haifa: 1 big account of 3, Eilat: 1 of 1)
    by_city = c.post("/api/ontology/apps/aggregate", json={"set": ACCOUNTS, "measure": "big_share",
                                                            "group_by": "Customer.city", "order": "label"}).json()
    assert by_city["rows"] == [{"group": "Eilat", "value": 1.0}, {"group": "Haifa", "value": 0.333333}]
    big = c.post("/api/ontology/apps/aggregate", json={"set": ACCOUNTS, "measure": "big",
                                                        "group_by": "Customer.city", "order": "label"}).json()
    assert big["rows"] == [{"group": "Eilat", "value": 1.0}, {"group": "Haifa", "value": 1.0}]
    # the app's filters narrow a metric like any measure
    haifa = ACCOUNTS | {"filters": [{"property": "city", "op": "in", "value": ["Haifa"]}]}
    owners = c.post("/api/ontology/apps/aggregate", json={"set": haifa, "measure": "owners"}).json()
    assert owners["rows"] == [{"group": "All", "value": 2.0}]

    # a metric of another type, or none: refused
    assert c.post("/api/ontology/apps/aggregate", json={"set": ACCOUNTS, "measure": "nope"}).status_code == 422
    assert c.post("/api/ontology/apps/aggregate", json={"set": {"type": "Customer"},
                                                        "measure": "total_balance"}).status_code == 422

    # an app's number or chart names a metric in place of metric and property
    widget = {"id": "share", "kind": "metric", "set": ACCOUNTS, "measure": "big_share", "metric": "sum"}
    assert object_apps.AppDef.model_validate({"widgets": [widget]}).widgets[0].measure == "big_share"


def test_run_one_metric_as_it_is_being_edited(client):
    c = client
    # the wizard's Run: one metric's value now, from the definition being edited (not yet saved)
    edited = copy.deepcopy(METRICS)
    edited[2]["filters"][0]["value"] = 999_999
    r = c.post("/api/ontology/metrics/run", json={"type": _type(metrics=edited), "metric": "big"})
    assert r.status_code == 200, r.text
    assert r.json()["value"] == 0 and r.json()["shown"] == "0" and r.json()["seconds"] >= 0
    r = c.post("/api/ontology/metrics/run", json={"type": _type(metrics=METRICS), "metric": "total_balance"})
    assert r.json()["shown"] == "115,150 ILS"
    r = c.post("/api/ontology/metrics/run", json={"type": _type(metrics=METRICS), "metric": "nope"})
    assert r.status_code == 404
    bad = _type(metrics=[{"api_name": "s", "agg": "sum"}])
    assert c.post("/api/ontology/metrics/run", json={"type": bad, "metric": "s"}).status_code == 422
    # it is the Object Model's: a user without that tab can't run one
    _login(c, "ann")
    r = c.post("/api/ontology/metrics/run", json={"type": _type(metrics=METRICS), "metric": "big"})
    assert r.status_code == 403
