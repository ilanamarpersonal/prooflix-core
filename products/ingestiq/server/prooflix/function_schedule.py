"""Scheduled read functions: computed for every object of their type on a cron schedule, values stored.

A published read function with ``schedule="0 2 * * *"`` (cron, UTC; it must return a number, text or a
yes/no) is run by the server on that schedule, and once as soon as it is published. Each run reads the
type's objects in batches of ``BATCH`` (one isolated function process per batch, ``object_functions.run``)
and stores every value in the object model's database (``prooflix_function_value``), replacing the last
run's. The function's column in object sets, search results and Studio tables then shows the stored value
at once, and Studio tables can sort by it.

- **The system's access**: a run reads every published type, sensitive values always masked (as for AI
  Assist), so a stored value never carries what a viewer may not see. Viewers still see only the objects
  and types their own access allows: the value is shown with its object.
- **Bounded**: at most ``MAX_OBJECTS`` objects per run (a bigger type fails with a clear message: give the
  value to a pipeline instead); each batch has the usual limits of a function run.
- **One run at a time**, on a worker thread; admins can start one now (Object Model → Functions). Runs are
  recorded (``prooflix_function_run``) with how many objects got a value and how many failed.
"""

from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from . import object_changes, object_functions as fx
from .ontology_store import StoreError, store_for

log = logging.getLogger(__name__)

BATCH = 100  # objects per function process (each run may read 500 objects)
MAX_OBJECTS = 100_000  # objects one scheduled run computes
TICK_SECONDS = 30


class _System:
    """What the object API's helpers read from a request, for runs nobody started: no signed-in user."""

    def __init__(self, app):
        self.app = app
        self.state = SimpleNamespace(user=None)


def _number(value) -> float | None:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    return None


def scheduled(app) -> list[tuple[fx.FunctionDef, str]]:
    """The published read functions with a schedule, with their module's code."""
    from .api import functions as functions_api

    return [(f, m["code"]) for m in functions_api.published(_System(app)).values() for f in m["functions"]
            if f.kind == "read" and f.schedule]


def next_run(f: fx.FunctionDef, last: dict | None) -> datetime | None:
    """When a scheduled function runs next: now when it never ran, else its schedule after the last start."""
    from .pipelines.cron import Cron, CronError

    if not last or not last.get("started"):
        return datetime.now(timezone.utc)
    try:
        return Cron.parse(f.schedule).next_after(datetime.fromisoformat(last["started"]), "UTC")
    except (CronError, ValueError):
        return None


class FunctionScheduler:
    """Starts due runs of scheduled functions (checked every ``TICK_SECONDS``) and runs them one at a time."""

    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="prooflix-fn-schedule")
        self.lock = threading.Lock()
        self.running: set[tuple[str, str]] = set()  # (workspace, function) queued or running
        self._stop = threading.Event()
        self._watcher: threading.Thread | None = None

    @staticmethod
    def _workspace(app) -> str:
        return str(Path(app.state.workspace.root).resolve())

    def is_running(self, app, name: str) -> bool:
        return (self._workspace(app), name) in self.running

    def request(self, app, f: fx.FunctionDef, code: str, by: str | None = None) -> bool:
        """Queue a run of a scheduled function; False when one is already queued or running."""
        key = (self._workspace(app), f.name)
        with self.lock:
            if key in self.running:
                return False
            self.running.add(key)
        self.pool.submit(self._run_safely, app, f, code, by, key)
        return True

    def _run_safely(self, app, f, code, by, key) -> None:
        try:
            run(app, f, code, by, stop=self._stop)
        except Exception as e:  # noqa: BLE001 - recorded in the run, the worker keeps going
            log.warning("scheduled function %s: %s", f.name, e)
        finally:
            with self.lock:
                self.running.discard(key)

    def tick(self, app) -> None:
        store = store_for(app.state.settings)
        if store is None:
            return
        fns = scheduled(app)
        if not fns:
            return
        runs = store.function_runs(self._workspace(app))
        now = datetime.now(timezone.utc)
        for f, code in fns:
            due = next_run(f, runs.get(f.name))
            if due is not None and due <= now and not self.is_running(app, f.name):
                self.request(app, f, code)

    def start(self, app) -> None:
        if self._watcher is not None:
            return

        def loop():
            self._stop.wait(15)
            while not self._stop.is_set():
                try:
                    self.tick(app)
                except Exception as e:  # noqa: BLE001 - the watcher keeps going
                    log.warning("function scheduler: %s", e)
                self._stop.wait(TICK_SECONDS)

        self._watcher = threading.Thread(target=loop, name="prooflix-fn-scheduler", daemon=True)
        self._watcher.start()

    def stop(self) -> None:
        self._stop.set()
        self.pool.shutdown(wait=False, cancel_futures=True)


def run(app, f: fx.FunctionDef, code: str, by: str | None = None, stop: threading.Event | None = None) -> dict:
    """Compute a scheduled function for every object of its type and store the values. Returns the run's
    summary ({state, objects, errors, detail}); also recorded in the database."""
    from . import ontology
    from .api import functions as functions_api, ontology as objects_api
    from .api.deps import CatalogPaths

    settings = app.state.settings
    store = store_for(settings)
    if store is None:
        raise StoreError("scheduled functions need the object model's database (PROOFLIX_DATABASE_URL)")
    ws = str(Path(app.state.workspace.root).resolve())
    run_id = store.start_function_run(ws, f.name, f.module, f.on, by)
    done, errors, first_error = 0, 0, ""
    engine = None

    def finish(state: str, detail: str) -> dict:
        store.finish_function_run(run_id, state, done, errors, detail)
        return {"state": state, "objects": done, "errors": errors, "detail": detail}

    try:
        types = objects_api._published(Path(app.state.workspace.root))
        t = types.get(f.on)
        if t is None:
            return finish("failed", f"{f.on} isn't a published object type")
        object_changes.attach(types.values(), store, ws)
        engine = objects_api._Engine(CatalogPaths(settings.workspace, settings.catalog_dir))
        # the system's reads: every published type, sensitive values always masked
        reader = functions_api._Reader(_System(app), engine, types, lambda _t: False)
        view = f"({ontology.object_view(t)}) AS v"
        total = int(engine.query(f"SELECT count(*) FROM {view}")[1][0][0])
        if total > MAX_OBJECTS:
            return finish("failed", f"{f.on} has {total:,} objects: a scheduled function computes at most "
                                    f"{MAX_OBJECTS:,} (compute this value in a pipeline instead)")
        rows_out: list[tuple[str, str | None, float | None]] = []
        for offset in range(0, total, BATCH):
            if stop is not None and stop.is_set():
                return finish("cancelled", "the server stopped")
            cols, rows = engine.query(f"SELECT * FROM {view} ORDER BY {ontology.q(t.primary_key)} "
                                      f"LIMIT {BATCH} OFFSET {offset}")
            objs = reader.objects(t, cols, rows)
            try:
                results, _ = fx.run(f.module, code, [{"function": f.name, "kind": "read", "object": o}
                                                     for o in objs], reader.serve)
            except fx.FunctionError as e:
                results = [{"error": str(e)} for _ in objs]
            for o, res in zip(objs, results):
                if "error" in res:
                    errors += 1
                    first_error = first_error or f"{o['key']}: {res['error']}"
                    continue
                value = res.get("value")
                rows_out.append((str(o["key"]), json.dumps(value, default=str), _number(value)))
                done += 1
        store.replace_function_values(ws, f.name, t.api_name, rows_out)
        state = "done" if not errors else ("failed" if not done else "partial")
        return finish(state, first_error[:500])
    except (StoreError, ontology.CheckFailed) as e:
        return finish("failed", str(e))
    finally:
        if engine is not None:
            engine.close()
