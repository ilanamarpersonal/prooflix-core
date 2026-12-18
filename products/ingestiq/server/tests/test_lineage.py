"""Lineage: which pipelines, tables, object types, guards and apps depend on each other."""

from __future__ import annotations

from tests.test_object_sets import _login, client, ws  # noqa: F401  (fixtures)

GOLD = """
name: Gold
parameters: {tenant_id: tenant1, src: silver.accounts}
tasks:
  - {key: shared_device, type: python, entrypoint: "gold.build:run", parameters: {tenant_id: "${params.tenant_id}", source_table: "${params.src}"}}
"""
SILVER = """
name: Silver
parameters: {tenant_id: tenant1}
tasks:
  - {key: conform, type: python, entrypoint: "silver.conform:run", parameters: {tables: [customers, nothing]}}
  - {key: exact, type: shell, command: "true", reads: [raw.files], writes: ["${params.tenant_id}.silver.accounts"]}
"""
INGEST = """
tasks:
  - key: ingest
    type: python
    entrypoint: prooflix.tasks.jdbc_ingest:run
    parameters: {connection: bank, tables: [{source: core.customers, target: customers}]}
  - {key: then, type: pipeline, pipeline: silver}
"""


def test_lineage_from_source_to_app(client, ws):  # noqa: F811
    import shutil

    c = client
    for name, text in (("gold", GOLD), ("silver", SILVER), ("bank", INGEST)):
        (ws / "pipelines" / f"{name}.yaml").write_text(text)
    shutil.copytree(ws / "data/tenant1/silver/customers", ws / "data/tenant1/bronze/customers")
    _login(c, "olga")
    guard = {"name": "g", "enabled": False, "automation": {"trigger": {"set": {"type": "Customer", "steps": [
        {"link": "accounts"}]}}, "notify": {}}}
    gid = c.post("/api/ontology/automations", json=guard).json()["id"]
    _login(c, "boss")
    app = {"widgets": [{"id": "t", "kind": "table", "set": {"type": "Account"}}]}
    mine = c.post("/api/ontology/apps", json={"name": "mine", "app": app}).json()["id"]

    g = c.get("/api/ontology/lineage").json()
    how = {(e["from"], e["to"]): e["how"] for e in g["edges"]}
    assert how[("source:bank/core.customers", "pipeline:bank")] == "known"
    assert how[("pipeline:bank", "table:tenant1.bronze.customers")] == "known"
    assert how[("table:tenant1.bronze.customers", "pipeline:silver")] == "inferred"
    assert how[("pipeline:silver", "table:tenant1.silver.customers")] == "inferred"
    assert how[("pipeline:silver", "table:tenant1.silver.accounts")] == "declared"
    assert how[("table:raw.files", "pipeline:silver")] == "declared"
    assert how[("table:tenant1.silver.accounts", "pipeline:gold")] == "inferred"
    assert how[("pipeline:gold", "table:tenant1.gold.shared_device")] == "inferred"
    assert ("table:tenant1.silver.accounts", "type:Account") in how
    assert ("table:tenant1.gold.shared_device", "type:Customer") in how  # its link table
    assert ("type:Account", f"guard:{gid}") in how and ("type:Customer", f"guard:{gid}") in how
    assert ("type:Account", f"app:{mine}") in how
    nodes = {n["id"]: n for n in g["nodes"]}
    assert nodes["table:raw.files"]["missing"] and not nodes["table:tenant1.silver.accounts"]["missing"]
    assert nodes["pipeline:bank"]["runs"] == ["silver"] and g["hidden"] == 0

    _login(c, "olga")  # someone's private app is only counted
    g = c.get("/api/ontology/lineage").json()
    assert f"app:{mine}" not in {n["id"] for n in g["nodes"]} and g["hidden"] == 1
    _login(c, "dana")  # no Object Model tab
    assert c.get("/api/ontology/lineage").status_code == 403
