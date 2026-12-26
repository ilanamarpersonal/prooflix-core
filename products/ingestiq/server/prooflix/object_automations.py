"""Entity Guard (internally: automations): when objects enter or leave an object set or change, or a number
crosses a line, notify channels and/or run an action on each object.

A guard (InsightIQ → Act → Entity Guard; called an automation in the code, API and tables) has a **trigger** and one or two **effects**:

- **Trigger**, checked on a cron schedule (UTC; every 5 minutes by default) and on **Check now**, over an
  object set (a type, filters, links followed: ``object_sets``) read as actions left the objects, so an
  action that sets ``status = frozen`` counts at the next check as a pipeline changing the table does:
  - **Objects enter** the set, or **leave** it: its keys are compared with the last check's
    (``prooflix_automation_member``). An object that left is read from all of its type's; one that is gone
    (deleted) is told of but not acted on.
  - **Objects change**: those in the set at both checks whose watched properties have another value (kept as
    text with the key, so sensitive properties can't be watched). What the guard's own action changes
    doesn't fire it again.
  - **A number crosses a line**: a metric of the last type, or the count of objects, over the set; it fires
    when the value gets past the line, not at every check it stays there. It only notifies.
  The first check (and the first after the trigger changes) only takes note of what is there, so creating
  "accounts with a negative balance" doesn't fire for every one of them. **Run on current objects** does it when
  its owner (or an admin) asks: the action on the objects in the set now, without a notification.
- **Notify**: an alert to Notifications channels (Settings & Management → Notifications: email, Slack,
  Teams, webhook; none chosen: all of them) through the alert engine (``alerts.py``, ``source:
  "automation"``) with the automation's name, its message, how many objects entered and their titles.
  Sensitive values are never sent: titles are masked as for someone who may not see them.
- **Run an action**: an action of the type or a published action function, with fixed values, applied to
  each of those objects (at most ``MAX_ACT`` per check; the rest are counted). It runs **as the
  automation's owner**, with the owner's access as it is at that moment (an owner who was disabled, lost
  the Object Model tab or may no longer run the action makes the check fail), recorded as the owner's
  edits with the reason naming the automation, and audited like a person's.

What a check did is recorded for the Activity screen (``prooflix_automation_activity``): a row per object acted on
(done or failed, and why), per object that entered a guard that only notifies, and per digest sent.

Every check is recorded (``prooflix_automation_run``: objects in the set, entered, acted on, failures)
and a check that fires is audited (``automation_fired``). Checks run one at a time on a worker thread.

**Insight digest** (trigger ``digest``): on its schedule (daily by default) a guard measures metrics of its set's
type (``ontology.Metric``, or the count of objects) over the set, in total and per segment (a property, or
``Type.property`` of an earlier step), and compares them with its last digest (kept with that check). Statistics
pick what stands out: a total or a segment that moved by at least the threshold (percent), a segment that
appeared or went, and (for averages, ratios, minimums and maximums) a segment far from the others (|z| ≥ 2).
AI Assist writes two or three sentences about them when the type is open to it and AI Assist is set up (only
these aggregates go to Claude, never objects); without it, the digest is the statistics' own lines. The digest
goes to the guard's channels: the first one always (today's values), later ones when something stands out (or
always, when asked). Each finding keeps the object set behind it, which the guard's Checks screen opens.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .object_sets import ObjectSet
from .ontology_store import StoreError, store_for

log = logging.getLogger(__name__)

MAX_MEMBERS = 100_000  # objects a set may hold for an automation to follow it
MAX_ACT = 100  # objects one check acts on (and names in its notification)
MAX_CHANGES = 20  # an action function's changes kept with an object's activity (all are counted)
DEFAULT_SCHEDULE = "*/5 * * * *"
TICK_SECONDS = 5  # so a check starts within seconds of its time: people watch for it
SEVERITIES = ("info", "warning", "critical")


# ------------------------------------------------------------ the definition
class Digest(BaseModel):
    """What an insight digest measures, and what counts as standing out."""

    # metrics of the set's last type, by name; "" is the count of objects
    measures: list[str] = Field(min_length=1, max_length=5)
    # a property of the last step's type, or Type.property of an earlier step's; "" for totals only
    segment_by: str = Field("", max_length=130)
    threshold: float = Field(20, ge=1, le=1000)  # a change worth telling, in percent
    always: bool = False  # send it even when nothing stands out
    ai_summary: bool = True  # AI Assist writes the summary (types open to AI Assist only)

    @field_validator("measures")
    @classmethod
    def _names(cls, v: list[str]) -> list[str]:
        import re

        if len(set(v)) != len(v) or any(x and not re.fullmatch(r"[a-z][A-Za-z0-9_]{0,63}", x) for x in v):
            raise ValueError("measures: metric names, each once ('' for the count of objects)")
        return v


class Threshold(BaseModel):
    """A measure over the set, and the line it crosses."""

    measure: str = Field("", pattern=r"^(|[a-z][A-Za-z0-9_]{0,63})$")  # a metric; "" is the count of objects
    op: Literal["gt", "gte", "lt", "lte"] = "gt"
    value: float = Field(allow_inf_nan=False)

    def met(self, v: float | None) -> bool:
        return v is not None and {"gt": v > self.value, "gte": v >= self.value, "lt": v < self.value,
                                  "lte": v <= self.value}[self.op]


OBJECT_TRIGGERS = ("enters_set", "leaves_set", "changes")  # they fire on objects; the others on numbers


class Trigger(BaseModel):
    kind: Literal["enters_set", "leaves_set", "changes", "threshold", "digest"] = "enters_set"
    set: ObjectSet
    schedule: str = Field(DEFAULT_SCHEDULE, max_length=100)
    watch: list[str] = Field(default=[], max_length=10)  # changes: the properties whose new values fire
    threshold: Threshold | None = None
    digest: Digest | None = None

    @model_validator(mode="after")
    def _settings(self):
        if (self.kind == "digest") != (self.digest is not None):
            raise ValueError("an insight digest needs its measures, and only a digest has them")
        if (self.kind == "threshold") != (self.threshold is not None):
            raise ValueError("a threshold needs the value to cross, and only a threshold has one")
        if (self.kind == "changes") != bool(self.watch):
            raise ValueError("a guard on changes needs the properties to watch, and only it has them")
        return self

    @field_validator("schedule")
    @classmethod
    def _cron(cls, v: str) -> str:
        from .pipelines.cron import Cron, CronError

        try:
            return Cron.parse(v.strip() or DEFAULT_SCHEDULE).expression
        except CronError as e:
            raise ValueError(f"schedule: {e}") from None


class NotifyEffect(BaseModel):
    channels: list[str] = Field(default=[], max_length=20)  # [] = every channel, including ones added later
    severity: Literal["info", "warning", "critical"] = "warning"
    message: str = Field("", max_length=1000)


class ActionEffect(BaseModel):
    kind: Literal["action", "function"] = "action"  # an action of the type, or a published action function
    name: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
    values: dict = Field(default_factory=dict)  # the action's values, or the function's parameters
    reason: str = Field("", max_length=500)

    @field_validator("values")
    @classmethod
    def _small(cls, v: dict) -> dict:
        if len(v) > 50 or any(len(str(x)) > 2000 for x in v.values()):
            raise ValueError("at most 50 values of 2000 characters")
        return v


class AutomationDef(BaseModel):
    trigger: Trigger
    notify: NotifyEffect | None = None
    action: ActionEffect | None = None

    @model_validator(mode="after")
    def _effect(self):
        if self.trigger.kind == "digest":
            if self.notify is None or self.action is not None:
                raise ValueError("an insight digest notifies channels; it runs no action")
        elif self.trigger.kind == "threshold":
            if self.notify is None or self.action is not None:
                raise ValueError("a threshold notifies channels; it runs no action")
        elif self.notify is None and self.action is None:
            raise ValueError("a guard needs an effect: notify, run an action, or both")
        return self


# ------------------------------------------------------------ running a check
class _As:
    """What the object API's helpers read from a request, for a check run as the automation's owner."""

    def __init__(self, app, user):
        self.app = app
        self.state = SimpleNamespace(user=user)


class Refused(Exception):
    """The automation can't run as it is (its owner, set or action)."""


def owner_context(app, owner: str | None) -> _As:
    """The owner's access, as it is now; Refused when they can't run automations any more."""
    from .auth import can_access

    if not app.state.settings.auth:
        return _As(app, None)  # users are off: everyone may do everything
    if not owner:
        raise Refused("it has no owner (made while users were off): save it again to own it")
    user = app.state.users.get(owner)
    if user is None or user.disabled:
        raise Refused(f"its owner {owner} is no longer a user (or is disabled)")
    if not can_access(user, "/api/ontology/automations"):
        raise Refused(f"its owner {owner} no longer has the Object Model tab")
    return _As(app, user)


def _detail(e: Exception) -> str:
    return str(getattr(e, "detail", None) or e)


def check(app, automation: dict, by: str | None = None, current: bool = False) -> dict:
    """Check one automation now: which objects entered its set since the last check, and its effects on them.
    ``current``: instead, its action on the objects in its set now (``_run_current``).
    Returns the check's summary ({state, members, entered, acted, errors, detail}); also recorded."""
    from fastapi import HTTPException

    from . import object_sets, ontology
    from .api import functions as functions_api, ontology as objects_api
    from .api.deps import CatalogPaths

    settings = app.state.settings
    store = store_for(settings)
    if store is None:
        raise StoreError("Entity Guard needs the object model's database (PROOFLIX_DATABASE_URL)")
    ws = str(Path(app.state.workspace.root).resolve())
    aid, name = automation["id"], automation["name"]
    run_id = store.start_automation_run(ws, aid, by)
    summary = {"state": "running", "members": None, "entered": 0, "acted": 0, "errors": 0, "detail": "",
               "objects": []}

    def finish(state: str, detail: str = "") -> dict:
        summary.update(state=state, detail=detail)
        store.finish_automation_run(run_id, state, summary["members"], summary["entered"], summary["acted"],
                                    summary["errors"], detail, summary["objects"], summary.get("digest"),
                                    summary.get("threshold"))
        return summary

    engine = None
    try:
        d = AutomationDef.model_validate(automation["automation"])
        ctx = owner_context(app, automation["owner"])
        user = ctx.state.user
        visible = objects_api._visible(ctx)
        engine = objects_api._Engine(CatalogPaths(settings.workspace, settings.catalog_dir))
        s = d.trigger.set
        stages = object_sets.compile(s, visible, user)
        missing = [x for x in object_sets.link_tables(s, visible) if x not in engine.tables]
        if missing:
            return finish("failed", f"{', '.join(missing)} isn't built yet: run its pipeline")
        t = visible[stages[-1]["type"]]
        if current:
            return _run_current(ctx, engine, store, ws, automation, d, stages, t, run_id, summary, finish, by)
        if d.trigger.kind == "digest":
            prev = next((r.get("digest") for r in store.automation_runs(ws, aid, 20)
                         if r["state"] in ("done", "partial") and r.get("digest")), None)
            dg = digest(engine, s, stages, [visible[st["type"]] for st in stages], d.trigger.digest, prev)
            summary["members"] = dg["members"]
            send = prev is None or bool(dg["findings"]) or d.trigger.digest.always
            notes: list[str] = []
            if send and d.trigger.digest.ai_summary:
                dg["summary"], note = _ai_summary(app, t, name, dg)
                if note:
                    notes.append(note)
            summary["digest"] = dg
            if send:
                try:
                    _notify_digest(app, d.notify, name, aid, dg)
                    dg["sent"] = True
                except Exception as e:  # noqa: BLE001 - recorded with the check
                    summary["errors"] += 1
                    notes.append(f"notify: {e}")
                store.audit(ws, user.username if user else None, "automation_fired", t.api_name, None,
                            {"automation": aid, "name": name, "digest": True, "findings": len(dg["findings"])})
                store.record_activity(ws, aid, name, automation["owner"], run_id, [{
                    "kind": "digest", "state": "done" if dg["sent"] else "failed", "type": t.api_name,
                    "detail": {"headline": dg["headline"], "summary": dg["summary"], "findings": len(dg["findings"]),
                               "error": "" if dg["sent"] else notes[-1]}}])
            return finish("partial" if summary["errors"] else "done", "; ".join([dg["headline"], *notes]))
        if d.trigger.kind == "threshold":
            return _check_threshold(app, store, ws, automation, d, engine, stages, visible, run_id, summary, finish)
        kind = d.trigger.kind
        now = _members(engine, stages[-1]["sql"], t, d.trigger.watch)
        if now is None:
            return finish("failed", f"the set holds more than {MAX_MEMBERS:,} objects: narrow it with filters")
        summary["members"] = len(now)
        before = store.automation_members(ws, aid)
        store.replace_automation_members(ws, aid, now)
        if before is None:
            return finish("baseline", f"{len(now):,} objects are in the set now: " + {
                "enters_set": "objects that enter it from the next check on fire it",
                "leaves_set": "objects that leave it from the next check on fire it",
                "changes": f"changes of {', '.join(d.trigger.watch)} from the next check on fire it"}[kind])
        if kind == "leaves_set":
            fired = sorted(k for k in before if k not in now)
        elif kind == "changes":
            fired = [k for k in now if k in before and before[k] != now[k]]
        else:
            fired = [k for k in now if k not in before]
        summary["entered"] = len(fired)
        if not fired:
            return finish("done")

        # the objects, as the owner sees them (edits laid over), and masked for messages; an object that left
        # the set is read from all of its type's (a deleted one has no title)
        some = fired[:MAX_ACT]
        pk = ontology.q(t.primary_key)
        of = ontology.object_view(t) if kind == "leaves_set" else stages[-1]["sql"]
        cols, rows = engine.query(f"SELECT * FROM ({of}) AS r WHERE CAST(r.{pk} AS VARCHAR) IN "
                                  f"({', '.join(ontology.lit(k) for k in some)})")
        edits, _ = objects_api._edits(ctx, t, some)
        at = cols.index(t.primary_key)
        masked = {str(r[at]): ontology.to_object(t, cols, r, False, edits.get(str(r[at]))) for r in rows}
        summary["objects"] = [{"key": k, "title": masked[k]["title"] if k in masked else None} for k in some]
        problems: list[str] = []
        owner = user.username if user else None

        def facts(k: str) -> dict:
            if kind == "changes":
                return {"changed": [{"property": p, "before": x, "after": y}
                                    for p, x, y in zip(d.trigger.watch, before[k], now[k]) if x != y]}
            return {"gone": True} if k not in masked else {}

        word = FIRED[kind]
        activity = [{"kind": word, "state": "done", "type": t.api_name, "key": o["key"], "title": o["title"],
                     "detail": facts(o["key"])} for o in summary["objects"]]
        if d.action is not None:
            here = [k for k in some if k in masked]  # an object deleted since can't be acted on
            results = _act(ctx, engine, store, ws, t, d.action, name, aid, here, owner, problems)
            for row in activity:
                if row["key"] in results:
                    row.update(kind="action", detail={**row["detail"], **results[row["key"]]},
                               state="failed" if results[row["key"]].get("error") else "done")
            if kind == "changes":  # what it changed itself isn't a change to fire on
                after = _members(engine, object_sets.compile(s, objects_api._visible(ctx), user)[-1]["sql"], t,
                                 d.trigger.watch) or {}
                store.replace_automation_members(ws, aid, {k: after[k] if k in results and k in after else v
                                                           for k, v in now.items()})
            summary["errors"] = sum(1 for r in results.values() if r.get("error"))
            summary["acted"] = len(results) - summary["errors"]
        if len(fired) > len(some):  # the rest are counted: not listed, nor acted on
            activity.append({"kind": word, "state": "done", "type": t.api_name,
                             "detail": {"count": len(fired) - len(some), "more": True}})
        if d.notify is not None:
            problem = ""
            try:
                _notify(app, d.notify, name, aid, t, summary, word)
            except Exception as e:  # noqa: BLE001 - recorded with the check
                summary["errors"] += 1
                problem = f"notify: {e}"
                problems.append(problem)
            for row in activity:
                row["detail"]["notified"] = not problem
                if problem and row["kind"] != "action":
                    row["state"], row["detail"]["error"] = "failed", problem
        store.record_activity(ws, aid, name, automation["owner"], run_id, activity)
        store.audit(ws, owner, "automation_fired", t.api_name, None,
                    {"automation": aid, "name": name, "trigger": kind, "entered": len(fired), "acted": summary["acted"],
                     "errors": summary["errors"]})
        more = f"; {len(fired) - len(some):,} more {word} (only the first {MAX_ACT} are acted on)" \
            if len(fired) > len(some) else ""
        state = "partial" if summary["errors"] else "done"
        if d.action is not None and summary["errors"] and not summary["acted"]:
            state = "failed"
        return finish(state, ("; ".join(problems[:3]) + more).strip("; "))
    except Refused as e:
        return finish("failed", f"It can't run: {e}")
    except (object_sets.SetError, ValueError) as e:
        return finish("failed", f"The set can't be read: {e}")
    except (HTTPException, StoreError, ontology.CheckFailed, LookupError) as e:
        return finish("failed", _detail(e))
    except Exception as e:  # noqa: BLE001 - a check never stops the worker; it's recorded
        log.exception("automation %s", aid)
        return finish("failed", f"{type(e).__name__}: {e}")
    finally:
        if engine is not None:
            engine.close()


def _act(ctx, engine, store, ws, t, effect: ActionEffect, name: str, aid: int, keys: list[str], owner,
         problems: list[str]) -> dict[str, dict]:
    """Apply the action (or action function) to each object, as the owner: what was done to each, by key
    ({action, reason, values or changes, error}; sensitive values masked)."""
    from fastapi import HTTPException

    from . import ontology
    from .api import functions as functions_api, ontology as objects_api

    user = ctx.state.user
    reason = effect.reason.strip() or f"Entity Guard “{name}”"

    def refused(problem: str, label: str = "") -> dict[str, dict]:  # none of them
        problems.append(problem)
        return {k: {"action": label or effect.name, "reason": reason, "error": problem} for k in keys}

    results: dict[str, dict] = {}
    if effect.kind == "action":
        try:
            a, values = objects_api._checked_action(t, effect.name, effect.values, reason, user)
        except objects_api._ActionRefused as e:
            return refused(f"{effect.name}: {e}")
        if a.kind == "create":
            return refused(f"{a.label or a.api_name} makes a new object: a guard runs actions on the objects found")
        shown = {p: (ontology.MASK if p != "to" and t.prop(p).sensitive else v) for p, v in values.items()}
        for k in keys:
            results[k] = {"action": a.label or a.api_name, "reason": reason, "values": shown}
            try:
                objects_api._apply_action(ctx, engine, store, t, a, values, k, reason, {"automation": aid})
            except (StoreError, HTTPException, ontology.CheckFailed, objects_api._ActionRefused) as e:
                problems.append(f"{k}: {_detail(e)}")
                results[k]["error"] = _detail(e)
        return results

    try:
        f, code = functions_api._published_def(ctx, effect.name)
    except HTTPException as e:
        return refused(_detail(e))
    if f.kind != "action" or f.on != t.api_name:
        return refused(f"{f.name} isn't an action function on {t.api_name}", f.label)
    if not ontology.allows(user, f.allowed, False):
        return refused(f"its owner may not run {f.label or f.name}", f.label)
    visible = objects_api._visible(ctx)
    for k in keys:
        results[k] = {"action": f.label or f.name, "reason": reason}
        try:
            obj = functions_api._object(ctx, engine, t.api_name, k)
            edits, _ = functions_api._run_action(ctx, engine, f, code, obj, effect.values)
            grouped: dict[tuple, dict] = defaultdict(dict)
            for e in edits:
                grouped[(e["type"], e["key"])][e["property"]] = e["value"]
            for (et, ek), values in grouped.items():
                store.apply_edit(ws, et, ek, f"fn:{f.name}", values, reason, owner)
            store.audit(ws, owner, "function_action", t.api_name, k, {
                "function": f.name, "module": f.module, "params": effect.values, "reason": reason,
                "objects": len(grouped), "edits": len(edits), "automation": aid})
            results[k] |= {"change_count": len(edits), "changes": [
                {**e, "value": ontology.MASK if visible[e["type"]].prop(e["property"]).sensitive else e["value"]}
                for e in edits[:MAX_CHANGES]]}
        except (HTTPException, StoreError) as e:
            results[k]["error"] = _detail(e)
            if len(problems) < 3:
                problems.append(f"{k}: {_detail(e)}")
    return results


CURRENT_TRIGGERS = ("enters_set", "changes")  # their set's objects are what they act on


def current_plan(ctx, engine, d: AutomationDef, name: str, stages, t) -> dict:
    """What running the action on the objects in the set now would do, with the owner's access:
    {label, kind, values (sensitive ones masked), members, todo (those that don't have the values yet), keys (the
    first MAX_ACT of them)}. Refused when it can't be run so."""
    from fastapi import HTTPException

    from . import ontology
    from .api import functions as functions_api, ontology as objects_api

    if d.action is None:
        raise Refused("it has no action: it only notifies")
    if d.trigger.kind not in CURRENT_TRIGGERS:
        raise Refused("only a guard on objects that enter a set or change can run on its current objects")
    q, lit, user = ontology.q, ontology.lit, ctx.state.user
    todo = "TRUE"
    if d.action.kind == "action":
        reason = d.action.reason.strip() or f"Entity Guard “{name}”"
        try:
            a, values = objects_api._checked_action(t, d.action.name, d.action.values, reason, user)
        except objects_api._ActionRefused as e:
            raise Refused(f"{d.action.name}: {e}") from None
        if a.kind == "create":
            raise Refused(f"{a.label or a.api_name} makes a new object")
        label, kind = a.label or a.api_name, a.kind
        shown = {p: (ontology.MASK if p != "to" and t.prop(p).sensitive else v) for p, v in values.items()}
        if kind == "edit" and values:  # an object that has every value already is left alone
            todo = " OR ".join(f"CAST(r.{q(p)} AS VARCHAR) IS DISTINCT FROM "
                               f"{'NULL' if v is None else lit(str(v))}" for p, v in values.items())
    else:
        try:
            f, _ = functions_api._published_def(ctx, d.action.name)
        except HTTPException as e:
            raise Refused(_detail(e)) from None
        if f.kind != "action" or f.on != t.api_name:
            raise Refused(f"{f.name} isn't an action function on {t.api_name}")
        if not ontology.allows(user, f.allowed, False):
            raise Refused(f"its owner may not run {f.label or f.name}")
        label, kind, shown = f.label or f.name, "function", d.action.values
    pk, sql = q(t.primary_key), stages[-1]["sql"]
    _, counts = engine.query(f"SELECT COUNT(DISTINCT r.{pk}), COUNT(DISTINCT CASE WHEN {todo} THEN r.{pk} END) "
                             f"FROM ({sql}) AS r")
    _, rows = engine.query(f"SELECT DISTINCT CAST(r.{pk} AS VARCHAR) AS k FROM ({sql}) AS r "
                           f"WHERE r.{pk} IS NOT NULL AND ({todo}) ORDER BY k LIMIT {MAX_ACT}")
    return {"label": label, "kind": kind, "values": shown, "members": int(counts[0][0]), "todo": int(counts[0][1]),
            "keys": [r[0] for r in rows]}


def preview_current(app, automation: dict) -> dict:
    """``current_plan`` of a guard as it is now, for its page to confirm."""
    from . import object_sets
    from .api import ontology as objects_api
    from .api.deps import CatalogPaths

    d = AutomationDef.model_validate(automation["automation"])
    ctx = owner_context(app, automation["owner"])
    visible = objects_api._visible(ctx)
    engine = objects_api._Engine(CatalogPaths(app.state.settings.workspace, app.state.settings.catalog_dir))
    try:
        stages = object_sets.compile(d.trigger.set, visible, ctx.state.user)
        missing = [x for x in object_sets.link_tables(d.trigger.set, visible) if x not in engine.tables]
        if missing:
            raise Refused(f"{', '.join(missing)} isn't built yet: run its pipeline")
        t = visible[stages[-1]["type"]]
        return {**current_plan(ctx, engine, d, automation["name"], stages, t), "type": t.api_name, "limit": MAX_ACT}
    finally:
        engine.close()


def _run_current(ctx, engine, store, ws: str, automation: dict, d: AutomationDef, stages, t, run_id: int,
                 summary: dict, finish, by: str | None) -> dict:
    """The guard's action on the objects in its set now (the first MAX_ACT without the action's values), recorded as
    a check and in the activity. It sends no notification, and what the next check compares with stays as it was,
    but for the objects acted on: other changes since the last check still fire."""
    from . import object_sets, ontology
    from .api import ontology as objects_api

    aid, name = automation["id"], automation["name"]
    owner = ctx.state.user.username if ctx.state.user else None
    plan = current_plan(ctx, engine, d, name, stages, t)
    now = _members(engine, stages[-1]["sql"], t, d.trigger.watch)
    if now is None:
        return finish("failed", f"the set holds more than {MAX_MEMBERS:,} objects: narrow it with filters")
    summary["members"] = len(now)
    before = store.automation_members(ws, aid)
    keys = [k for k in plan["keys"] if k in now]
    results: dict[str, dict] = {}
    problems: list[str] = []
    if keys:
        pk = ontology.q(t.primary_key)
        cols, rows = engine.query(f"SELECT * FROM ({stages[-1]['sql']}) AS r WHERE CAST(r.{pk} AS VARCHAR) IN "
                                  f"({', '.join(ontology.lit(k) for k in keys)})")
        edits, _ = objects_api._edits(ctx, t, keys)
        at = cols.index(t.primary_key)
        titles = {str(r[at]): ontology.to_object(t, cols, r, False, edits.get(str(r[at])))["title"] for r in rows}
        summary["objects"] = [{"key": k, "title": titles.get(k)} for k in keys]
        results = _act(ctx, engine, store, ws, t, d.action, name, aid, keys, owner, problems)
    acted = {k for k, r in results.items() if not r.get("error")}
    summary["acted"], summary["errors"] = len(acted), len(results) - len(acted)
    after = _members(engine, object_sets.compile(d.trigger.set, objects_api._visible(ctx),
                                                 ctx.state.user)[-1]["sql"], t, d.trigger.watch) or {}
    store.replace_automation_members(ws, aid, {**(now if before is None else before),
                                               **{k: after.get(k, now[k]) for k in acted}})
    if results:
        store.record_activity(ws, aid, name, automation["owner"], run_id, [
            {"kind": "action", "state": "failed" if results[o["key"]].get("error") else "done", "type": t.api_name,
             "key": o["key"], "title": o["title"], "detail": {**results[o["key"]], "current": True}}
            for o in summary["objects"]])
        store.audit(ws, owner, "automation_fired", t.api_name, None,
                    {"automation": aid, "name": name, "trigger": "current", "by": by, "entered": 0,
                     "acted": summary["acted"], "errors": summary["errors"]})
    note = f"Run on its current objects: {len(acted):,} of {plan['members']:,} changed"
    if had := plan["members"] - plan["todo"]:
        note += f"; {had:,} had the values already"
    if left := plan["todo"] - len(keys):
        note += f"; {left:,} more to do (at most {MAX_ACT} at a time)"
    state = "done" if not summary["errors"] else "partial" if acted else "failed"
    return finish(state, "; ".join([note, *problems[:3]]))


def _members(engine, sql: str, t, watch: list[str]) -> dict[str, list] | None:
    """The objects of a set now, by key, each with its watched properties' values as text; None when there are
    too many. A long value is kept as its start and a hash."""
    from . import ontology

    q = ontology.q
    cols = "".join(f", CAST(r.{q(p)} AS VARCHAR)" for p in watch)
    _, rows = engine.query(f"SELECT DISTINCT CAST(r.{q(t.primary_key)} AS VARCHAR){cols} FROM ({sql}) AS r "
                           f"WHERE r.{q(t.primary_key)} IS NOT NULL ORDER BY ALL LIMIT {MAX_MEMBERS + 1}")
    if len(rows) > MAX_MEMBERS:
        return None

    def short(v):
        return v if v is None or len(v) <= 200 else v[:80] + "…" + hashlib.sha256(v.encode()).hexdigest()[:16]

    return {r[0]: [short(v) for v in r[1:]] for r in rows}


OP_WORDS = {"gt": "above", "gte": "at least", "lt": "below", "lte": "at most"}


def _check_threshold(app, store, ws: str, automation: dict, d: AutomationDef, engine, stages, visible, run_id: int,
                     summary: dict, finish) -> dict:
    """Measure the set now: it fires when the value crosses the line, not at every check it stays past it."""
    from . import ontology

    aid, name, th = automation["id"], automation["name"], d.trigger.threshold
    types = [visible[st["type"]] for st in stages]
    t, m = types[-1], measures_of(types[-1], [th.measure])[0]
    _, rows = engine.query(digest_sql(stages, types, th.measure, ""))
    value = rows[0][2] if rows else None
    if value is None and m.agg in ADDITIVE:
        value = 0
    value = None if value is None else float(value)
    prev = next((r["threshold"] for r in store.automation_runs(ws, aid, 100)
                 if r["state"] in ("baseline", "done", "partial") and r.get("threshold")), None)
    label, shown, line = m.label or m.api_name, ontology.show_metric(m, value), ontology.show_metric(m, th.value)
    scale = 100 if m.format == "percent" else 1  # the line is typed as it is shown: 5 is 5%
    met = th.met(None if value is None else value * scale)
    if scale != 1:
        line = ontology.show_metric(m, th.value / scale)
    text = f"{label} is {shown}, {'' if met else 'not '}{OP_WORDS[th.op]} {line}"
    summary["threshold"] = {"value": value, "met": met, "text": text}
    if prev is None:
        return finish("baseline", f"{text}: it fires when it " + ("gets there again" if met else "gets there"))
    if not met or prev["met"]:
        return finish("done", text)
    summary["entered"] = 1
    problem = ""
    try:
        fields = {"Guard": name, "Crossed": text}
        if d.notify.message.strip():
            fields = {"Message": d.notify.message.strip(), **fields}
        _fire(app, d.notify, name, aid, fields, d.notify.message.strip() or text)
    except Exception as e:  # noqa: BLE001 - recorded with the check
        summary["errors"], problem = 1, f"notify: {e}"
    store.record_activity(ws, aid, name, automation["owner"], run_id, [{
        "kind": "threshold", "state": "failed" if problem else "done", "type": t.api_name,
        "detail": {"headline": text, "notified": not problem, "error": problem}}])
    store.audit(ws, automation["owner"], "automation_fired", t.api_name, None,
                {"automation": aid, "name": name, "trigger": "threshold", "value": value})
    return finish("partial" if problem else "done", "; ".join(x for x in (text, problem) if x))


FIRED = {"enters_set": "entered", "leaves_set": "left", "changes": "changed"}  # what happened to its objects


def _fire(app, effect: NotifyEffect, name: str, aid: int, fields: dict, line: str) -> None:
    channels = app.state.alert_store.snapshot()["channels"]
    targets = effect.channels or list(channels)
    event = {"id": uuid.uuid4().hex[:12], "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "source": "automation", "rule_id": f"automation:{aid}", "rule": name, "severity": effect.severity,
             "fields": fields, "line": line}
    app.state.alerts.fire(event, {c: channels[c] for c in targets if c in channels})


def _notify(app, effect: NotifyEffect, name: str, aid: int, t, summary: dict, word: str) -> None:
    titles = [str(o["title"] if o["title"] not in (None, "") else o["key"]) for o in summary["objects"]]
    shown = ", ".join(titles[:20]) + (f" and {summary['entered'] - 20:,} more" if summary["entered"] > 20 else "")
    fields = {"Guard": name, word.capitalize(): f"{summary['entered']:,} {t.plural or t.api_name}", "Objects": shown}
    if effect.message.strip():
        fields = {"Message": effect.message.strip(), **fields}
    if summary["acted"] or summary["errors"]:
        fields["Action"] = f"applied to {summary['acted']:,}" + (f", {summary['errors']:,} failed"
                                                                  if summary["errors"] else "")
    what = {"entered": "entered the set", "left": "left the set", "changed": "changed"}[word]
    _fire(app, effect, name, aid, fields, effect.message.strip() or f"{summary['entered']} objects {what}")


# ------------------------------------------------------------ insight digest
MAX_SEGMENTS = 50  # segments measured per metric
MAX_FINDINGS = 8  # findings in one digest
OUTLIER_Z = 2.0
ADDITIVE = ("count", "count_distinct", "sum")  # a total is the sum of its segments' (and no objects is 0)


def measures_of(t, names: list[str]):
    """The digest's metrics of type ``t`` (a count of objects for ""); SetError for an unknown one."""
    from . import object_sets
    from .ontology import Metric

    out = []
    for n in names:
        if n:
            out.append(object_sets.metric_of(t, n))
        else:
            out.append(Metric(api_name="objects", label=t.plural or f"{t.api_name} objects", agg="count"))
    return out


def digest_sql(stages, stage_types, name: str, segment_by: str) -> str:
    """One metric ("" the count of objects) in total, or (``segment_by``) per segment, the largest first."""
    from . import object_sets

    return object_sets.aggregate_sql(stages, stage_types, group_by=segment_by, bucket="none", split_by="",
                                     metric="count", prop="", order="value_desc",
                                     limit=MAX_SEGMENTS if segment_by else 1, measure=name)


def _segment_set(s: ObjectSet, stage_types, segment_by: str, value: str | None, m) -> dict:
    """The objects behind a finding: the set, the segment (on the step it belongs to) and the metric's filters
    (a ratio: its numerator's: the part it counts)."""
    from . import object_sets

    out = s.model_dump(mode="json")
    last = len(stage_types) - 1

    def add(at: int, filters: list[dict]) -> None:
        if filters:
            (out["filters"] if at == 0 else out["steps"][at - 1]["filters"]).extend(filters)

    if segment_by and value is not None:
        tname, prop = segment_by.split(".", 1) if "." in segment_by else (None, segment_by)
        at = max(i for i, t in enumerate(stage_types) if t.api_name == tname) if tname else last
        add(at, [{"property": prop, "op": "is_null", "value": None}] if value == object_sets.EMPTY
            else [{"property": prop, "op": "in", "value": [value]}])
    t = stage_types[last]
    fm = m
    if m.agg == "ratio":
        fm = next((x for x in t.metrics if x.api_name == m.numerator), None)
    if fm is not None and m.api_name != "objects":
        add(last, [f.model_dump(mode="json") for f in fm.filters])
    return out


def _change(before, now) -> float | None:
    """The change in percent (None when it can't be said: no value, or from 0)."""
    if before is None or now is None:
        return None
    if before == 0:
        return None if now == 0 else float("inf")
    return (float(now) - float(before)) / abs(float(before)) * 100


def digest(engine, s: ObjectSet, stages, stage_types, dd: Digest, prev: dict | None) -> dict:
    """Measure the digest now, and what stands out against ``prev`` (the last digest's values; None for the first)."""
    from . import ontology

    t = stage_types[-1]
    metrics = measures_of(t, dd.measures)
    pk = ontology.q(t.primary_key)
    members = int(engine.query(f"SELECT count(DISTINCT r.{pk}) FROM ({stages[-1]['sql']}) AS r")[1][0][0])
    values: dict[str, dict] = {}
    for name, m in zip(dd.measures, metrics):
        _, rows = engine.query(digest_sql(stages, stage_types, name, ""))
        total = rows[0][2] if rows else None
        if total is None and m.agg in ADDITIVE:
            total = 0
        segs: dict[str, float | None] = {}
        if dd.segment_by:
            _, rows = engine.query(digest_sql(stages, stage_types, name, dd.segment_by))
            segs = {str(g): (None if v is None else float(v)) for g, _s, v, _n in rows}
        values[m.api_name] = {"label": m.label or m.api_name, "total": None if total is None else float(total),
                              "shown": ontology.show_metric(m, total), "segments": segs}
    findings: list[dict] = []
    seg_word = dd.segment_by.split(".")[-1].replace("_", " ") if dd.segment_by else ""
    for name, m in zip(dd.measures, metrics):
        now, label = values[m.api_name], m.label or m.api_name
        before = (prev or {}).get("values", {}).get(m.api_name)

        def found(kind: str, segment: str | None, b, n, score: float, text: str) -> None:
            findings.append({"measure": name, "label": label, "kind": kind, "segment": segment,
                             "before": b, "now": n, "score": round(min(score, 1000.0), 2), "text": text,
                             "set": _segment_set(s, stage_types, dd.segment_by, segment, m)})

        def moved(b, n) -> str:
            ch = _change(b, n)
            pct = "new" if ch == float("inf") else f"{ch:+.0f}%"
            return f"{ontology.show_metric(m, b)} → {ontology.show_metric(m, n)} ({pct})"

        if before is not None:
            ch = _change(before.get("total"), now["total"])
            if ch is not None and abs(ch) >= dd.threshold:
                found("up" if ch > 0 else "down", None, before.get("total"), now["total"], abs(ch),
                      f"{label} {'up' if ch > 0 else 'down'}: {moved(before.get('total'), now['total'])}")
            old = before.get("segments", {})
            for g, v in now["segments"].items():
                if g not in old:
                    if v and m.agg in ADDITIVE and old:
                        found("new", g, None, v, dd.threshold, f"{label}: new in {seg_word} {g}: "
                                                               f"{ontology.show_metric(m, v)}")
                    continue
                ch = _change(old[g], v)
                if ch is None or abs(ch) < dd.threshold:
                    continue
                # a big change in a tiny segment says little: weigh it by its part of the total's move (additive)
                weight = 1.0
                if m.agg in ADDITIVE and before.get("total"):
                    weight = min(1.0, abs((v or 0) - (old[g] or 0)) / max(abs(before["total"]), 1e-9) * 5)
                if weight < 0.05:
                    continue
                found("up" if ch > 0 else "down", g, old[g], v, abs(ch) * weight,
                      f"{label} {'up' if ch > 0 else 'down'} in {seg_word} {g}: {moved(old[g], v)}")
            for g in old:
                if g not in now["segments"] and old[g] and m.agg in ADDITIVE and len(now["segments"]) < MAX_SEGMENTS:
                    found("gone", g, old[g], None, dd.threshold, f"{label}: none left in {seg_word} {g} "
                                                                 f"(was {ontology.show_metric(m, old[g])})")
        nums = [v for v in now["segments"].values() if v is not None]
        if m.agg not in ADDITIVE and len(nums) >= 4:
            mean = sum(nums) / len(nums)
            sd = (sum((x - mean) ** 2 for x in nums) / len(nums)) ** 0.5
            for g, v in now["segments"].items():
                if v is None or not sd:
                    continue
                z = (v - mean) / sd
                if abs(z) >= OUTLIER_Z:
                    found("outlier", g, mean, v, abs(z) * 20,
                          f"{label} in {seg_word} {g} is {ontology.show_metric(m, v)}, far "
                          f"{'above' if z > 0 else 'below'} the others (average {ontology.show_metric(m, mean)})")
    findings.sort(key=lambda f: -f["score"])
    findings = findings[:MAX_FINDINGS]
    plural = t.plural or f"{t.api_name} objects"
    if prev is None:
        headline = f"First digest: {members:,} {plural}; changes show from the next one"
    elif findings:
        headline = f"{len(findings)} {'thing stands' if len(findings) == 1 else 'things stand'} out"
    else:
        headline = "Nothing stands out"
    return {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "type": t.api_name,
            "members": members, "segment_by": dd.segment_by, "values": values, "findings": findings,
            "headline": headline, "summary": "", "previous": (prev or {}).get("at"), "sent": False}


def _ai_summary(app, t, name: str, dg: dict) -> tuple[str, str]:
    """AI Assist's few sentences about a digest: (summary, a note when there is none). Only for types open to AI
    Assist; only the digest's aggregates go to Claude."""
    from . import object_assist
    from .ai_assist import AiAssistError

    if not t.ai:
        return "", ""
    try:
        return object_assist.write_digest(app.state.ai_assist.get(), name, dg), ""
    except AiAssistError as e:
        return "", f"no AI summary: {e}"


def _notify_digest(app, effect: NotifyEffect, name: str, aid: int, dg: dict) -> None:
    fields: dict[str, str] = {}
    if effect.message.strip():
        fields["Message"] = effect.message.strip()
    if dg["summary"]:
        fields["Summary"] = dg["summary"]
    if dg["findings"]:
        fields["Stands out"] = "\n".join(f"• {f['text']}" for f in dg["findings"])
    fields["Now"] = " · ".join(f"{v['label']}: {v['shown']}" for v in dg["values"].values())
    fields["Guard"] = f"{name}: InsightIQ → Entity Guard (/insightiq/entity-guard/{aid}) opens the objects"
    _fire(app, effect, name, aid, fields, f"{name}: {dg['headline']}")


def next_check(d: AutomationDef, last: dict | None) -> datetime | None:
    """When an automation is checked next: now when it never was, else its schedule after the last check."""
    from .pipelines.cron import Cron, CronError

    if not last or not last.get("started"):
        return datetime.now(timezone.utc)
    try:
        return Cron.parse(d.trigger.schedule).next_after(datetime.fromisoformat(last["started"]), "UTC")
    except (CronError, ValueError):
        return None


class AutomationRunner:
    """Starts due checks of enabled automations (every ``TICK_SECONDS``) and runs them one at a time."""

    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="prooflix-automations")
        self.lock = threading.Lock()
        self.queued: set[tuple[str, int]] = set()
        self._stop = threading.Event()
        self._watcher: threading.Thread | None = None

    @staticmethod
    def _workspace(app) -> str:
        return str(Path(app.state.workspace.root).resolve())

    def is_running(self, app, aid: int) -> bool:
        return (self._workspace(app), aid) in self.queued

    def request(self, app, aid: int, by: str | None = None, current: bool = False) -> bool:
        """Queue a check (``current``: its action on the objects in its set now); False when one is already queued or
        running."""
        key = (self._workspace(app), aid)
        with self.lock:
            if key in self.queued:
                return False
            self.queued.add(key)
        self.pool.submit(self._run, app, key, by, current)
        return True

    def _run(self, app, key, by, current=False) -> None:
        try:
            store = store_for(app.state.settings)
            a = store.get_automation(key[0], key[1]) if store else None
            if a is not None and not self._stop.is_set():
                check(app, a, by, current)
        except Exception as e:  # noqa: BLE001 - the worker keeps going
            log.warning("automation %s: %s", key[1], e)
        finally:
            with self.lock:
                self.queued.discard(key)

    def tick(self, app) -> None:
        store = store_for(app.state.settings)
        if store is None:
            return
        ws = self._workspace(app)
        autos = [a for a in store.list_automations(ws) if a["enabled"]]
        if not autos:
            return
        last = {r["automation"]: r for r in store.automation_runs(ws)}
        now = datetime.now(timezone.utc)
        for a in autos:
            try:
                d = AutomationDef.model_validate(a["automation"])
            except ValueError:
                continue
            due = next_check(d, last.get(a["id"]))
            if due is not None and due <= now:
                self.request(app, a["id"])

    def start(self, app) -> None:
        if self._watcher is not None:
            return

        def loop():
            self._stop.wait(20)
            while not self._stop.is_set():
                try:
                    self.tick(app)
                except Exception as e:  # noqa: BLE001 - the watcher keeps going
                    log.warning("automations: %s", e)
                self._stop.wait(TICK_SECONDS)

        self._watcher = threading.Thread(target=loop, name="prooflix-automations", daemon=True)
        self._watcher.start()

    def stop(self) -> None:
        self._stop.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
