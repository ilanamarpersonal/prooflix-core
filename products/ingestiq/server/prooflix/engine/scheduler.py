"""Starts pipeline runs on their cron schedules.

A pipeline with ``schedule:`` in its YAML (and ``enabled: true``, the default) runs
automatically at each time its cron expression matches. The scheduler runs inside
the server: every second it reloads the pipelines, so adding, editing or pausing
a schedule takes effect on the next tick without a restart, and six-field
(seconds) schedules such as ``*/15 * * * * *`` run on time.

- No catch-up: times that passed while the server was down, or before a schedule
  was added or changed, are not run afterwards. Counting starts from then.
- No overlap: if a run of the pipeline is still going when the next one is due, the
  due run is skipped (and recorded as skipped); the one after is tried as usual.
- Scheduled runs are ordinary runs with ``trigger = "schedule"`` and the cron time
  they were due in ``scheduled_for``.

A pipeline with ``continuous: true`` has no schedule: its run lasts until it is stopped. The scheduler
starts it again (``trigger = "continuous"``) when its run fails (after a wait that grows while it keeps
failing) or was ended by a server shutdown or crash, but not after Stop, and not before its first run.

Any other run that a server stop or crash ended is started again once, when the scheduler starts
(``trigger = "resumed"``, ``resumed_from`` = the ended run), with the same parameters: if it was still the
pipeline's latest run and ended less than a day ago. A resumed run that is itself ended starts again the
same way at the next start.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from ..pipelines import Workspace
from ..pipelines.cron import Cron
from ..runs import RunStore
from ..runs.models import Run, RunStatus
from ..runs.store import INTERRUPTED_ERROR
from .executor import SHUTDOWN_ERROR, PipelineExecutor

log = logging.getLogger(__name__)

TICK_SECONDS = 1.0  # schedules can be seconds apart
CONTINUOUS_FIRST_DELAY = 30  # seconds before a failed continuous pipeline starts again
CONTINUOUS_MAX_DELAY = 600  # the wait doubles while it keeps failing, up to this
CONTINUOUS_HEALTHY_SECONDS = 600  # a run that lasted this long resets the wait
RESUME_WITHIN = timedelta(days=1)  # a run a server stop ended longer ago than this is not started again


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class ContinuousState:
    """When a stopped continuous pipeline is started again."""

    last_failed_run: str | None = None  # the run the wait below is for
    delay: float = 0
    retry_at: datetime | None = None


@dataclass
class ScheduleState:
    """What the scheduler knows about one pipeline's schedule."""

    pipeline: str
    signature: tuple[str, str, bool]  # (cron, timezone, enabled); a change restarts the count
    checked_until: datetime  # due times up to here have been handled
    last_run_id: str | None = None
    last_run_at: datetime | None = None  # the cron time of the last scheduled run
    last_skipped_at: datetime | None = None  # the cron time of the last skipped run
    last_error: str | None = None


class Scheduler:
    def __init__(
        self,
        workspace: Workspace,
        executor: PipelineExecutor,
        store: RunStore,
        *,
        tick_seconds: float = TICK_SECONDS,
        clock: Callable[[], datetime] = utcnow,
    ):
        self.workspace = workspace
        self.executor = executor
        self.store = store
        self.tick_seconds = tick_seconds
        self.clock = clock
        self.states: dict[str, ScheduleState] = {}
        self.continuous: dict[str, ContinuousState] = {}
        self._task: asyncio.Task | None = None

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        """Start ticking in the background. Must be called on the event loop."""
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="scheduler")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    def stopped_by_server(self, run: Run) -> bool:
        """Whether a server shutdown (cancelled) or crash (left running, failed at start) ended the run."""
        return (run.status == RunStatus.CANCELLED and run.error == SHUTDOWN_ERROR) or (
            run.status == RunStatus.FAILED and run.error == INTERRUPTED_ERROR
        )

    def resume_interrupted(self) -> list[str]:
        """Start again, once, each pipeline whose latest run a server stop ended. Returns the new runs' ids.

        Continuous pipelines are left to ``tick`` (they start again on their own); a run that ended more than a
        day ago, or that a later run of its pipeline came after, is left as it is.
        """
        now = self.clock()
        started: list[str] = []
        for pid, definition in self.workspace.load_all().items():
            if not definition.valid or definition.spec is None or definition.spec.continuous:
                continue
            runs = self.store.list(pipeline=pid, root_only=True, limit=1)
            last = runs[0] if runs else None
            if last is None or not self.stopped_by_server(last):
                continue
            if last.ended_at and now - last.ended_at > RESUME_WITHIN:
                continue
            try:
                run = self.executor.start(pid, last.parameters, trigger="resumed", triggered_by=last.triggered_by,
                                          resumed_from=last.id)
            except Exception as exc:  # the pipeline changed since (a parameter removed, say): leave it ended
                log.warning("Could not start %s again after the server stop: %s", pid, exc)
                continue
            log.info("Started %s again (run %s) after the server stop ended run %s", pid, run.id, last.id)
            started.append(run.id)
        return started

    async def _loop(self) -> None:
        try:
            self.resume_interrupted()
        except Exception:
            log.exception("Starting interrupted runs again failed")
        while True:
            try:
                self.tick()
            except Exception:  # one bad tick (e.g. a file being written) must not stop scheduling
                log.exception("Scheduler tick failed")
            await asyncio.sleep(self.tick_seconds)

    # ------------------------------------------------------------ one tick
    def _is_running(self, pipeline_id: str) -> bool:
        return any(not r.status.terminal for r in self.store.list(pipeline=pipeline_id, root_only=True, limit=50))

    def _keep_running(self, pid: str, now: datetime) -> str | None:
        """Start a continuous pipeline again unless it runs, was stopped by hand, or never ran.

        It restarts after a failure (waiting longer each time: 30 s, doubling up to 10 minutes) and after
        the server stopped (its run was interrupted or cancelled by the shutdown); Stop leaves it stopped
        until it is started again. A run that lasted 10 minutes resets the wait.
        """
        runs = self.store.list(pipeline=pid, root_only=True, limit=5)
        if not runs or any(not r.status.terminal for r in runs):
            return None
        last = runs[0]
        if last.status == RunStatus.CANCELLED and not self.stopped_by_server(last):
            return None  # stopped by hand
        if last.status not in (RunStatus.FAILED, RunStatus.CANCELLED):
            return None  # a continuous task that returned on its own: it was told to stop
        lasted = (last.ended_at - last.started_at).total_seconds() if last.ended_at and last.started_at else 0
        state = self.continuous.setdefault(pid, ContinuousState())
        if last.id != state.last_failed_run:
            state.last_failed_run = last.id
            restarted_soon = last.status == RunStatus.FAILED and lasted < CONTINUOUS_HEALTHY_SECONDS
            state.delay = min(state.delay * 2, CONTINUOUS_MAX_DELAY) if restarted_soon and state.delay else (
                CONTINUOUS_FIRST_DELAY if last.status == RunStatus.FAILED else 0)
            state.retry_at = (last.ended_at or now) + timedelta(seconds=state.delay)
        if state.retry_at and now < state.retry_at:
            return None
        try:
            run = self.executor.start(pid, trigger="continuous")
        except Exception as exc:
            log.warning("Could not start continuous pipeline %s again: %s", pid, exc)
            state.retry_at = now + timedelta(seconds=CONTINUOUS_MAX_DELAY)
            return None
        log.info("Started continuous pipeline %s again (run %s, after %s)", pid, run.id, last.status.value)
        return run.id

    def tick(self) -> list[str]:
        """Start the runs that are due now. Returns the ids of the runs started."""
        now = self.clock()
        started: list[str] = []
        seen: set[str] = set()
        for pid, definition in self.workspace.load_all().items():
            if definition.valid and definition.spec and definition.spec.continuous:
                if (rid := self._keep_running(pid, now)) is not None:
                    started.append(rid)
                continue
            schedule = definition.spec.schedule if definition.valid and definition.spec else None
            if schedule is None:
                continue
            seen.add(pid)
            signature = (schedule.cron, schedule.timezone, schedule.enabled)
            state = self.states.get(pid)
            if state is None or state.signature != signature:
                # new or changed schedule: count from now, don't catch up
                previous = state
                state = ScheduleState(pid, signature, checked_until=now)
                if previous is not None:  # keep the history across edits
                    state.last_run_id, state.last_run_at = previous.last_run_id, previous.last_run_at
                    state.last_skipped_at = previous.last_skipped_at
                self.states[pid] = state
                continue
            if not schedule.enabled:
                state.checked_until = now
                continue
            due = Cron.parse(schedule.cron).next_after(state.checked_until, schedule.timezone)
            if due > now:
                continue
            state.checked_until = now  # only the latest due time runs; no backlog
            if self._is_running(pid):
                state.last_skipped_at = due
                log.info("Skipped the scheduled run of %s due at %s: the previous run is still going", pid, due)
                continue
            try:
                run = self.executor.start(pid, trigger="schedule", scheduled_for=due)
            except Exception as exc:  # e.g. the pipeline became invalid between load and start
                state.last_error = str(exc)
                log.warning("Could not start the scheduled run of %s: %s", pid, exc)
                continue
            state.last_run_id, state.last_run_at, state.last_error = run.id, due, None
            started.append(run.id)
            log.info("Started scheduled run %s of %s (due %s)", run.id, pid, due)
        for pid in set(self.states) - seen:  # schedule removed or pipeline deleted
            del self.states[pid]
        return started

    # ------------------------------------------------------------ status
    def next_run(self, pipeline_id: str, cron: str, tz: str, enabled: bool) -> datetime | None:
        if not enabled:
            return None
        state = self.states.get(pipeline_id)
        after = state.checked_until if state and state.signature == (cron, tz, enabled) else self.clock()
        return Cron.parse(cron).next_after(max(after, self.clock()), tz)
