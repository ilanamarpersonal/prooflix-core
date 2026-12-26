"""Lineage: where the data of an object comes from, and what uses a table (InsightIQ → Lineage).

``build`` draws one graph of what the workspace defines, never of the data itself::

    source table or topic → pipeline → table → pipeline → table → object type → guard, Studio app, object set, function

A pipeline's tasks are code, so which tables they touch is known in three ways, told on each edge (``how``):

- **declared**: the task says so in the pipeline's YAML (``reads:`` and ``writes:``, ``${params.x}`` allowed).
  A task that declares either is taken at its word: nothing is guessed about it.
- **known**: Prooflix's own tasks (ingestion, computed links), whose parameters say what they do.
- **inferred**: from the task's parameters and names, by the medallion convention, and only tables that are in
  the catalog: a value that names a table (``silver.transactions``), a table of the task's layer named in its
  parameters (``silver.conform:run`` with ``tables: [customers]`` writes ``<tenant>.silver.customers`` and reads
  ``<tenant>.bronze.customers``), or a task named like its table. It can miss tables and be wrong: declare them.
"""

from __future__ import annotations

import re

from .db_exports import ENTRYPOINT as DB_EXPORT
from .ontology import ObjectType, layer_of

PARAM = re.compile(r"\$\{\s*params\.([A-Za-z_]\w*)\s*\}")
SQL_TABLE = re.compile(r'(?is)\b(?:from|join)\s+((?:[`"]?\w+[`"]?\.){1,2}[`"]?\w+[`"]?)')
WRITE_WORDS = re.compile(r"(?i)(target|output|sink|dest|write|into)")
BEFORE = {"silver": "bronze", "gold": "silver"}


class _Graph:
    def __init__(self):
        self.nodes: dict[str, dict] = {}
        self.edges: dict[tuple[str, str], str] = {}

    def node(self, kind: str, key, label: str, **more) -> str:
        nid = f"{kind}:{key}"
        self.nodes.setdefault(nid, {"id": nid, "kind": kind, "key": str(key), "label": label, **more})
        return nid

    def edge(self, a: str, b: str, how: str = "known") -> None:
        rank = {"inferred": 0, "known": 1, "declared": 2}
        if a != b and rank[how] >= rank.get(self.edges.get((a, b), ""), -1):
            self.edges[(a, b)] = how

    def table(self, name: str, tables: dict) -> str:
        info = tables.get(name)
        return self.node("table", name, name, layer=layer_of(name), missing=info is None,
                         rows=info["rows"] if info else None)


def _fill(value, params: dict):
    """A parameter with ``${params.x}`` replaced by the pipeline's defaults."""
    if isinstance(value, str):
        whole = PARAM.fullmatch(value.strip())
        if whole:
            return params.get(whole.group(1))
        return PARAM.sub(lambda m: str(params.get(m.group(1), m.group(0))), value)
    if isinstance(value, list):
        return [_fill(v, params) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, params) for k, v in value.items()}
    return value


def _strings(value, key: str = ""):
    """Every text in a task's parameters, with the parameter (or field) it is in."""
    if isinstance(value, str):
        yield key, value
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v, key)
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(v, str(k))


def _sql_tables(sql: str) -> list[str]:
    return [re.sub(r'[`"]', "", m) for m in SQL_TABLE.findall(sql)]


def _infer(task, pipeline: str, filled: dict, tenant: str | None, tables: dict) -> tuple[set[str], set[str]]:
    reads, writes = set(), set()
    prefix = f"{tenant}." if tenant else ""
    words = re.split(r"[.:_\-]", task.entrypoint.split(":")[0]) + re.split(r"[_\-]", pipeline)
    layer = next((w for w in words if w in ("bronze", "silver", "gold")), None)

    def known(name: str) -> str | None:
        return next((n for n in (name, prefix + name) if n in tables), None)

    for key, text in _strings(filled):
        names = [text.strip(), *(_sql_tables(text) if " " in text.strip() else [])]
        for name in names:
            found = known(name) if "." in name else None
            if found:
                (writes if WRITE_WORDS.search(key) else reads).add(found)
            elif layer and "." not in name and key != "tenant_id":
                if out := known(f"{layer}.{name}"):
                    writes.add(out)
                if layer in BEFORE and (src := known(f"{BEFORE[layer]}.{name}")):
                    reads.add(src)
    if layer:
        if out := known(f"{layer}.{task.key}"):
            writes.add(out)
        if filled.get("tables") == []:  # an empty list: every table of its layer
            writes |= {n for n in tables if n.startswith(f"{prefix}{layer}.")}
    return reads - writes, writes


def _pipelines(g: _Graph, pipelines: dict, tables: dict) -> None:
    for pid, d in pipelines.items():
        if d.spec is None:
            continue
        params = d.spec.defaults
        tenant = params.get("tenant_id")
        me = g.node("pipeline", pid, d.spec.name or pid, schedule=d.spec.schedule.cron if d.spec.schedule else None)
        for task in d.spec.tasks:
            if task.type == "pipeline":
                if task.pipeline in pipelines:
                    g.nodes[me].setdefault("runs", []).append(task.pipeline)
                continue
            declared = [(x, w) for w, names in ((False, task.reads), (True, task.writes)) for x in _fill(names, params)]
            if declared:
                for name, written in declared:
                    t = g.table(str(name), tables)
                    g.edge(*((me, t) if written else (t, me)), "declared")
                continue
            if task.type != "python":
                continue
            filled = _fill(task.parameters, params)
            if task.entrypoint == "prooflix.tasks.link_tables:build":
                g.edge(me, g.table(str(filled.get("table")), tables))
                for name in _sql_tables(str(filled.get("sql") or "")):
                    if name in tables:
                        g.edge(g.table(name, tables), me)
            elif re.match(r"prooflix\.tasks\.\w+_ingest:", task.entrypoint):
                where = filled.get("connection") or "uploads"
                for x in filled.get("tables") or []:
                    if not isinstance(x, dict) or not x.get("source"):
                        continue
                    target = str(x.get("target") or str(x["source"]).split(".")[-1])
                    g.edge(g.node("source", f"{where}/{x['source']}", str(x["source"]), connection=str(where)), me)
                    for name in tables:  # the bronze table of that name, in each tenant's catalog
                        if layer_of(name) == "bronze" and name.split(".")[-1] == target:
                            g.edge(me, g.table(name, tables))
            elif task.entrypoint == DB_EXPORT:
                for x in filled.get("tables") or []:
                    if isinstance(x, dict) and x.get("source") in tables:
                        g.edge(g.table(x["source"], tables), me)
            elif not task.entrypoint.startswith("prooflix."):
                reads, writes = _infer(task, pid, filled, tenant, tables)
                for name in reads:
                    g.edge(g.table(name, tables), me, "inferred")
                for name in writes:
                    g.edge(me, g.table(name, tables), "inferred")


def _set_types(s: dict, types: dict[str, ObjectType]) -> set[str]:
    """Every type an object set passes through."""
    from .ontology import links_of

    out, now = {s.get("type", "")}, s.get("type", "")
    for step in s.get("steps") or []:
        now = next((k["target"] for k in links_of(now, types) if k["name"] == step.get("link")), "")
        out.add(now)
    return {t for t in out if t in types}


def build(tables: dict, pipelines: dict, types: dict[str, ObjectType], guards: list[dict], sets: list[dict],
          apps: list[dict], functions: list) -> dict:
    """{nodes, edges}. ``tables``: the catalog's, by name ({"rows": n}); the rest as their stores list them,
    already cut to what the user may see."""
    g = _Graph()
    for name in tables:
        g.table(name, tables)
    _pipelines(g, pipelines, tables)
    for t in types.values():
        me = g.node("type", t.api_name, t.plural or t.api_name, columns=sorted({p.column for p in t.properties}))
        g.edge(g.table(t.source.table, tables), me)
        for k in t.links:
            if k.table:
                g.edge(g.table(k.table, tables), me)
    for f in functions:
        if f.on in types:
            g.edge(f"type:{f.on}", g.node("function", f.name, f.label or f.name, module=f.module, action=f.kind == "action"))
    for a in guards:
        me = g.node("guard", a["id"], a["name"], enabled=a["enabled"])
        for name in _set_types(a["automation"].get("trigger", {}).get("set", {}), types):
            g.edge(f"type:{name}", me)
        act = a["automation"].get("action") or {}
        if act.get("kind") == "function" and f"function:{act.get('name')}" in g.nodes:
            g.edge(f"function:{act['name']}", me)
    for s in sets:
        me = g.node("set", s["id"], s["name"])
        for name in _set_types(s["set"], types):
            g.edge(f"type:{name}", me)
    for a in apps:
        me = g.node("app", a["id"], a["name"])
        for w in a["app"].get("widgets", []):
            used = _set_types(w["set"], types) if w.get("set") else {w["type"]} & set(types) if w.get("type") else set()
            for name in used:
                g.edge(f"type:{name}", me)
            for c in [*w.get("columns", []), *w.get("actions", [])]:
                if c.startswith("fn:") and f"function:{c[3:]}" in g.nodes:
                    g.edge(f"function:{c[3:]}", me)
    return {"nodes": list(g.nodes.values()),
            "edges": [{"from": a, "to": b, "how": how} for (a, b), how in g.edges.items()
                      if a in g.nodes and b in g.nodes]}
