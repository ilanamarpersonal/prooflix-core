"""``/api/ontology/automations``: automations on the object model (InsightIQ → Object Model → Automations).

The Object Model tab's users make automations; each belongs to its maker (its owner), whose access it runs
with (``object_automations.py``). Users see and change their own, admins every one. Saving checks the set
and the action with the owner's access now; each check checks them again.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, ValidationError

from .. import object_automations as oa, object_sets, ontology
from ..ontology_store import StoreError
from . import functions as functions_api, ontology as objects_api

router = APIRouter(prefix="/api/ontology/automations", tags=["automations"])


class AutomationIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field("", max_length=1000)
    enabled: bool = True
    automation: dict


def _is_admin(request: Request) -> bool:
    user = objects_api._user(request)
    return user is None or user.role == "admin"


def _mine(request: Request, a: dict) -> bool:
    return _is_admin(request) or a["owner"] == objects_api._username(request)


def _get(request: Request, aid: int) -> dict:
    store = objects_api._need_store(request)
    try:
        a = store.get_automation(objects_api._workspace(request), aid)
    except StoreError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None
    if a is None or not _mine(request, a):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No guard {aid}")
    return a


def _public(request: Request, a: dict, last: dict | None) -> dict:
    try:
        nxt = oa.next_check(oa.AutomationDef.model_validate(a["automation"]), last) if a["enabled"] else None
    except ValueError:
        nxt = None
    running = request.app.state.automations.is_running(request.app, a["id"])
    if last and last["state"] == "running" and not running:
        last = {**last, "state": "interrupted"}  # the server stopped during it
    return {**a, "last": last, "running": running, "next": nxt.isoformat(timespec="seconds") if nxt else None}


def _checked(request: Request, body: AutomationIn, engine) -> oa.AutomationDef:
    """The definition, checked with the user's access: the set runs, the action exists and they may run it."""
    try:
        d = oa.AutomationDef.model_validate(body.automation)
    except ValidationError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, ontology.errors(e)) from None
    stages, visible = objects_api._compile(request, d.trigger.set, engine.tables)
    t = visible[stages[-1]["type"]]
    if d.trigger.digest is not None:  # its metrics exist and its segment is a property that may be grouped
        try:
            oa.measures_of(t, d.trigger.digest.measures)
            for name in d.trigger.digest.measures:
                oa.digest_sql(stages, [visible[st["type"]] for st in stages], name, d.trigger.digest.segment_by)
        except object_sets.SetError as e:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    props = {p.api_name: p for p in t.properties}
    for name in d.trigger.watch:  # their values are kept between checks
        if name not in props or props[name].sensitive:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{t.api_name}.{name} is sensitive: it can't "
                                "be watched" if name in props else f"{t.api_name} has no property {name}")
    if d.trigger.threshold is not None:
        try:
            oa.measures_of(t, [d.trigger.threshold.measure])
        except object_sets.SetError as e:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    if d.action is not None:
        if d.action.kind == "action":
            reason = d.action.reason.strip() or f"Entity Guard “{body.name}”"
            try:
                a, _ = objects_api._checked_action(t, d.action.name, d.action.values, reason,
                                                   objects_api._user(request))
                if a.kind == "create":
                    raise objects_api._ActionRefused(f"{a.label or a.api_name} makes a new object: a guard runs "
                                                     "actions on the objects it finds", 422)
            except objects_api._ActionRefused as e:
                raise HTTPException(e.status, str(e)) from None
        else:
            f, _ = functions_api._published_def(request, d.action.name)
            if f.kind != "action" or f.on != t.api_name:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                    f"{f.name} isn't an action function on {t.api_name}")
            if not ontology.allows(objects_api._user(request), f.allowed, False):
                raise HTTPException(status.HTTP_403_FORBIDDEN, f"You may not run {f.label or f.name}")
            unknown = sorted(set(d.action.values) - set(f.params))
            if unknown:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                    f"{f.name} has no parameter {', '.join(unknown)}")
    if d.notify is not None:
        channels = request.app.state.alert_store.snapshot()["channels"]
        unknown = [c for c in d.notify.channels if c not in channels]
        if unknown:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"No channel {', '.join(unknown)}")
    return d


@router.get("")
def list_automations(request: Request) -> dict:
    """The user's automations (an admin's: every one), each with its last check, next one and how many
    times its action was applied, and the Notifications channels they can notify (names only)."""
    store = objects_api._store(request)
    channels = [{"id": cid, "name": ch["name"], "kind": ch["kind"]}
                for cid, ch in sorted(request.app.state.alert_store.snapshot()["channels"].items())]
    if store is None:
        return {"available": False, "admin": _is_admin(request), "automations": [], "channels": channels}
    ws = objects_api._workspace(request)
    try:
        autos = store.list_automations(ws, None if _is_admin(request) else objects_api._username(request))
        last = {r["automation"]: r for r in store.automation_runs(ws)}
        acted = store.acted_totals(ws)
    except StoreError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None
    return {"available": True, "admin": _is_admin(request), "channels": channels,
            "automations": [{**_public(request, a, last.get(a["id"])), "acted_total": acted.get(a["id"], 0)}
                            for a in autos]}


def _utc(value: datetime | None) -> str | None:
    """A time as the store writes them: UTC, to the second (one without a zone is UTC)."""
    if value is None:
        return None
    value = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


@router.get("/activity")  # before /{aid}
def automation_activity(request: Request, guard: int | None = None,
                        kind: Literal["action", "entered", "left", "changed", "threshold", "digest"] | None = None,
                        state: Literal["done", "failed"] | None = None, type: str | None = None,
                        since: datetime | None = None, until: datetime | None = None, deleted: bool = True,
                        offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100)) -> dict:
    """What the user's automations did (an admin's: every one), newest first, a page at a time: actions on objects,
    objects that entered a set, digests sent. With the automations and object types there are to filter by.
    ``deleted=false`` leaves out what since deleted automations did (it is kept)."""
    store, ws = objects_api._need_store(request), objects_api._workspace(request)
    owner = None if _is_admin(request) else objects_api._username(request)
    try:
        rows, total = store.automation_activity(ws, owner, aid=guard, kind=kind, state=state, object_type=type,
                                                since=_utc(since), until=_utc(until), deleted=deleted, limit=limit,
                                                offset=offset)
        past, types = store.activity_filters(ws, owner)
        now = {a["id"]: a["name"] for a in store.list_automations(ws, owner)}
    except StoreError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None
    guards = [{"id": i, "name": n, "deleted": i not in now} for i, n in {**past, **now}.items()]
    return {"total": total, "types": types, "guards": sorted(guards, key=lambda g: (g["deleted"], g["name"], g["id"])),
            "activity": [{**r, "name": now.get(r["automation"], r["name"]), "deleted": r["automation"] not in now}
                         for r in rows]}


@router.get("/{aid}")
def get_automation(aid: int, request: Request) -> dict:
    """One automation with its last 20 checks and how many it has had."""
    a = _get(request, aid)
    store, ws = objects_api._need_store(request), objects_api._workspace(request)
    try:
        runs, count = store.automation_runs(ws, aid, 20), store.count_automation_runs(ws, aid)
    except StoreError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None
    return {**_public(request, a, runs[0] if runs else None), "runs": runs, "run_count": count}


@router.get("/{aid}/runs")
def automation_runs(aid: int, request: Request, offset: int = Query(0, ge=0),
                    limit: int = Query(25, ge=1, le=100)) -> dict:
    """One automation's checks, newest first, a page at a time, with how many there are."""
    _get(request, aid)  # yours, or any for an admin
    store, ws = objects_api._need_store(request), objects_api._workspace(request)
    try:
        return {"runs": store.automation_runs(ws, aid, limit, offset), "total": store.count_automation_runs(ws, aid)}
    except StoreError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None


@router.post("", status_code=status.HTTP_201_CREATED)
def create_automation(body: AutomationIn, request: Request, engine=Depends(objects_api._engine)) -> dict:
    store = objects_api._need_store(request)
    d = _checked(request, body, engine)
    ws = objects_api._workspace(request)
    try:
        aid = store.save_automation(ws, None, body.name.strip(), body.description.strip(),
                                    objects_api._username(request), body.enabled, d.model_dump())
    except StoreError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None
    objects_api._audit(request, "automation_saved", d.trigger.set.type, detail={"automation": aid, "name": body.name})
    if body.enabled:  # its first check notes the objects already in the set
        request.app.state.automations.request(request.app, aid, objects_api._username(request))
    return get_automation(aid, request)


@router.put("/{aid}")
def update_automation(aid: int, body: AutomationIn, request: Request, engine=Depends(objects_api._engine)) -> dict:
    """Change one (its owner or an admin). A changed set starts again from the objects in it now."""
    a = _get(request, aid)
    d = _checked(request, body, engine)
    # a changed set (or what a digest measures) starts again; a new schedule doesn't
    before = oa.AutomationDef.model_validate(a["automation"]).trigger
    def basis(tr: oa.Trigger) -> dict:
        return tr.model_dump(include={"kind": True, "set": True, "watch": True, "threshold": True, "digest": {"measures", "segment_by"}})

    reset = basis(d.trigger) != basis(before)
    store = objects_api._need_store(request)
    try:
        store.save_automation(objects_api._workspace(request), aid, body.name.strip(), body.description.strip(),
                              a["owner"], body.enabled, d.model_dump(), reset=reset)
    except StoreError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None
    objects_api._audit(request, "automation_saved", d.trigger.set.type, detail={"automation": aid, "name": body.name})
    if body.enabled and reset:
        request.app.state.automations.request(request.app, aid, objects_api._username(request))
    return get_automation(aid, request)


@router.delete("/{aid}", status_code=status.HTTP_204_NO_CONTENT)
def delete_automation(aid: int, request: Request) -> None:
    a = _get(request, aid)
    try:
        objects_api._need_store(request).delete_automation(objects_api._workspace(request), aid)
    except StoreError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None
    objects_api._audit(request, "automation_deleted", detail={"automation": aid, "name": a["name"]})


class RunsDeleteIn(BaseModel):
    """Checks to delete: their ids, or ``all``."""

    ids: list[int] = Field(default_factory=list, max_length=500)
    all: bool = False


@router.post("/{aid}/runs/delete")
def delete_runs(aid: int, body: RunsDeleteIn, request: Request) -> dict:
    """Delete some or all of its checks (owner or admin); a running one stays. With no finished check left, its
    next check starts again from what is in its set then."""
    a = _get(request, aid)
    if not body.all and not body.ids:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose the checks to delete")
    try:
        gone = objects_api._need_store(request).delete_automation_runs(
            objects_api._workspace(request), aid, None if body.all else body.ids)
    except StoreError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None
    objects_api._audit(request, "automation_checks_deleted",
                       detail={"automation": aid, "name": a["name"], "checks": gone, "all": body.all})
    return {"deleted": gone}


@router.post("/{aid}/check")
def check_now(aid: int, request: Request) -> dict:
    """Check one now (queued; one check at a time), enabled or not."""
    _get(request, aid)
    return {"queued": request.app.state.automations.request(request.app, aid, objects_api._username(request))}


def _current(request: Request, a: dict) -> dict:
    try:
        return oa.preview_current(request.app, a)
    except oa.Refused as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"It can't run: {e}") from None
    except (object_sets.SetError, ValueError) as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"The set can't be read: {e}") from None


@router.get("/{aid}/current")
def current_objects(aid: int, request: Request) -> dict:
    """What **Run on current objects** would do: the action, how many objects are in the set now (``members``), how
    many don't have its values yet (``todo``) and the first keys of those; at most ``limit`` are done at a time."""
    return _current(request, _get(request, aid))


class RunCurrentIn(BaseModel):
    """What was confirmed: how many objects there were to do."""

    todo: int = Field(ge=1)


@router.post("/{aid}/current")
def run_on_current(aid: int, body: RunCurrentIn, request: Request) -> dict:
    """Run the guard's action on the objects in its set now, as its owner (queued). Refused when there are no longer
    as many as was confirmed."""
    plan = _current(request, _get(request, aid))
    if plan["todo"] != body.todo:
        raise HTTPException(status.HTTP_409_CONFLICT, f"There are {plan['todo']:,} objects to change now, not "
                            f"{body.todo:,}: look again before you run it")
    if not request.app.state.automations.request(request.app, aid, objects_api._username(request), current=True):
        raise HTTPException(status.HTTP_409_CONFLICT, "The guard is being checked right now: try again in a moment")
    return {"queued": True}
