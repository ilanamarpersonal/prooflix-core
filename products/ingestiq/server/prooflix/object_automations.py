"""Entity Guard (internally: automations): when objects enter an object set, notify channels and/or run an action on each of them.

A guard (InsightIQ → Act → Entity Guard; called an automation in the code, API and tables) has a **trigger** and one or two **effects**:

- **Trigger, objects enter a set**: an object set (a type, filters, links followed: ``object_sets``) checked
  on a cron schedule (UTC; every 5 minutes by default) and on **Check now**. Each check lists the keys of
  the set's last step and compares them with the last check's (``prooflix_automation_member``): the
  objects new in it *entered*. The first check (and the first after the trigger changes) only takes note
  of the objects already there, so creating "accounts with a negative balance" doesn't fire for every one
  of them. Filters see actions' edits: each step's view has the type's edited values laid over the table's
  (``object_sets.compile(views=...)``), so an action that sets ``status = frozen`` makes the object enter
  "frozen accounts" at the next check, as a pipeline changing the table does.
- **Notify**: an alert to Notifications channels (Settings & Management → Notifications: email, Slack,
  Teams, webhook; none chosen: all of them) through the alert engine (``alerts.py``, ``source:
  "automation"``) with the automation's name, its message, how many objects entered and their titles.
  Sensitive values are never sent: titles are masked as for someone who may not see them.
- **Run an action**: an action of the type or a published action function, with fixed values, applied to
  each object that entered (at most ``MAX_ACT`` per check; the rest are counted). It runs **as the
  automation's owner**, with the owner's access as it is at that moment (an owner who was disabled, lost
  the Object Model tab or may no longer run the action makes the check fail), recorded as the owner's
  edits with the reason naming the automation, and audited like a person's.

Every check is recorded (``prooflix_automation_run``: objects in the set, entered, acted on, failures)
and a check that fires is audited (``automation_fired``). Checks run one at a time on a worker thread.
"""

from __future__ import annotations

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
DEFAULT_SCHEDULE = "*/5 * * * *"
TICK_SECONDS = 30
SEVERITIES = ("info", "warning", "critical")


# ------------------------------------------------------------ the definition
class Trigger(BaseModel):
    kind: Literal["enters_set"] = "enters_set"
    set: ObjectSet
    schedule: str = Field(DEFAULT_SCHEDULE, max_length=100)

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
        if self.notify is None and self.action is None:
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


def _edited_views(engine, ws: str, store, types: list) -> dict[str, str]:
    """Each type's object view with actions' edits laid over (types without edits keep their view)."""
    import pyarrow as pa

    from .ontology import object_view, q

    views: dict[str, str] = {}
    for i, t in enumerate(types):
        if t.api_name in views:
            continue
        edits = store.type_edits(ws, t.api_name)
        if not edits:
            continue
        base = object_view(t)
        kinds = {r[0]: r[1] for r in engine.conn.execute(f"DESCRIBE SELECT * FROM ({base}) AS v").fetchall()}
        props = sorted({p for e in edits.values() for p in e if p in kinds and p != t.primary_key})
        if not props:
            continue
        keys = list(edits)
        cols = {"__pk": pa.array(keys, pa.string())}

        def text(v):
            return None if v is None else ("true" if v is True else "false" if v is False else str(v))

        for j, p in enumerate(props):
            cols[f"v{j}"] = pa.array([text(edits[k].get(p)) for k in keys], pa.string())
            cols[f"s{j}"] = pa.array([p in edits[k] for k in keys], pa.bool_())
        name = f"prooflix_automation_edits_{i}"
        engine.conn.register(name, pa.table(cols))
        replace = ", ".join(f"CASE WHEN e.s{j} THEN TRY_CAST(e.v{j} AS {kinds[p]}) ELSE v.{q(p)} END AS {q(p)}"
                            for j, p in enumerate(props))
        views[t.api_name] = (f"SELECT v.* REPLACE ({replace}) FROM ({base}) AS v LEFT JOIN {name} AS e "
                             f"ON CAST(v.{q(t.primary_key)} AS VARCHAR) = e.__pk")
    return views


def _detail(e: Exception) -> str:
    return str(getattr(e, "detail", None) or e)


def check(app, automation: dict, by: str | None = None) -> dict:
    """Check one automation now: which objects entered its set since the last check, and its effects on them.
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
                                    summary["errors"], detail, summary["objects"])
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
        views = _edited_views(engine, ws, store, [visible[st["type"]] for st in stages])
        stages = object_sets.compile(s, visible, user, views=views)
        t = visible[stages[-1]["type"]]
        pk = ontology.q(t.primary_key)
        _, rows = engine.query(f"SELECT DISTINCT CAST(r.{pk} AS VARCHAR) FROM ({stages[-1]['sql']}) AS r "
                               f"WHERE r.{pk} IS NOT NULL LIMIT {MAX_MEMBERS + 1}")
        if len(rows) > MAX_MEMBERS:
            return finish("failed", f"the set holds more than {MAX_MEMBERS:,} objects: narrow it with filters")
        now = sorted(r[0] for r in rows)
        summary["members"] = len(now)
        before = store.automation_members(ws, aid)
        store.replace_automation_members(ws, aid, now)
        if before is None:
            return finish("baseline", f"{len(now):,} objects are in the set now: objects that enter it from the "
                                      "next check on fire it")
        entered = [k for k in now if k not in before]
        summary["entered"] = len(entered)
        if not entered:
            return finish("done")

        # the objects, as the owner sees them (edits laid over), and masked for messages
        some = entered[:MAX_ACT]
        cols, rows = engine.query(f"SELECT * FROM ({stages[-1]['sql']}) AS r WHERE CAST(r.{pk} AS VARCHAR) IN "
                                  f"({', '.join(ontology.lit(k) for k in some)})")
        edits, _ = objects_api._edits(ctx, t, some)
        at = cols.index(t.primary_key)
        masked = {str(r[at]): ontology.to_object(t, cols, r, False, edits.get(str(r[at]))) for r in rows}
        summary["objects"] = [{"key": k, "title": masked[k]["title"] if k in masked else None} for k in some]
        problems: list[str] = []
        owner = user.username if user else None

        if d.action is not None:
            acted, failed = _act(ctx, engine, store, ws, t, d.action, name, aid, some, owner, problems)
            summary["acted"], summary["errors"] = acted, failed
        if d.notify is not None:
            try:
                _notify(app, d.notify, name, aid, t, summary)
            except Exception as e:  # noqa: BLE001 - recorded with the check
                summary["errors"] += 1
                problems.append(f"notify: {e}")
        store.audit(ws, owner, "automation_fired", t.api_name, None,
                    {"automation": aid, "name": name, "entered": len(entered), "acted": summary["acted"],
                     "errors": summary["errors"]})
        more = f"; {len(entered) - len(some):,} more entered (only the first {MAX_ACT} are acted on)" \
            if len(entered) > len(some) else ""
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
         problems: list[str]) -> tuple[int, int]:
    """Apply the action (or action function) to each object, as the owner; (acted, failed)."""
    from fastapi import HTTPException

    from . import ontology
    from .api import functions as functions_api, ontology as objects_api

    user = ctx.state.user
    reason = effect.reason.strip() or f"Entity Guard “{name}”"
    if effect.kind == "action":
        try:
            a, values = objects_api._checked_action(t, effect.name, effect.values, reason, user)
        except objects_api._ActionRefused as e:
            problems.append(f"{effect.name}: {e}")
            return 0, len(keys)
        acted = 0
        for k in keys:
            try:
                store.apply_edit(ws, t.api_name, k, a.api_name, values, reason, owner)
                store.audit(ws, owner, "action", t.api_name, k, {
                    "action": a.api_name, "reason": reason, "automation": aid,
                    "values": {p: (ontology.MASK if t.prop(p).sensitive else v) for p, v in values.items()}})
                acted += 1
            except StoreError as e:
                problems.append(f"{k}: {e}")
        return acted, len(keys) - acted

    try:
        f, code = functions_api._published_def(ctx, effect.name)
    except HTTPException as e:
        problems.append(_detail(e))
        return 0, len(keys)
    if f.kind != "action" or f.on != t.api_name:
        problems.append(f"{f.name} isn't an action function on {t.api_name}")
        return 0, len(keys)
    if not ontology.allows(user, f.allowed, False):
        problems.append(f"its owner may not run {f.label or f.name}")
        return 0, len(keys)
    acted = 0
    for k in keys:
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
            acted += 1
        except (HTTPException, StoreError) as e:
            if len(problems) < 3:
                problems.append(f"{k}: {_detail(e)}")
    return acted, len(keys) - acted


def _notify(app, effect: NotifyEffect, name: str, aid: int, t, summary: dict) -> None:
    channels = app.state.alert_store.snapshot()["channels"]
    targets = effect.channels or list(channels)
    titles = [str(o["title"] if o["title"] not in (None, "") else o["key"]) for o in summary["objects"]]
    shown = ", ".join(titles[:20]) + (f" and {summary['entered'] - 20:,} more" if summary["entered"] > 20 else "")
    fields = {"Guard": name, "Entered": f"{summary['entered']:,} {t.plural or t.api_name}", "Objects": shown}
    if effect.message.strip():
        fields = {"Message": effect.message.strip(), **fields}
    if summary["acted"] or summary["errors"]:
        fields["Action"] = f"applied to {summary['acted']:,}" + (f", {summary['errors']:,} failed"
                                                                  if summary["errors"] else "")
    event = {"id": uuid.uuid4().hex[:12], "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "source": "automation", "rule_id": f"automation:{aid}", "rule": name, "severity": effect.severity,
             "fields": fields, "line": effect.message.strip() or f"{summary['entered']} objects entered the set"}
    app.state.alerts.fire(event, {c: channels[c] for c in targets if c in channels})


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

    def request(self, app, aid: int, by: str | None = None) -> bool:
        """Queue a check; False when one is already queued or running."""
        key = (self._workspace(app), aid)
        with self.lock:
            if key in self.queued:
                return False
            self.queued.add(key)
        self.pool.submit(self._run, app, key, by)
        return True

    def _run(self, app, key, by) -> None:
        try:
            store = store_for(app.state.settings)
            a = store.get_automation(key[0], key[1]) if store else None
            if a is not None and not self._stop.is_set():
                check(app, a, by)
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
