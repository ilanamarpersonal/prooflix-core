"""The workers of distributed runs, seen from the server: one worker (a Spark application of its own) per root run.

``PipelineExecutor`` hands a Python task over with ``run_task`` and waits. The first task of a root run starts the
worker; the run's other tasks, its sub-pipelines' included, use the same one; ``finish`` ends it with the run.

The worker (``worker.py``) calls the server, never the other way round (``api/worker.py``): it registers, asks for the
next call, sends log lines and a heartbeat, and reports each call's result. The rules that keep data right:

- A worker that is silent for ``LOST_SECONDS``, or whose pod ended, is lost. Its Job is deleted and its tasks go to a new
  worker only **once its pod is gone**, so an old attempt can never write beside a new one.
- A lost worker's token stops working at once: only the current attempt can report.
- A lost worker gets one replacement per task, on top of the task's own retries; not when it ran out of memory.

Everything here runs on the server's event loop; calls to Kubernetes and file work run in threads.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from . import code_package
from .compute import ComputeConfig, ComputeError, Profile, executor_template, spark_env
from .engine.runners import check_entrypoint
from .kube import KubeError, NotConfigured
from .kube_jobs import WorkerState
from .pipelines.models import PipelineSpec
from .pipelines.workspace import Workspace
from .runs.models import Run, RunCompute
from .tasks import is_platform

log = logging.getLogger(__name__)

LOST_SECONDS = 60  # without a heartbeat
STOP_SECONDS = 30  # a stopped task's time to end by itself
START_SECONDS = 300  # from the pod running to the worker registering
BROKEN_SECONDS = 60  # an image that can't be pulled may be a hiccup
WATCH_SECONDS = 3.0
POLL_SECONDS = 20.0  # a worker's question for the next call waits this long
MAX_LINE = 10_000
# of the server's environment, what the workspace's Spark runtime needs too (its infra/config.py)
PASSED_ON = ("PROOFLIX_UC_URI", "PROOFLIX_UC_TOKEN", "PROOFLIX_UC_CATALOG", "PROOFLIX_LAKEHOUSE")

Log = Callable[[str], None]


class Launcher(Protocol):
    def start(self, name: str, run_id: str, profile: Profile, boot_token: str) -> None: ...
    def state(self, name: str) -> WorkerState: ...
    def last_words(self, name: str) -> list[str]: ...
    def delete(self, name: str) -> None: ...
    def gone(self, name: str) -> bool: ...
    def leftovers(self) -> list[str]: ...


class RemoteTaskError(Exception):
    """A task failed in its worker; the text already names the exception."""


class WorkerLost(Exception):
    def __init__(self, message: str, again: bool = True):
        super().__init__(message)
        self.again = again  # another worker may do better


class BadToken(Exception):
    pass


class NotAllowed(Exception):
    """A worker asked for something its run doesn't name; the message says what to do."""


@dataclass
class Call:
    """One attempt of a task."""

    request: dict[str, Any]
    log: Log
    connections: frozenset[str]
    id: str = field(default_factory=lambda: secrets.token_hex(8))
    result: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())
    ended: asyncio.Event = field(default_factory=asyncio.Event)
    cancelled: bool = False


@dataclass
class Worker:
    name: str
    group: "Group"
    token: str = ""  # hashed; the boot token until it registers
    registered: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())
    calls: dict[str, Call] = field(default_factory=dict)
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    ended: asyncio.Event = field(default_factory=asyncio.Event)  # its pod is gone
    stop: bool = False
    seen: float = 0.0
    last_seq: int = 0
    watcher: asyncio.Task | None = None


@dataclass
class Group:
    """A root run and its worker."""

    run: Run
    profile: Profile
    max_executors: int
    info: RunCompute
    logs: set[Log] = field(default_factory=set)  # tasks waiting for the worker
    package: code_package.CodePackage | None = None
    worker: Worker | None = None
    starting: asyncio.Task | None = None
    count: int = 0
    slot: bool = False
    finished: bool = False

    def say(self, message: str) -> None:
        if message != self.info.message:
            self.info.message = message
            for each in list(self.logs):
                each(message)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class RunWorkers:
    def __init__(self, launcher: Launcher, config: ComputeConfig, workspace: Workspace, *, namespace: str, image: str,
                 max_workers: int = 1, start_date: str | None = None,
                 connections: Callable[[str], dict | None] | None = None):
        self.launcher, self.config, self.workspace = launcher, config, workspace
        self.namespace, self.image = namespace, image
        self.max_workers, self.start_date, self.connections = max_workers, start_date, connections
        self._slots = asyncio.Semaphore(max_workers)
        self._groups: dict[str, Group] = {}
        self._tokens: dict[str, Worker] = {}
        self._background: set[asyncio.Task] = set()
        self._swept: asyncio.Task | None = None
        self._closing = asyncio.Event()

    # --------------------------------------------------------- for the executor
    async def prepare(self, run: Run, log_line: Log) -> None:
        """Have the run's worker ready (its waiting doesn't count towards a task's timeout)."""
        await self._ready(self._group(run), log_line)

    async def run_task(self, run: Run, spec: PipelineSpec, task_key: str, attempt: int, project: Path, entrypoint: str,
                       params: dict[str, Any], log_line: Log) -> Any:
        if not is_platform(entrypoint):
            check_entrypoint(project / "src", entrypoint)  # the worker checks it again
        group = self._group(run)
        named = frozenset(_strings(params)) | frozenset(spec.connections)
        request = {
            "entrypoint": entrypoint, "parameters": params, "attempt": attempt, "task_key": task_key,
            "run_id": run.id, "root_run_id": group.run.id, "pipeline": run.pipeline,
            "project": project.resolve().relative_to(self.workspace.root.resolve()).as_posix(),
        }
        replaced = False
        while True:
            worker = await self._ready(group, log_line)
            call = Call(request, log_line, named)
            worker.calls[call.id] = call
            worker.wake.set()
            try:
                return await call.result
            except WorkerLost as e:
                if replaced or not e.again:
                    raise RemoteTaskError(str(e)) from None
                replaced = True
                log_line(f"{e}. Starting the task again in a new worker")
            except asyncio.CancelledError:
                # a new attempt may only start when this one has really ended
                await asyncio.shield(self._spawn(self._stop_call(worker, call)))
                raise

    def finish(self, run_id: str) -> None:
        """The root run ended: end its worker. Returns at once; the slot is free when the pod is gone."""
        group = self._groups.pop(run_id, None)
        if group is not None:
            group.finished = True
            self._spawn(self._finish(group))

    def close(self) -> None:
        """The server is stopping. It takes no requests any more, so workers can't be told: their pods are deleted at
        once (which gives task code a moment to end)."""
        self._closing.set()

    async def shutdown(self) -> None:
        for run_id in list(self._groups):
            self.finish(run_id)
        if self._background:
            await asyncio.wait(set(self._background), timeout=STOP_SECONDS + 15)

    # ------------------------------------------------------------ groups
    def _group(self, run: Run) -> Group:
        root = run.root_run_id or run.id
        group = self._groups.get(root)
        if group is None:
            raise ComputeError("This run's worker isn't set up")  # open() comes first: an engine bug otherwise
        run.compute = group.run.compute = group.info  # the root run shows it too when only a sub-pipeline needs it
        return group

    def open(self, run: Run, spec: PipelineSpec) -> None:
        """Called when a root run starts. Nothing is created until a task needs the worker."""
        name, most = self._choice(spec)
        chosen, profile = self.config.profile(name)
        limit = min(most, profile.max_executors) if most is not None else profile.max_executors
        self._groups[run.id] = Group(run, profile, limit, RunCompute(profile=chosen, max_executors=limit))

    def _choice(self, spec: PipelineSpec) -> tuple[str | None, int | None]:
        """The root pipeline's own profile; without one, the largest that the pipelines it calls name."""
        if spec.compute is not None:
            return spec.compute.profile, spec.compute.max_executors
        order = list(self.config.profiles)
        defs = self.workspace.load_all()
        best: tuple[str | None, int | None] = (None, None)
        seen: set[str] = set()
        todo = list(spec.sub_pipelines)
        while todo:
            pid = todo.pop()
            child = defs[pid].spec if pid in defs else None
            if pid in seen or child is None:
                continue
            seen.add(pid)
            todo += child.sub_pipelines
            mine = child.compute
            if mine is not None:
                self.config.profile(mine.profile)  # an unknown name is an error, not the default
                if best[0] is None or order.index(mine.profile) > order.index(best[0]):
                    best = (mine.profile, mine.max_executors)
        return best

    # ------------------------------------------------------------ starting
    async def _ready(self, group: Group, log_line: Log) -> Worker:
        group.logs.add(log_line)
        replaced = False
        try:
            while True:
                try:
                    if group.worker is not None and not group.worker.stop:
                        return await asyncio.shield(group.worker.registered)
                    if group.starting is None or group.starting.done():
                        group.starting = self._spawn(self._start(group))
                    return await asyncio.shield(group.starting)
                except WorkerLost as e:  # before it took a task
                    if replaced or not e.again:
                        raise RemoteTaskError(str(e)) from None
                    replaced = True
                    log_line(f"{e}. Starting another one")
        finally:
            group.logs.discard(log_line)

    async def _start(self, group: Group) -> Worker:
        if group.worker is not None:
            await group.worker.ended.wait()
        await self._sweep()
        if not group.slot:
            if self._slots.locked():
                group.info.state = "waiting"
                n = self.max_workers
                group.say(f"Waiting for compute: {n} run{' uses' if n == 1 else 's use'} workers now, the most allowed "
                          "(PROOFLIX_MAX_WORKERS)")
            await self._slots.acquire()
            group.slot = True
            if group.finished:
                self._release(group)
                raise asyncio.CancelledError
        if group.package is None:
            group.package = await asyncio.to_thread(code_package.build, self.workspace.root, self.workspace.projects())
            self._check_folders(group.package)
        group.count += 1
        boot = secrets.token_urlsafe(32)
        worker = Worker(f"prooflix-run-{group.run.id}-{group.count}", group, _hash(boot), seen=time.monotonic())
        # nobody may be waiting any more when it fails: don't report the exception as unhandled
        worker.registered.add_done_callback(lambda f: f.cancelled() or f.exception())
        group.info.state, group.info.worker = "starting", worker.name
        group.say(f"Starting a worker ({group.info.profile}, up to {group.max_executors} executors)"
                  if group.max_executors else f"Starting a worker ({group.info.profile})")
        try:
            await asyncio.to_thread(self.launcher.start, worker.name, group.run.id, group.profile, boot)
        except (KubeError, NotConfigured) as e:
            raise RemoteTaskError(f"The worker can't be started: {e}") from None
        self._tokens[worker.token] = worker
        group.worker = worker
        worker.watcher = self._spawn(self._watch(worker))
        return await worker.registered

    def _check_folders(self, package: code_package.CodePackage) -> None:
        for link, target in package.links.items():
            if link.rsplit("/", 1)[-1] == "data" and not self.config.on_volume(Path(target)):
                raise ComputeError(f"The data lake folder {target} isn't on a volume that workers mount: choose a folder "
                                   "on the shared volume in the Workspace tab, or set dataLake.volume in the Helm chart")

    async def _sweep(self) -> None:
        """Before the first worker: remove those of an earlier server process, and wait until they are gone."""
        if self._swept is None or (self._swept.done() and (self._swept.cancelled() or self._swept.exception())):
            self._swept = self._spawn(self._remove_leftovers())
        await asyncio.shield(self._swept)

    async def _remove_leftovers(self) -> None:
        try:
            for name in await asyncio.to_thread(self.launcher.leftovers):
                log.warning("Removing the worker %s of an earlier server process", name)
                await self._remove(name)
        except (KubeError, NotConfigured) as e:
            raise RemoteTaskError(f"The worker can't be started: {e}") from None

    # ------------------------------------------------------------ watching and ending
    async def _watch(self, worker: Worker) -> None:
        group = worker.group
        started = time.monotonic()
        ran_at = broken_at = None
        while True:
            await asyncio.sleep(WATCH_SECONDS)
            if worker.stop:
                return  # _end takes over
            now = time.monotonic()
            silent = now - worker.seen
            try:
                state = await asyncio.to_thread(self.launcher.state, worker.name)
            except (KubeError, NotConfigured) as e:
                log.warning("Can't see the worker %s: %s", worker.name, e)
                state = None  # the heartbeat decides
            if worker.stop:
                return
            if state is not None and state.phase == "ended":
                lost = WorkerLost(f"The run's worker stopped: {state.message}", again=not state.out_of_memory)
                if state.out_of_memory:
                    lost = WorkerLost(f"The run's worker ran out of memory ({group.profile.driver.memory}): choose a "
                                      "larger compute profile for the pipeline (compute: profile)", again=False)
                await self._last_words(worker)
                return await self._end(worker, lost, grace=0)
            if worker.registered.done():
                if state is not None and state.phase == "missing":
                    return await self._end(worker, WorkerLost("The run's worker disappeared"), grace=0)
                if silent > LOST_SECONDS:
                    lost = WorkerLost(f"The run's worker hasn't answered for {LOST_SECONDS} seconds")
                    return await self._end(worker, lost, grace=0)
                continue
            if state is None:
                continue
            if state.phase == "running":
                ran_at = ran_at or now
                if now - ran_at > START_SECONDS:
                    lost = WorkerLost(f"The worker runs but didn't reach the server at {self.config.server_url} within "
                                      f"{START_SECONDS // 60} minutes")
                    return await self._end(worker, lost, grace=0)
            elif state.broken:
                broken_at = broken_at or now
                group.say(f"The worker can't start: {state.message}")
                if now - broken_at > BROKEN_SECONDS:
                    lost = WorkerLost(f"The worker can't start: {state.message}", again=False)
                    return await self._end(worker, lost, grace=0)
            elif state.phase == "missing" and now - started < 30:
                pass  # the Job was only just created
            else:
                group.info.state = "waiting"
                group.say(f"Waiting for compute: {state.message}")

    async def _last_words(self, worker: Worker) -> None:
        """What the worker itself printed at the end says why it stopped: put it in its tasks' logs."""
        try:
            lines = await asyncio.to_thread(self.launcher.last_words, worker.name)
        except (KubeError, NotConfigured) as e:
            log.warning("Can't read the output of the worker %s: %s", worker.name, e)
            return
        for each in {c.log for c in worker.calls.values() if not c.ended.is_set()} or list(worker.group.logs):
            for line in ["The worker's last output:", *lines] if lines else []:
                each(f"  {line}"[:MAX_LINE])

    async def _end(self, worker: Worker, error: Exception, grace: float) -> None:
        """Stop a worker, wait until its pod is gone, then give its calls their error."""
        if worker.stop:
            await worker.ended.wait()
            return
        worker.stop = True
        worker.wake.set()
        end = time.monotonic() + grace
        while time.monotonic() < end and not self._closing.is_set():  # it stops Spark and leaves by itself
            try:
                if (await asyncio.to_thread(self.launcher.state, worker.name)).phase in ("ended", "missing"):
                    break
            except (KubeError, NotConfigured):
                pass
            await asyncio.sleep(min(1.0, WATCH_SECONDS))
        self._tokens.pop(worker.token, None)
        await self._remove(worker.name)
        group = worker.group
        group.info.executors = 0
        if group.worker is worker:
            group.worker = None
        worker.ended.set()
        if not worker.registered.done():
            worker.registered.set_exception(error)
        for call in worker.calls.values():
            call.ended.set()
            if not call.result.done():
                call.result.set_exception(error)

    async def _remove(self, name: str) -> None:
        """Delete a worker and wait until its pod is gone, however long that takes: a machine that lost its network
        may still be writing, and a second worker beside it could write the same rows twice."""
        warned = time.monotonic()
        while True:
            try:
                await asyncio.to_thread(self.launcher.delete, name)
                if await asyncio.to_thread(self.launcher.gone, name):
                    return
            except (KubeError, NotConfigured) as e:
                log.warning("Can't remove the worker %s yet: %s", name, e)
            if time.monotonic() - warned > 120:
                log.warning("The worker %s is still there: if its machine is gone for good, delete the node or the pod", name)
                warned = time.monotonic()
            await asyncio.sleep(min(1.0, WATCH_SECONDS))

    async def _stop_call(self, worker: Worker, call: Call) -> None:
        call.cancelled = True
        worker.wake.set()
        if worker.group.finished or worker.stop:
            await call.ended.wait()
            return
        waits = [asyncio.create_task(e.wait()) for e in (call.ended, self._closing)]
        await asyncio.wait(waits, timeout=STOP_SECONDS, return_when=asyncio.FIRST_COMPLETED)
        for w in waits:
            w.cancel()
        if not call.ended.is_set():
            if not self._closing.is_set():
                call.log(f"The task didn't stop within {STOP_SECONDS} seconds: ending its worker")
            await self._end(worker, WorkerLost("The run's worker was ended with another task that didn't stop"), grace=0)
        worker.calls.pop(call.id, None)

    async def _finish(self, group: Group) -> None:
        if group.worker is not None:
            await self._end(group.worker, RemoteTaskError("The run ended"), grace=STOP_SECONDS)
        elif group.starting is not None and not group.starting.done():
            group.starting.cancel()
            await asyncio.wait({group.starting})
            if group.worker is not None:
                await self._end(group.worker, RemoteTaskError("The run ended"), grace=0)
        self._release(group)
        group.info.state, group.info.message = "ended", ""

    def _release(self, group: Group) -> None:
        if group.slot:
            group.slot = False
            self._slots.release()

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.get_running_loop().create_task(coro)
        self._background.add(task)

        def done(t: asyncio.Task) -> None:
            self._background.discard(t)
            if not t.cancelled() and (e := t.exception()) is not None:
                log.debug("Worker task ended with %s", e)  # whoever waits for it gets the exception

        task.add_done_callback(done)
        return task

    # ------------------------------------------------------------ for the worker's routes (api/worker.py)
    def worker_of(self, token: str) -> Worker:
        worker = self._tokens.get(_hash(token))
        if worker is None:
            raise BadToken
        return worker

    def register(self, token: str) -> dict:
        """The worker's first call: its boot token, which the Job shows, is replaced by one only it knows."""
        worker = self.worker_of(token)
        if worker.registered.done() or worker.stop:
            raise BadToken
        fresh = secrets.token_urlsafe(32)
        del self._tokens[worker.token]
        worker.token = _hash(fresh)
        self._tokens[worker.token] = worker
        worker.seen = time.monotonic()
        group = worker.group
        group.info.state, group.info.message = "running", ""
        worker.registered.set_result(worker)
        env = {k: os.environ[k] for k in PASSED_ON if os.environ.get(k)}
        if self.start_date:
            env["PROOFLIX_START_DATE"] = self.start_date
        env |= spark_env(group.profile, group.max_executors, self.config, self.namespace, self.image)
        return {
            "token": fresh, "run_id": group.run.id, "sha256": group.package.sha256, "links": group.package.links,
            "projects": list(group.package.projects), "env": env, "start_date": self.start_date,
            "executor_template": (executor_template(self.config, group.run.id, worker.name)
                                  if group.profile.executor is not None else None),
        }

    def package_of(self, worker: Worker) -> bytes:
        return worker.group.package.data

    async def next_call(self, worker: Worker, have: list[str]) -> dict:
        """The next call for this worker, waiting for one. ``have``: those it got, so a lost answer is sent again."""
        end = time.monotonic() + POLL_SECONDS
        while True:
            worker.wake.clear()
            if worker.stop:
                return {"stop": True}
            for call in worker.calls.values():
                if call.id not in have and not call.ended.is_set():
                    if call.cancelled:  # never started: nothing to wait for
                        call.ended.set()
                        continue
                    return {"stop": False, "call": {"id": call.id, **call.request}}
            left = end - time.monotonic()
            if left <= 0:
                return {"stop": False}
            try:
                await asyncio.wait_for(worker.wake.wait(), left)
            except TimeoutError:
                pass

    def heartbeat(self, worker: Worker, seq: int, logs: dict[str, list[str]], progress: dict[str, int]) -> dict:
        worker.seen = time.monotonic()
        self._take_logs(worker, seq, logs)
        info = worker.group.info
        for key in ("executors", "tasks_running", "tasks_done", "tasks_total"):
            if isinstance(progress.get(key), int):
                setattr(info, key, max(0, progress[key]))
        return {"stop": worker.stop, "cancel": [c.id for c in worker.calls.values() if c.cancelled and not c.ended.is_set()]}

    def report(self, worker: Worker, call_id: str, seq: int, logs: dict[str, list[str]], output: Any,
               error: str | None) -> None:
        worker.seen = time.monotonic()
        self._take_logs(worker, seq, logs)
        call = worker.calls.get(call_id)
        if call is None or call.ended.is_set():
            return  # said before: its answer was lost on the way
        call.ended.set()
        if not call.result.done():
            if error is not None:
                call.result.set_exception(RemoteTaskError(error))
            else:
                call.result.set_result(output)

    def connection(self, worker: Worker, call_id: str, name: str) -> dict:
        call = worker.calls.get(call_id)
        if call is None or call.ended.is_set() or name not in call.connections:
            raise NotAllowed(f"this task doesn't name the connection '{name}': pass it as a parameter, or list it under "
                             "connections: in the pipeline")
        found = self.connections(name) if self.connections is not None else None
        if found is None:
            raise NotAllowed(f"no database connection named '{name}' (define it in the Ingestion tab)")
        return found

    @staticmethod
    def _take_logs(worker: Worker, seq: int, logs: dict[str, list[str]]) -> None:
        if seq <= worker.last_seq:
            return  # sent again because the answer was lost
        worker.last_seq = seq
        for call_id, lines in logs.items():
            call = worker.calls.get(call_id)
            if call is not None:
                for line in lines:
                    call.log(str(line)[:MAX_LINE])


def _strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)
