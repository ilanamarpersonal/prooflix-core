"""``prooflix worker``: runs the Python tasks of one distributed run, in a pod of its own (``run_workers.py``).

It gets the workspace's code from the server and unpacks it under ``/work``, with ``data/`` and ``source/`` linked to the
shared volumes, so task code finds everything where it does in the server. The workspace's own Spark runtime then
starts the Spark application, with this pod as its driver, from the settings the server sends.

It leaves by itself, without a last commit, when the server says stop, doesn't know its token any more, or hasn't
answered for a minute: by then the server has given its tasks to somebody else, or will.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import json
import logging
import os
import signal
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import code_package
from .engine.context import TaskContext
from .engine.runners import install_print_capture, load_callable, load_platform, note_workspace_modules, run_python
from .run_workers import LOST_SECONDS
from .tasks import is_platform

log = logging.getLogger("prooflix.worker")

SEND_SECONDS = 1.0  # log lines
HEARTBEAT_SECONDS = 5.0
FAIR_POOL = """<?xml version="1.0"?>
<allocations><pool name="default"><schedulingMode>FAIR</schedulingMode></pool></allocations>
"""  # the tasks of a run share its executors


class Gone(Exception):
    """The server doesn't want this worker any more."""


class Server:
    def __init__(self, url: str, token: str):
        self.url, self.token = url.rstrip("/") + "/api/worker", token
        self.reached = time.monotonic()
        # no proxies from the environment: the server is inside the cluster
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(self, method: str, path: str, body: dict | None = None, timeout: float = 30, raw: bool = False) -> Any:
        """One request, repeated while the server can't be reached; every route may be called twice."""
        data = json.dumps(body).encode() if body is not None else None
        while True:
            req = urllib.request.Request(self.url + path, data=data, method=method, headers={
                "Authorization": f"Bearer {self.token}", "Content-Type": "application/json", "User-Agent": "prooflix-worker"})
            try:
                with self._opener.open(req, timeout=timeout) as res:
                    out = res.read()
                self.reached = time.monotonic()
                return out if raw else json.loads(out)
            except urllib.error.HTTPError as e:
                if e.code == 401:
                    raise Gone("the server doesn't know this worker any more") from None
                if e.code < 500:
                    raise RuntimeError(_detail(e)) from None
                why = f"HTTP {e.code}"
            except (urllib.error.URLError, OSError, ValueError) as e:
                why = str(e)
            if time.monotonic() - self.reached > LOST_SECONDS:
                raise Gone(f"the server hasn't answered for {LOST_SECONDS} seconds ({why})")
            time.sleep(1)


def _detail(e: urllib.error.HTTPError) -> str:
    try:
        return str(json.loads(e.read())["detail"])
    except (OSError, ValueError, KeyError, TypeError):
        return f"HTTP {e.code}"


class RunWorker:
    def __init__(self, server: Server, work: Path):
        self.server, self.work = server, work
        self.code = work / "code"
        self.start_date: datetime | None = None
        self.running: dict[str, TaskContext] = {}
        self.aborts: dict[str, Any] = {}  # call -> how to cancel an async task function
        self.seen: list[str] = []
        self._logs: dict[str, list[str]] = {}
        self._lock = threading.Lock()  # _logs and running
        self._send = threading.Lock()  # one message with a sequence number at a time, in order
        self._seq = 0
        self._shipped: set[str] = set()  # projects whose code the executors have
        self._code_lock = threading.Lock()

    # ------------------------------------------------------------ setting up
    def set_up(self) -> None:
        hello = self.server.call("POST", "/register", {})
        self.server.token = hello["token"]
        data = self.server.call("GET", "/package", timeout=120, raw=True)
        code_package.unpack(data, hello["sha256"], self.code)
        for project in hello["projects"]:
            (self.code / project).mkdir(parents=True, exist_ok=True)
        for link, target in hello["links"].items():
            if Path(target).is_dir():  # source/ may be on no volume: a run that needs it says so
                (self.code / link).symlink_to(target)
            else:
                log.warning("%s (%s) isn't mounted in this worker", link, target)
        os.environ.update(hello["env"])
        self.start_date = datetime.fromisoformat(hello["start_date"]) if hello["start_date"] else None
        pool = self.work / "fair.xml"
        pool.write_text(FAIR_POOL)
        conf = {"spark.scheduler.allocation.file": pool.as_uri()}
        if hello["executor_template"] is not None:
            template = self.work / "executor.json"
            template.write_text(json.dumps(hello["executor_template"]))  # JSON is YAML
            archive = self.work / "code.tar.gz"
            code_package.pack_unpacked(self.code, archive)
            # Spark unpacks it in the executors' working folder, /work: a path such as /work/code/seeds/x.csv is
            # the same file there as here
            conf |= {"spark.archives": f"{archive.as_uri()}#{self.code.name}",
                     "spark.kubernetes.executor.podTemplateFile": str(template),
                     "spark.kubernetes.driver.pod.name": os.environ["PROOFLIX_WORKER_POD_NAME"],
                     "spark.kubernetes.executor.podNamePrefix": os.environ["PROOFLIX_WORKER_POD_NAME"],
                     "spark.driver.host": os.environ["PROOFLIX_WORKER_POD_IP"]}
        self._conf(conf)
        log.info("Ready for run %s, code %s", hello["run_id"], hello["sha256"][:12])

    @staticmethod
    def _conf(more: dict[str, str]) -> None:
        conf = json.loads(os.environ.get("PROOFLIX_SPARK_CONF") or "{}")
        os.environ["PROOFLIX_SPARK_CONF"] = json.dumps(conf | more)

    def _ship_code(self, project: str) -> None:
        """Python functions in Spark run on the executors, which need the project's src/ too."""
        with self._code_lock:
            if project in self._shipped:
                return
            src = self.code / project / "src"
            if src.is_dir():
                archive = self.work / f"src-{len(self._shipped)}.zip"
                with zipfile.ZipFile(archive, "w") as z:
                    for f in sorted(src.rglob("*")):
                        if f.is_file() and "__pycache__" not in f.parts:
                            z.write(f, f.relative_to(src).as_posix())
                if (sc := _spark()) is not None:
                    sc.addPyFile(str(archive))
                else:
                    conf = json.loads(os.environ["PROOFLIX_SPARK_CONF"])
                    files = [f for f in conf.get("spark.submit.pyFiles", "").split(",") if f]
                    self._conf({"spark.submit.pyFiles": ",".join([*files, str(archive)])})
            self._shipped.add(project)

    # ------------------------------------------------------------ the loop
    def run(self) -> None:
        threading.Thread(target=self._guarded, args=(self._heartbeats,), daemon=True, name="heartbeat").start()
        while True:
            answer = self.server.call("POST", "/next", {"have": self.seen})
            if answer["stop"]:
                return
            if call := answer.get("call"):
                self.seen.append(call["id"])
                threading.Thread(target=self._guarded, args=(self._run_call, call), daemon=True,
                                 name=f"task-{call['task_key']}").start()

    @staticmethod
    def _guarded(func, *args) -> None:
        try:
            func(*args)
        except Gone as e:
            leave(str(e))
        except BaseException:
            traceback.print_exc()
            leave("an internal error", code=1)

    def _run_call(self, call: dict) -> None:
        cid = call["id"]
        project = self.code / call["project"]
        ctx = TaskContext(
            run_id=call["run_id"], root_run_id=call["root_run_id"], pipeline=call["pipeline"], task_key=call["task_key"],
            attempt=call["attempt"], workspace=project, workspace_root=self.code, parameters=call["parameters"],
            start_date=self.start_date, _log=functools.partial(self._log, cid),
            _connections=lambda name: self.server.call(
                "GET", f"/calls/{quote(cid, safe='')}/connections/{quote(name, safe='')}"),
        )
        with self._lock:
            self.running[cid] = ctx
        output, error = None, None
        try:
            self._ship_code(call["project"])
            entrypoint = call["entrypoint"]
            # checked here too: only the workspace's functions and the platform tasks (principle 14)
            load = load_platform if is_platform(entrypoint) else load_callable
            func = load(project / "src", entrypoint)
            output = asyncio.run(self._call(cid, func, call["parameters"], ctx))
        except Gone:
            raise
        except asyncio.CancelledError:
            error = "Cancelled"
        except BaseException as e:  # SystemExit from task code too: it must not look like a lost worker
            error = f"{type(e).__name__}: {e}"
        finally:
            note_workspace_modules()
        self._report(cid, output, error)

    async def _call(self, cid: str, func, params: dict, ctx: TaskContext) -> Any:
        if inspect.iscoroutinefunction(func):
            task, loop = asyncio.current_task(), asyncio.get_running_loop()
            self.aborts[cid] = lambda: loop.call_soon_threadsafe(task.cancel)
            try:
                return await run_python(func, params, ctx)
            finally:
                self.aborts.pop(cid, None)

        @functools.wraps(func)
        def tagged(*args, **kwargs):
            if (sc := _spark()) is not None:
                sc.addJobTag(cid)  # belongs to this thread: a stop cancels only this task's jobs
            return func(*args, **kwargs)

        return await run_python(tagged, params, ctx)

    # ------------------------------------------------------------ messages
    def _log(self, cid: str, message: str) -> None:
        with self._lock:
            self._logs.setdefault(cid, []).extend(str(message).splitlines() or [""])

    def _take(self) -> tuple[int, dict[str, list[str]]]:
        self._seq += 1
        with self._lock:
            logs, self._logs = self._logs, {}
        return self._seq, logs

    def _report(self, cid: str, output: Any, error: str | None) -> None:
        with self._send:
            seq, logs = self._take()
            body = {"seq": seq, "logs": logs, "output": output, "error": error[:50_000] if error else error}
            try:
                self.server.call("POST", f"/calls/{quote(cid, safe='')}", body)
            except RuntimeError as e:  # refused, e.g. an output that is too large
                self.server.call("POST", f"/calls/{quote(cid, safe='')}", {**body, "output": None, "error": str(e)})
        with self._lock:
            self.running.pop(cid, None)

    def _heartbeats(self) -> None:
        last = 0.0
        while True:
            time.sleep(SEND_SECONDS)
            if not self._logs and time.monotonic() - last < HEARTBEAT_SECONDS:
                continue
            progress = _progress()
            with self._send:
                seq, logs = self._take()
                answer = self.server.call("POST", "/heartbeat", {"seq": seq, "logs": logs, "progress": progress})
            last = time.monotonic()
            for cid in answer["cancel"]:
                self._cancel(cid)

    def _cancel(self, cid: str) -> None:
        with self._lock:
            ctx, alone = self.running.get(cid), len(self.running) == 1
        if ctx is None:
            return
        ctx._stop.set()  # a looping task sees this and ends
        if abort := self.aborts.get(cid):
            abort()
        if (sc := _spark()) is not None:
            if alone:
                sc.cancelAllJobs()
            else:
                sc.cancelJobsWithTag(cid)

    def stop_tasks(self) -> None:
        with self._lock:
            contexts = list(self.running.values())
        for ctx in contexts:
            ctx._stop.set()


def _spark():
    """The running Spark context, if a task started one."""
    pyspark = sys.modules.get("pyspark")
    sc = pyspark.SparkContext._active_spark_context if pyspark is not None else None
    return sc if getattr(sc, "_jsc", None) is not None else None  # it has none while it starts and once it stopped


def _progress() -> dict[str, int]:
    """Executors and tasks of the active Spark stages, for the Runs screen."""
    sc = _spark()
    if sc is None:
        return {}
    try:
        tracker = sc.statusTracker()
        stages = [s for s in map(tracker.getStageInfo, tracker.getActiveStageIds()) if s is not None]
        executors = 0 if sc.master.startswith("local") else sc._jsc.sc().getExecutorMemoryStatus().size() - 1
        return {"executors": executors, "tasks_running": sum(s.numActiveTasks for s in stages),
                "tasks_done": sum(s.numCompletedTasks for s in stages), "tasks_total": sum(s.numTasks for s in stages)}
    except Exception:  # Spark is stopping, or restarting: no figures this time
        return {}


def leave(why: str, code: int = 0) -> None:
    """End now. Spark gets a moment to remove its executors; Kubernetes removes the rest with this pod."""
    print(f"Leaving: {why}", flush=True)
    stopper = threading.Thread(target=_stop_spark, daemon=True)
    stopper.start()
    stopper.join(10)
    sys.stdout.flush()
    os._exit(code)  # task threads may still be busy: they end with the process, before they can commit


def _stop_spark() -> None:
    try:
        if (sc := _spark()) is not None:
            sc.stop()
    except Exception:
        pass


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    url, token = os.environ.get("PROOFLIX_WORKER_SERVER"), os.environ.pop("PROOFLIX_WORKER_TOKEN", None)
    if not url or not token:
        print("prooflix worker is started by the server, for a run (PROOFLIX_COMPUTE=kubernetes)", file=sys.stderr)
        return 2
    install_print_capture()
    worker = RunWorker(Server(url, token), Path.cwd())

    def terminated(*_):
        worker.stop_tasks()
        threading.Thread(target=leave, args=("the pod is being removed", 143), daemon=True).start()

    signal.signal(signal.SIGTERM, terminated)
    try:
        worker.set_up()
        worker.run()
    except Gone as e:
        leave(str(e))
    leave("the run ended")
    return 0
