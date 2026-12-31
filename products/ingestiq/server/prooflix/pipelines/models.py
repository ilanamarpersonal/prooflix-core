"""Pydantic models for the pipeline YAML format.

A pipeline file lives at ``<workspace>/pipelines/<pipeline_id>.yaml``. The file
name (without extension) is the pipeline id that other pipelines use to call it.

Example::

    name: Daily orders
    parameters:
      run_date: "2026-01-01"        # short form: a default value
      tenant_id:                    # long form: a typed declaration (see parameters.py)
        type: identifier
        default: tenant1
        required: true
    tasks:
      - key: ingest
        type: pipeline
        pipeline: ingest_orders
        parameters:
          run_date: ${params.run_date}
      - key: notify
        type: shell
        depends_on: [ingest]
        command: echo "rows=${tasks.ingest.output.row_count}"
    outputs:
      rows: ${tasks.ingest.output.row_count}
    schedule:                 # optional: run automatically
      cron: "0 2 * * *"       # minute hour day-of-month month day-of-week
      timezone: UTC
      enabled: true           # false pauses the schedule
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .cron import Cron, CronError, zone
from .parameters import ParameterSpec, check_names, normalize_declarations

PIPELINE_ID_PATTERN = r"^[a-z0-9][a-z0-9_\-]*$"
# Task keys are identifiers so they can be referenced as ${tasks.<key>.output}.
TASK_KEY_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]*$"
ENTRYPOINT_PATTERN = r"^[A-Za-z_][\w.]*:[A-Za-z_]\w*$"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TaskBase(_Model):
    key: str = Field(pattern=TASK_KEY_PATTERN, description="Unique task key within the pipeline")
    description: str | None = None
    depends_on: list[str] = Field(default_factory=list, description="Upstream task keys")
    reads: list[str] = Field(default_factory=list, max_length=200, description="Tables it reads, for lineage")
    writes: list[str] = Field(default_factory=list, max_length=200, description="Tables it writes, for lineage")
    retries: int = Field(default=0, ge=0, le=10, description="Extra attempts after a failure")
    timeout_seconds: float | None = Field(default=None, gt=0)


class PythonTask(TaskBase):
    """Calls ``module:function`` from the workspace ``src/`` directory."""

    type: Literal["python"]
    entrypoint: str = Field(pattern=ENTRYPOINT_PATTERN, examples=["jobs.orders:extract"])
    parameters: dict[str, Any] = Field(default_factory=dict)


class ShellTask(TaskBase):
    """Runs a shell command with the workspace root as working directory."""

    type: Literal["shell"]
    command: str = Field(min_length=1)
    env: dict[str, str] = Field(default_factory=dict)


class PipelineTask(TaskBase):
    """Runs another pipeline of the workspace as a sub-pipeline."""

    type: Literal["pipeline"]
    pipeline: str = Field(pattern=PIPELINE_ID_PATTERN, description="Id of the pipeline to call")
    parameters: dict[str, Any] = Field(default_factory=dict)


Task = Annotated[Union[PythonTask, ShellTask, PipelineTask], Field(discriminator="type")]


class ScheduleSpec(_Model):
    """When the pipeline runs on its own. Without a schedule it only runs when started."""

    cron: str = Field(description="Cron expression: minute hour day-of-month month day-of-week")
    timezone: str = Field(default="UTC", description="IANA time zone the cron times are in")
    enabled: bool = Field(default=True, description="false pauses the schedule")

    @field_validator("cron")
    @classmethod
    def _valid_cron(cls, value: str) -> str:
        try:
            cron = Cron.parse(value)
            cron.next_after(datetime.now(timezone.utc))  # e.g. "0 0 31 2 *" never matches
        except CronError as exc:
            raise ValueError(str(exc)) from exc
        return cron.expression

    @field_validator("timezone")
    @classmethod
    def _valid_zone(cls, value: str) -> str:
        try:
            zone(value)
        except CronError as exc:
            raise ValueError(str(exc)) from exc
        return value


class ComputeSpec(_Model):
    """How much compute the pipeline's runs get, with distributed compute (ignored when tasks run in the server)."""

    profile: str = Field(pattern=r"^[a-z][a-z0-9_\-]{0,31}$", description="A compute profile, e.g. small, medium, large")
    max_executors: int | None = Field(default=None, ge=1, description="At most this many, up to the profile's maximum")


class PipelineSpec(_Model):
    name: str | None = Field(default=None, description="Display name; defaults to the id")
    description: str | None = None
    parameters: dict[str, ParameterSpec] = Field(
        default_factory=dict, description="Declared parameters: a default value, or a typed declaration"
    )
    tasks: list[Task] = Field(description="Its steps; none ([]): a pipeline being built, which can't run yet")
    outputs: dict[str, Any] = Field(
        default_factory=dict,
        description="Values returned to a calling pipeline, usually ${tasks.<key>.output...}",
    )
    schedule: ScheduleSpec | None = Field(default=None, description="Run automatically on a cron schedule")
    compute: ComputeSpec | None = Field(default=None, description="Compute profile of its runs (distributed compute)")
    connections: list[str] = Field(
        default_factory=list, max_length=100,
        description="Connections its code uses that no task parameter names (distributed compute gives a run only those)",
    )
    continuous: bool = Field(
        default=False,
        description="Runs without end: its tasks loop until stopped. The scheduler starts it again when its run "
        "fails or the server restarts (not after Stop)",
    )

    @field_validator("parameters", mode="before")
    @classmethod
    def _declarations(cls, value: Any) -> Any:
        if isinstance(value, dict):
            check_names(value)
        return normalize_declarations(value)

    @model_validator(mode="after")
    def _schedulable(self) -> "PipelineSpec":
        if not self.tasks and (self.continuous or (self.schedule is not None and self.schedule.enabled)):
            raise ValueError("A pipeline without steps can't start by itself: "
                             + ("it is continuous" if self.continuous else "pause or remove its schedule"))
        if self.continuous and self.schedule is not None and self.schedule.enabled:
            raise ValueError("A continuous pipeline runs all the time: it has no schedule")
        if self.schedule is not None and self.schedule.enabled:
            missing = [n for n, p in self.parameters.items() if p.required and p.default in (None, "")]
            if missing:
                raise ValueError(
                    f"The schedule can't start this pipeline: required parameters without a default: "
                    f"{', '.join(missing)}. Give them a default or pause the schedule"
                )
        return self

    @property
    def defaults(self) -> dict[str, Any]:
        """Each parameter's default value."""
        return {name: p.default for name, p in self.parameters.items()}

    def task(self, key: str) -> PythonTask | ShellTask | PipelineTask:
        for t in self.tasks:
            if t.key == key:
                return t
        raise KeyError(key)

    @property
    def sub_pipelines(self) -> list[str]:
        seen: list[str] = []
        for t in self.tasks:
            if isinstance(t, PipelineTask) and t.pipeline not in seen:
                seen.append(t.pipeline)
        return seen
