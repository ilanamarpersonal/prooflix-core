"""Functions on objects (``object_functions.py``): list, test, publish, and run them on objects.

- ``/api/ontology/functions`` (Object Model tab): the workspace's modules and their functions, the
  published state of each, editing the files, test runs of the file as it is and publishing (admins).
- ``/api/ontology/objects/...`` (Objects tab): the published functions a user can use, read
  functions' values on an object, and action functions (a preview of their edits, then apply).
- Read functions as columns: ``/objects/function-values`` (and ``/apps/function-values`` for Studio)
  gives their values for the objects on screen; a scheduled function's are its stored ones.
- Scheduled functions (``function_schedule.py``): their last run and next one in the list, a run now
  (``/functions/{name}/run``, admins), a run as soon as they are published.

A function reads objects only through ``_Reader``, with the caller's access: types they see, row
rules, edits laid over, sensitive values masked unless they may see them (always masked when AI
Assist or MCP calls it).
"""

from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from .. import function_schedule, object_functions as fx, ontology
from ..ontology import CheckFailed, ObjectType, object_view, q
from ..ontology_store import StoreError
from . import ontology as objects_api

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ontology", tags=["functions"])
MAX_ROWS = 1000


def _admin(request: Request) -> bool:
    user = objects_api._user(request)
    return user is None or user.role == "admin"


def _need_admin(request: Request, what: str) -> None:
    if not _admin(request):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Only an admin can {what}: function code runs on the server")


class _Reader:
    """Answers a running function's object reads, with the caller's access."""

    def __init__(self, request: Request, engine, types: dict[str, ObjectType], sensitive: Callable[[ObjectType], bool]):
        self.request, self.engine, self.types, self.sensitive = request, engine, types, sensitive

    def type(self, name: str) -> ObjectType:
        t = self.types.get(name)
        if t is None:
            raise LookupError(f"no object type {name} you can use")
        return t

    def query(self, sql: str) -> tuple[list[str], list[list]]:
        return self.ask(self.engine.query, sql)

    def ask(self, query: Callable, *args) -> tuple[list[str], list[list]]:
        try:
            return query(*args)
        except CheckFailed as e:
            raise LookupError(str(e)) from None

    def objects(self, t: ObjectType, cols: list[str], rows: list[list]) -> list[dict]:
        pk_at = cols.index(t.primary_key)
        edits, _ = objects_api._edits(self.request, t, [str(r[pk_at]) for r in rows if r[pk_at] is not None])
        out = []
        for r in rows:
            o = ontology.to_object(t, cols, r, self.sensitive(t), edits.get(str(r[pk_at])))
            out.append({"type": t.api_name, "key": o["pk"], "title": o["title"], "properties": o["properties"]})
        return out

    def get(self, type: str, key: str) -> dict | None:
        t = self.type(type)
        cols, rows = self.ask(self.engine.by_value, t, t.primary_key, str(key), 1)
        return self.objects(t, cols, rows)[0] if rows else None

    def links(self, type: str, key: str, link: str, limit: int) -> list[dict]:
        t = self.type(type)
        k = next((x for x in ontology.links_of(t.api_name, self.types) if x["name"] == link), None)
        if k is None or k["target"] not in self.types:
            raise LookupError(f"{t.api_name} has no link {link}")
        if k["via"] and k["via"]["table"] not in self.engine.tables:
            raise LookupError(f"the link {link} isn't built yet")
        cols, rows = self.ask(self.engine.by_value, t, t.primary_key, str(key), 1)
        value = dict(zip(cols, rows[0])).get(k["here"]) if rows else None
        if value is None:
            return []
        target = self.types[k["target"]]
        tcols, trows = self.ask(self.engine.linked, target, k, str(value), max(1, min(int(limit), MAX_ROWS)))
        return self.objects(target, tcols, trows)

    def find(self, type: str, equals: dict, limit: int) -> list[dict]:
        t = self.type(type)
        where, source = [], None
        for name, value in equals.items():
            p = next((x for x in t.properties if x.api_name == name), None)
            if p is None:
                raise LookupError(f"{t.api_name} has no property {name}")
            if p.sensitive and not self.sensitive(t):
                raise LookupError(f"{t.api_name}.{name} is sensitive: it can't be searched on")
            at = self.engine.lookup(t, name, [str(value)])
            source = source or at.source
            where.append(ontology.is_text(f"v.{q(name)}", [str(value)], at.kind))
        sql = (f"SELECT * FROM ({object_view(t, source=source)}) AS v" + (f" WHERE {' AND '.join(where)}" if where else "")
               + f" ORDER BY {q(t.title)} NULLS LAST LIMIT {max(1, min(int(limit), MAX_ROWS))}")
        cols, rows = self.query(sql)
        return self.objects(t, cols, rows)

    def serve(self, msg: dict):
        op = msg.get("op")
        try:
            if op == "get":
                return self.get(msg["type"], msg["key"])
            if op == "links":
                return self.links(msg["type"], msg["key"], msg["link"], msg.get("limit", MAX_ROWS))
            if op == "find":
                return self.find(msg["type"], dict(msg.get("equals") or {}), msg.get("limit", MAX_ROWS))
        except (KeyError, TypeError, ValueError) as e:
            raise LookupError(f"bad request: {e}") from None
        raise LookupError(f"unknown request {op}")


def reader(request: Request, engine, ai: bool = False) -> _Reader:
    """Object reads as the user; for AI Assist and MCP only types opened to AI Assist, sensitive always masked."""
    me = objects_api._user(request)
    types = objects_api._visible(request)
    if ai:
        return _Reader(request, engine, {n: t for n, t in types.items() if t.ai}, lambda t: False)
    return _Reader(request, engine, types, lambda t: ontology.can_see_sensitive(me, t))


def published(request: Request) -> dict[str, dict]:
    """The published modules: {module: {version, code, sha, by, at, functions: [FunctionDef]}}."""
    store = objects_api._store(request)
    if store is None:
        return {}
    try:
        mods = store.published_functions(objects_api._workspace(request))
    except StoreError as e:
        log.warning("published functions can't be read: %s", e)
        return {}
    for m in mods.values():
        m["functions"] = fx.parse("x", m["code"])[0]
    for name, m in mods.items():
        for f in m["functions"]:
            f.module = name
    return mods


def _published_def(request: Request, name: str) -> tuple[fx.FunctionDef, str]:
    for m in published(request).values():
        for f in m["functions"]:
            if f.name == name:
                return f, m["code"]
    raise HTTPException(status.HTTP_404_NOT_FOUND, f"No published function {name}")


def read_values(request: Request, engine, obj: dict, defs: list[tuple[fx.FunctionDef, str]], ai: bool) -> dict:
    """Run read functions on one object: {name: {value, ms} | {error}}, one process per module."""
    r = reader(request, engine, ai)
    by_module: dict[str, list] = defaultdict(list)
    for f, code in defs:
        by_module[(f.module, code)].append(f)
    out: dict[str, dict] = {}
    for (module, code), fs in by_module.items():
        try:
            results, _ = fx.run(module, code, [{"function": f.name, "kind": "read", "object": obj} for f in fs], r.serve)
        except fx.FunctionError as e:
            results = [{"error": str(e)} for _ in fs]
        for f, res in zip(fs, results):
            out[f.name] = res
    return out


def _edits_checked(r: _Reader, edits: list[dict]) -> list[dict]:
    """An action function's edits, checked: types the user sees, real properties (not the key, not sensitive
    ones they can't see), values of the property's type, objects that exist. FunctionError otherwise. Edits that
    leave a property as it is are left out."""
    out, keys = [], defaultdict(set)
    for e in edits:
        t = r.types.get(e.get("type"))
        if t is None:
            raise fx.FunctionError(f"it edits {e.get('type')}, a type you can't use")
        p = next((x for x in t.properties if x.api_name == e.get("property")), None)
        if p is None or p.api_name == t.primary_key:
            raise fx.FunctionError(f"{t.api_name} has no property {e.get('property')} it can set")
        if p.sensitive and not r.sensitive(t):
            raise fx.FunctionError(f"{t.api_name}.{p.api_name} is sensitive: you can't change it")
        try:
            value = ontology.coerce(p, e.get("value"))
        except ValueError as err:
            raise fx.FunctionError(f"{t.api_name} {e.get('key')}.{p.api_name}: {err}") from None
        out.append({"type": t.api_name, "key": str(e.get("key")), "property": p.api_name, "value": value})
        keys[t.api_name].add(str(e.get("key")))
    last = {(e["type"], e["key"], e["property"]): e["value"] for e in out}  # what each property ends as
    for name, wanted in keys.items():
        t = r.types[name]
        at = r.engine.lookup(t, t.primary_key, sorted(wanted))
        pk = f"v.{q(t.primary_key)}"
        sql = (f"SELECT CAST({pk} AS VARCHAR) AS __key, v.* FROM ({object_view(t, source=at.source)}) AS v "
               f"WHERE {ontology.is_text(pk, sorted(wanted), at.kind)}")
        try:
            cols, rows = r.query(sql)
            found = {row[0]: dict(zip(cols, row)) for row in rows}
        except LookupError as err:
            raise fx.FunctionError(str(err)) from None
        if missing := sorted(wanted - set(found)):
            raise fx.FunctionError(f"no {name} {', '.join(missing[:5])}")
        for (of, key, prop), value in list(last.items()):
            if of == name and ontology.unchanged(found[key][prop], value):
                del last[of, key, prop]
    return [e for e in out if (e["type"], e["key"], e["property"]) in last]


def _run_action(request: Request, engine, f: fx.FunctionDef, code: str, obj: dict, params: dict) -> tuple[list, str]:
    r = reader(request, engine)
    given = {}
    for k, v in params.items():
        if k not in f.params:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{f.name} has no parameter {k}")
        try:
            value = fx.coerce_param(f.params[k], v)
        except ValueError:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{k} must be a {f.params[k]}") from None
        if value is not None:  # left empty: the function's own default applies
            given[k] = value
    try:
        results, output = fx.run(f.module, code, [{"function": f.name, "kind": "action", "object": obj,
                                                   "params": given}], r.serve)
        if "error" in results[0]:
            raise fx.FunctionError(results[0]["error"])
        return _edits_checked(r, results[0].get("edits", [])), output
    except fx.FunctionError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{f.label or f.name} failed: {e}") from None


def _object(request: Request, engine, type: str, pk: str) -> dict:
    t = objects_api._visible_type(request, type)
    try:
        found = reader(request, engine).get(t.api_name, pk)
    except LookupError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {type} {pk}")
    return found


# ------------------------------------------------------------ Object Model tab: the code
@router.get("/functions")
def list_functions(request: Request) -> dict:
    """Every module in the workspace's functions/ folder (and published ones whose file is gone), with its
    state: new (never published), published, changed (the file differs from what runs) or removed."""
    files = fx.workspace_modules(objects_api._root(request))
    pub = published(request)
    runs = _runs(request)
    modules = []
    for name in sorted(set(files) | set(pub)):
        code, p = files.get(name), pub.get(name)
        defs, problems = fx.parse(name, code) if code is not None else ([], [])
        state = ("removed" if code is None else "new" if p is None
                 else "published" if p["sha"] == fx.sha(code) else "changed")
        modules.append({
            "module": name, "path": f"{fx.FOLDER}/{name}.py", "state": state, "problems": problems,
            "functions": [f.public() for f in (defs if code is not None else p["functions"])],
            "published": {k: p[k] for k in ("version", "by", "at")} if p else None,
            # the published scheduled functions: their last run and the next one
            "schedules": {f.name: _schedule_state(request, f, runs.get(f.name))
                          for f in (p["functions"] if p else []) if f.schedule},
        })
    return {"available": objects_api._store(request) is not None, "admin": _admin(request), "modules": modules,
            "folder": fx.FOLDER}


def _runs(request: Request) -> dict[str, dict]:
    store = objects_api._store(request)
    if store is None:
        return {}
    try:
        return store.function_runs(objects_api._workspace(request))
    except StoreError as e:
        log.warning("function runs can't be read: %s", e)
        return {}


def _schedule_state(request: Request, f: fx.FunctionDef, last: dict | None) -> dict:
    running = request.app.state.fn_scheduler.is_running(request.app, f.name)
    if last and last["state"] == "running" and not running:
        last = {**last, "state": "interrupted"}  # the server stopped during it
    nxt = function_schedule.next_run(f, last)
    return {"schedule": f.schedule, "last": last, "running": running,
            "next": nxt.isoformat(timespec="seconds") if nxt else None}


@router.post("/functions/{name}/run")
def run_scheduled_function(name: str, request: Request) -> dict:
    """Compute a scheduled function for every object now (admins): queued, one run at a time."""
    _need_admin(request, "run scheduled functions")
    objects_api._need_store(request)
    f, code = _published_def(request, name)
    if not f.schedule:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{name} has no schedule")
    queued = request.app.state.fn_scheduler.request(request.app, f, code, objects_api._username(request))
    if queued:
        objects_api._audit(request, "function_run", f.on, detail={"function": f.name, "module": f.module})
    return {"queued": queued}


@router.get("/functions/{module}")
def get_function_module(module: str, request: Request) -> dict:
    """A module's code: the file as it is, and the published code (what runs)."""
    if not fx.MODULE.match(module):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No function module {module}")
    code = fx.workspace_modules(objects_api._root(request)).get(module)
    p = published(request).get(module)
    if code is None and p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No function module {module}")
    return {"module": module, "code": code, "sha": fx.sha(code) if code is not None else None,
            "published_code": p["code"] if p else None}


class ModuleIn(BaseModel):
    code: str = Field(..., max_length=fx.MAX_CODE)
    base: str | None = Field(None, max_length=64, description="the sha of the code you edited; null for a new module")


def _saved(request: Request, module: str) -> dict:
    code = fx.workspace_modules(objects_api._root(request)).get(module)
    defs, problems = fx.parse(module, code or "")
    return {"module": module, "sha": fx.sha(code or ""), "problems": problems, "functions": [f.public() for f in defs]}


@router.get("/functions-template")
def function_template(type: str) -> dict:
    """A starter module for an object type (one read function), for a new module in the editor."""
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", type):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "type is an object type's API name")
    return {"code": fx.template(type)}


@router.put("/functions/{module}")
def save_function_module(module: str, body: ModuleIn, request: Request) -> dict:
    """Save a module's file (admins only): a new one (``base`` null) or the code you edited (``base``: its sha,
    409 when the file changed since). Saving runs nothing and changes nothing that runs: publish to do that."""
    _need_admin(request, "edit functions")
    try:
        fx.save_module(objects_api._root(request), module, body.code, body.base)
    except fx.ModuleConflict as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from None
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    out = _saved(request, module)
    objects_api._audit(request, "function_saved", detail={"module": module, "sha": out["sha"],
                                                          "created": body.base is None})
    return out


@router.delete("/functions/{module}")
def delete_function_module(module: str, request: Request, base: str = Query(..., max_length=64),
                           unpublish: bool = False) -> dict:
    """Delete a module's file (admins only) if it's still the code you saw (``base``). A published module is
    refused unless ``unpublish``: then it stops running first (and its stored values go), as Unpublish does."""
    _need_admin(request, "delete functions")
    if module in published(request):
        if not unpublish:
            raise HTTPException(status.HTTP_409_CONFLICT, f"{module} is published: unpublish it first")
        code = fx.workspace_modules(objects_api._root(request)).get(module)
        if code is None or fx.sha(code) != base:  # checked before unpublishing, so a refused delete changes nothing
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"{fx.FOLDER}/{module}.py changed since you opened it: reload it first")
        unpublish_function(module, request)
    try:
        fx.delete_module(objects_api._root(request), module, base)
    except fx.ModuleConflict as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from None
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    objects_api._audit(request, "function_deleted", detail={"module": module})
    return {"module": module, "deleted": True}


class TestIn(BaseModel):
    function: str = Field(..., pattern=fx.NAME.pattern)
    key: str = Field(..., min_length=1, max_length=500)
    params: dict = Field(default_factory=dict)


@router.post("/functions/{module}/test")
def test_function(module: str, body: TestIn, request: Request, engine=Depends(objects_api._engine)) -> dict:
    """Run a function of the file as it is (not published yet) on one object; an action function's edits are
    only shown. Admins only: it runs code nobody published."""
    _need_admin(request, "test-run unpublished code")
    code = fx.workspace_modules(objects_api._root(request)).get(module)
    if code is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {fx.FOLDER}/{module}.py")
    defs, problems = fx.parse(module, code)
    f = next((d for d in defs if d.name == body.function), None)
    if f is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No function {body.function} in {module}.py"
                            + (f" ({problems[0]})" if problems else ""))
    obj = _object(request, engine, f.on, body.key)
    if f.kind == "action":
        edits, output = _run_action(request, engine, f, code, obj, body.params)
        return {"kind": "action", "edits": edits, "output": output}
    r = reader(request, engine)
    try:
        results, output = fx.run(module, code, [{"function": f.name, "kind": "read", "object": obj}], r.serve)
    except fx.FunctionError as e:
        return {"kind": "read", "error": str(e), "output": ""}
    return {"kind": "read", **results[0], "output": output}


@router.post("/functions/{module}/publish")
def publish_function(module: str, request: Request) -> dict:
    """Publish the file as it is: from now on its functions run with this code (admins only)."""
    _need_admin(request, "publish functions")
    store = objects_api._need_store(request)
    code = fx.workspace_modules(objects_api._root(request)).get(module)
    if code is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {fx.FOLDER}/{module}.py")
    defs, problems = fx.parse(module, code)
    if problems:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Fix {module}.py first: " + "; ".join(problems))
    if not defs:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{module}.py has no @function")
    taken = {f.name: m for m, p in published(request).items() if m != module for f in p["functions"]}
    clash = [f.name for f in defs if f.name in taken]
    if clash:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{', '.join(clash)} is already published in "
                                                      f"{taken[clash[0]]}.py: function names are unique")
    try:
        version = store.publish_function(objects_api._workspace(request), module, code, fx.sha(code),
                                         objects_api._username(request))
    except StoreError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None
    objects_api._audit(request, "function_published", detail={"module": module, "version": version,
                                                               "functions": [f.name for f in defs]})
    for f in defs:  # new code: scheduled functions' values are computed again now
        if f.schedule:
            f.module = module
            request.app.state.fn_scheduler.request(request.app, f, code, objects_api._username(request))
    return {"module": module, "version": version}


@router.delete("/functions/{module}/publish")
def unpublish_function(module: str, request: Request) -> dict:
    """Stop running a module's functions (the file stays; admins only)."""
    _need_admin(request, "unpublish functions")
    store = objects_api._need_store(request)
    was = published(request).get(module)
    if was is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{module} isn't published")
    try:
        version = store.publish_function(objects_api._workspace(request), module, None, None,
                                         objects_api._username(request))
    except StoreError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None
    objects_api._audit(request, "function_unpublished", detail={"module": module, "version": version})
    for f in was["functions"]:  # its stored values go with it
        if f.schedule:
            try:
                store.drop_function_values(objects_api._workspace(request), f.name)
            except StoreError as e:
                log.warning("stored values of %s can't be dropped: %s", f.name, e)
    return {"module": module, "version": version}


# ------------------------------------------------------------ Objects tab: using them
@router.get("/objects/functions")
def object_functions(request: Request, type: str | None = None) -> list[dict]:
    """The published functions on types the user sees (``type``: one type's), each with ``can_run`` for actions."""
    me = objects_api._user(request)
    visible = objects_api._visible(request)
    out = []
    for m in published(request).values():
        for f in m["functions"]:
            if f.on in visible and (type is None or f.on == type):
                out.append({**f.public(), "can_run": f.kind == "read" or ontology.allows(me, f.allowed, False)})
    return sorted(out, key=lambda f: (f["on"], f["kind"], f["label"]))


@router.post("/objects/{type}/{pk}/functions")
def object_function_values(type: str, pk: str, request: Request, engine=Depends(objects_api._engine)) -> dict:
    """The values of the published read functions on this object's type (each run with the user's access)."""
    obj = _object(request, engine, type, pk)
    defs = [(f, m["code"]) for m in published(request).values() for f in m["functions"]
            if f.on == obj["type"] and f.kind == "read"]
    return {"values": read_values(request, engine, obj, defs, ai=False) if defs else {}}


class FunctionRunIn(BaseModel):
    params: dict = Field(default_factory=dict)
    reason: str = Field(default="", max_length=2000)
    apply: bool = False


@router.post("/objects/{type}/{pk}/functions/{name}")
def run_object_function(type: str, pk: str, name: str, body: FunctionRunIn, request: Request,
                        engine=Depends(objects_api._engine)) -> dict:
    """Run an action function on an object: ``apply: false`` shows the edits it would make, ``apply: true``
    runs it again and applies them (checked like an action's, recorded as edits, audited)."""
    f, code = _published_def(request, name)
    if f.kind != "action":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{name} isn't an action function")
    if not ontology.allows(objects_api._user(request), f.allowed, False):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"You may not run {f.label or f.name}")
    obj = _object(request, engine, type, pk)
    if obj["type"] != f.on:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{name} works on {f.on}, not {obj['type']}")
    edits, _ = _run_action(request, engine, f, code, obj, body.params)
    if not body.apply:
        return {"edits": edits, "applied": False}
    store = objects_api._need_store(request)
    grouped: dict[tuple, dict] = defaultdict(dict)
    for e in edits:
        grouped[(e["type"], e["key"])][e["property"]] = e["value"]
    ws, user = objects_api._workspace(request), objects_api._username(request)
    try:
        for (t, key), values in grouped.items():
            store.apply_edit(ws, t, key, f"fn:{f.name}", values, body.reason.strip(), user)
    except StoreError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None
    objects_api._audit(request, "function_action", obj["type"], obj["key"], {
        "function": f.name, "module": f.module, "params": body.params, "reason": body.reason.strip(),
        "objects": len(grouped), "edits": len(edits)})
    return {"edits": edits, "applied": True}


# ------------------------------------------------------------ read functions as columns
MAX_COLUMN_OBJECTS = 100
MAX_COLUMNS = 8


def column_functions(request: Request, type: str) -> list[fx.FunctionDef]:
    """The published read functions on a type the user sees that can be a column (a number, text or yes/no)."""
    t = objects_api._visible_type(request, type)
    return [f for m in published(request).values() for f in m["functions"]
            if f.on == t.api_name and f.kind == "read" and f.returns in fx.COLUMN_RETURNS]


class ColumnValuesIn(BaseModel):
    type: str = Field(pattern=ontology.TYPE_NAME)
    keys: list[str] = Field(max_length=MAX_COLUMN_OBJECTS)
    functions: list[str] = Field(min_length=1, max_length=MAX_COLUMNS)


def column_values(request: Request, engine, body: ColumnValuesIn) -> dict:
    """Read functions' values for the objects on screen: {values: {key: {function: value}}, errors: {function:
    message}, stored: [function]}. A scheduled function gives its stored values (computed with sensitive values
    masked); the others run now, with the user's access (one process per module for all the objects)."""
    t = objects_api._visible_type(request, body.type)
    fns = {f.name: f for f in column_functions(request, t.api_name)}
    unknown = [n for n in body.functions if n not in fns]
    if unknown:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"No published read function {', '.join(unknown)} on {t.api_name} to show as a column")
    keys = list(dict.fromkeys(str(k) for k in body.keys))
    values: dict[str, dict] = {k: {} for k in keys}
    errors: dict[str, str] = {}
    stored = [n for n in body.functions if fns[n].schedule]
    live = [fns[n] for n in body.functions if not fns[n].schedule]
    store = objects_api._store(request)
    for name in stored:
        if store is None:
            errors[name] = "scheduled values need the object model's database"
            continue
        try:
            got = store.function_values(objects_api._workspace(request), name, keys)
        except StoreError as e:
            errors[name] = str(e)
            continue
        for k, v in got.items():
            values[k][name] = None if v is None else json.loads(v)
    if live and keys:
        r = reader(request, engine)
        at = engine.lookup(t, t.primary_key, keys)
        try:
            cols, rows = r.query(f"SELECT * FROM ({object_view(t, source=at.source)}) AS v WHERE "
                                 f"{ontology.is_text(f'v.{q(t.primary_key)}', keys, at.kind)}")
        except LookupError as e:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"The objects can't be read: {e}") from None
        objs = r.objects(t, cols, rows)
        codes = {n: m["code"] for n, m in published(request).items()}
        by_module: dict[str, list[fx.FunctionDef]] = defaultdict(list)
        for f in live:
            by_module[f.module].append(f)
        for module, group in by_module.items():
            calls = [{"function": f.name, "kind": "read", "object": o} for o in objs for f in group]
            try:
                results, _ = fx.run(module, codes[module], calls, r.serve) if calls else ([], "")
            except fx.FunctionError as e:
                for f in group:
                    errors[f.name] = str(e)
                continue
            for call, res in zip(calls, results):
                name, key = call["function"], str(call["object"]["key"])
                if "error" in res:
                    errors.setdefault(name, f"{key}: {res['error']}")
                else:
                    values.setdefault(key, {})[name] = res.get("value")
    return {"values": values, "errors": errors, "stored": stored}


@router.get("/objects/column-functions")
def object_column_functions(request: Request, type: str = Query(..., pattern=ontology.TYPE_NAME)) -> list[dict]:
    """The read functions a type's tables can show as columns (Objects tab)."""
    return [f.public() for f in column_functions(request, type)]


@router.post("/objects/function-values")
def object_column_values(body: ColumnValuesIn, request: Request, engine=Depends(objects_api._engine)) -> dict:
    """Read functions' values for the objects on screen (object sets and search results)."""
    return column_values(request, engine, body)


@router.get("/apps/column-functions")
def app_column_functions(request: Request, type: str = Query(..., pattern=ontology.TYPE_NAME)) -> list[dict]:
    """The read functions a Studio table can show as columns (the Studio tab's own route)."""
    return [f.public() for f in column_functions(request, type)]


@router.post("/apps/function-values")
def app_column_values(body: ColumnValuesIn, request: Request, engine=Depends(objects_api._engine)) -> dict:
    """Read functions' values for a Studio table's page (the Studio tab's own route)."""
    return column_values(request, engine, body)


# ------------------------------------------------------------ Studio's buttons
@router.get("/apps/functions")
def app_functions(request: Request, type: str = Query(..., pattern=ontology.TYPE_NAME)) -> list[dict]:
    """The published functions on a type, with whether the user may run each (the Studio tab's own route)."""
    return object_functions(request, type)


class AppFunctionIn(FunctionRunIn):
    type: str = Field(pattern=ontology.TYPE_NAME)
    key: str = Field(min_length=1, max_length=1000)
    name: str = Field(min_length=1, max_length=64)


@router.post("/apps/function")
def app_run_function(body: AppFunctionIn, request: Request, engine=Depends(objects_api._engine)) -> dict:
    """Run an action function on a row's object: preview its edits, or apply them (the Studio tab's own route)."""
    return run_object_function(body.type, body.key, body.name, body, request, engine)
