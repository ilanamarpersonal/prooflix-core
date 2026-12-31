"""Ingestion jobs: copy tables of a relational database into the bronze layer.

The Ingestion tab defines a job as a database connection (see ``connections.py``),
the tables and columns to copy, the column that tells which rows are new (the
watermark) and the date to start from. A job is stored as an ordinary pipeline,
``pipelines/<job id>.yaml``, with one Python task calling the platform task
``prooflix.tasks.jdbc_ingest:run`` (Spark over JDBC, see ``prooflix/tasks``), so it runs, is scheduled with a cron
expression, shows its runs and can be stopped like every other pipeline::

    # Managed by the Ingestion tab ...
    name: Ingest bankdb
    schedule:
      cron: "0 2 * * *"
    tasks:
      - key: ingest
        type: python
        entrypoint: prooflix.tasks.jdbc_ingest:run
        parameters:
          connection: bankdb
          start_date: "2024-01-01"
          tables:
            - source: core.accounts
              target: accounts                              # bronze table: by default the same name
              columns: [account_id, balance, updated_at]   # [] = every column
              watermark: updated_at                         # null = full copy each run
              keys: [account_id]                            # rows with a key already in bronze are overwritten

The whole job, schedule included, is configured in the tab; its file is generated.

A job has one of three methods (``method``), each with its platform task:

    query    prooflix.tasks.jdbc_ingest:run    new rows by a watermark column (above)
    cdc      prooflix.tasks.cdc_ingest:run     the database's change log: inserts, updates and deletes
    stream   prooflix.tasks.kafka_ingest:run   messages of Kafka topics (``source`` is the topic)
    files    prooflix.tasks.object_ingest:run  new files in cloud object storage (``source`` is a folder)
    upload   prooflix.tasks.object_ingest:run_uploads  files uploaded in the tab (no connection;
             ``source`` is the table's upload folder, see ``uploads.py``); made by uploading, not the job form
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from .pipelines import Workspace
from .tasks import RUNTIME_MODULE, runtime_project
from .pipelines.models import PIPELINE_ID_PATTERN, PythonTask
from .pipelines.schedule_yaml import set_schedule
from .pipelines.workspace import PipelineDefinition

ENTRYPOINT = "prooflix.tasks.jdbc_ingest:run"
LEGACY_ENTRYPOINT = "bronze.jdbc_ingest:run"  # jobs saved before the task moved into Prooflix
Method = Literal["query", "cdc", "stream", "files", "upload"]
ENTRYPOINTS: dict[str, str] = {
    "query": ENTRYPOINT,
    "cdc": "prooflix.tasks.cdc_ingest:run",
    "stream": "prooflix.tasks.kafka_ingest:run",
    "files": "prooflix.tasks.object_ingest:run",
    "upload": "prooflix.tasks.object_ingest:run_uploads",
}
# the connections each reads (uploads read none)
FAMILY = {"query": "database", "cdc": "database", "stream": "stream", "files": "storage", "upload": None}
METHOD_OF = {**{e: m for m, e in ENTRYPOINTS.items()}, LEGACY_ENTRYPOINT: "query"}
# the run parameter each method's Reset sets (query jobs reset with a date range instead)
RESET_PARAMETER = {"cdc": "resnapshot", "stream": "replay", "files": "reload", "upload": "reload"}
TASK_MODULE = RUNTIME_MODULE  # what the workspace must have: the Spark runtime the platform task uses
TARGET_PATTERN = r"^[a-z_][a-z0-9_]*$"
HEADER = (
    "# Managed by the Ingestion tab: copies tables of a relational database into bronze.\n"
    "# Configure it there: saving the job rewrites this file.\n"
)
# files the Ingestion tab's flows made, before pipelines had an Add step menu: ordinary pipelines now
FLOW_MARK = "# Managed by the Ingestion tab: a flow of steps"


def without_flow_header(source: str) -> str:
    """The YAML without the comment that said a flow's screen rewrites it."""
    if not source.startswith(FLOW_MARK):
        return source
    lines = source.split("\n")
    return "\n".join(lines[2 if len(lines) > 1 and lines[1].startswith("# Configure it there") else 1:])


HEADERS = {
    "query": HEADER,
    "cdc": "# Managed by the Ingestion tab: applies a database's changes (inserts, updates, deletes) to bronze.\n"
           "# Configure it there: saving the job rewrites this file.\n",
    "stream": "# Managed by the Ingestion tab: appends the messages of Kafka topics to bronze.\n"
              "# Configure it there: saving the job rewrites this file.\n",
    "files": "# Managed by the Ingestion tab: appends the new files of cloud storage folders to bronze.\n"
             "# Configure it there: saving the job rewrites this file.\n",
    "upload": "# Managed by the Ingestion tab: loads the files uploaded there into bronze.\n"
              "# Upload files there: loading them rewrites this file.\n",
}


class JobTable(BaseModel):
    source: str = Field(description='"schema.table" in the database, a topic, or a folder ("" = the top)')
    target: str = Field(pattern=TARGET_PATTERN, description="bronze table name")
    columns: list[str] = Field(default_factory=list, description="[] = every column")
    watermark: str | None = Field(default=None, description="column marking new rows; None = full copy")
    keys: list[str] = Field(default_factory=list,
                            description="columns identifying a row: a row already in bronze is overwritten")
    format: Literal["json", "text", "csv", "parquet", "avro"] | None = Field(
        default=None, description="stream: how a message's value is read (json, text); files: the files' format")


class JobSchedule(BaseModel):
    cron: str
    timezone: str = "UTC"
    enabled: bool = True


class JobSpec(BaseModel):
    method: Method = "query"
    continuous: bool = False  # cdc / stream / files: runs all the time, applying changes within seconds
    name: str | None = None
    schedule: JobSchedule | None = None  # None: runs only when started
    connection: str = ""  # every method but upload reads one
    start_date: str | None = None  # YYYY-MM-DD; None = the system start date, else all rows
    tables: list[JobTable] = Field(min_length=1)

    @field_validator("start_date")
    @classmethod
    def _date(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        date.fromisoformat(v)
        return v

    @field_validator("tables")
    @classmethod
    def _unique_targets(cls, tables: list[JobTable]) -> list[JobTable]:
        seen, sources = set(), set()
        for t in tables:
            if t.target in seen:
                raise ValueError(f"two tables are copied to bronze.{t.target}")
            seen.add(t.target)
            if t.source.lower() in sources:
                raise ValueError(f"{t.source} is ingested twice")
            sources.add(t.source.lower())
            if t.watermark and t.columns and t.watermark not in t.columns:
                raise ValueError(f"{t.source}: the watermark column {t.watermark} must be one of the copied columns")
            missing = [k for k in t.keys if t.columns and k not in t.columns]
            if missing:
                raise ValueError(f"{t.source}: key column {', '.join(missing)} must be copied too")
        return tables

    @model_validator(mode="after")
    def _per_method(self) -> "JobSpec":
        if self.method == "upload":
            self.connection, self.start_date, self.schedule, self.continuous = "", None, None, False
        elif not self.connection:
            raise ValueError("Choose the connection the job reads")
        if self.continuous:
            if self.method == "query":
                raise ValueError("Only Database CDC, Kafka and Cloud storage jobs run continuously")
            self.schedule = None
        for t in self.tables:
            if self.method == "cdc":
                if not t.keys:
                    raise ValueError(f"{t.source}: change data capture needs key columns (the primary key) "
                                     "to apply updates and deletes")
                t.watermark, t.format = None, None
            elif self.method == "stream":
                t.columns, t.keys, t.watermark = [], [], None
                t.format = t.format or "json"
                if t.format not in ("json", "text"):
                    raise ValueError(f"{t.source}: a Kafka topic's messages are read as json or text")
            elif self.method in ("files", "upload"):
                t.columns, t.keys, t.watermark = [], [], None
                if t.format not in ("csv", "json", "parquet", "avro"):
                    raise ValueError(f"{t.source or 'the top folder'}: the files' format: csv, json, parquet or avro")
            else:
                t.format = None
        return self


def job_of(definition: PipelineDefinition) -> dict | None:
    """The job a pipeline holds, or None when it isn't an ingestion job."""
    spec = definition.spec
    if spec is None or len(spec.tasks) != 1 or definition.source.startswith(FLOW_MARK):
        return None
    task = spec.tasks[0]
    if not isinstance(task, PythonTask) or task.entrypoint not in METHOD_OF:
        return None
    p = task.parameters
    method = METHOD_OF[task.entrypoint]
    return {
        "id": definition.id,
        "method": method,
        "continuous": spec.continuous,
        "name": spec.name or definition.id,
        "connection": p.get("connection"),
        "start_date": p.get("start_date"),
        "tables": p.get(ITEMS.get(method, "tables")) or [],
        "schedule": spec.schedule.model_dump() if spec.schedule else None,
    }


ITEMS = {"stream": "topics", "files": "folders", "upload": "folders"}  # the task parameter listing what a job reads


def _describe(job: JobSpec) -> str:
    n = len(job.tables)
    if job.method == "upload":
        return f"Loads the files uploaded to {', '.join(t.target for t in job.tables)} into bronze (Ingestion tab)."
    if job.method == "files":
        return f"Appends the new files of {n} folder{'s' if n != 1 else ''} of {job.connection} to bronze " \
               "(Ingestion tab)."
    if job.method == "stream":
        return f"Appends the messages of {n} Kafka topic{'s' if n != 1 else ''} of {job.connection} to bronze " \
               "(Ingestion tab)."
    if job.method == "cdc":
        return f"Applies the changes of {n} table{'s' if n != 1 else ''} of the {job.connection} database to " \
               "bronze, from its change log (Ingestion tab)."
    return f"Copies {n} table{'s' if n != 1 else ''} of the {job.connection} database into bronze (Ingestion tab)."


def render(job_id: str, job: JobSpec) -> str:
    s = job.schedule
    schedule = (s.cron.strip(), s.timezone.strip() or "UTC", s.enabled) if s else None
    if job.method != "query":
        return _render_other(job_id, job, schedule)
    body = {
        "name": job.name or job_id,
        "description": f"Copies {len(job.tables)} table{'s' if len(job.tables) != 1 else ''} "
        f"of the {job.connection} database into bronze (Ingestion tab).",
    # set by "Ingest dates" (POST /api/ingestion/jobs/{id}/runs): only that range, replaced in bronze
    "parameters": {"from_date": None, "to_date": None},
        "tasks": [{
            "key": "ingest",
            "type": "python",
            "entrypoint": ENTRYPOINT,
            "parameters": {
                "connection": job.connection,
                "start_date": job.start_date,
                "tables": [t.model_dump() for t in job.tables],
                "from_date": "${params.from_date}",
                "to_date": "${params.to_date}",
            },
        }],
    }
    text = HEADER + yaml.safe_dump(body, sort_keys=False, default_flow_style=None, width=120)
    return set_schedule(text, schedule) if schedule else text


def _render_other(job_id: str, job: JobSpec, schedule) -> str:
    """A Database CDC, Kafka or Cloud storage job: its Reset parameter instead of the date range."""
    reset = RESET_PARAMETER[job.method]
    if job.method in ITEMS:
        items = {ITEMS[job.method]: [{"source": t.source, "target": t.target, "format": t.format} for t in job.tables]}
    else:
        items = {"tables": [{"source": t.source, "target": t.target, "columns": t.columns, "keys": t.keys}
                            for t in job.tables]}
    body = {
        "name": job.name or job_id,
        "description": _describe(job),
        **({"continuous": True} if job.continuous else {}),
        # set by the Ingestion tab's Reset (POST /api/ingestion/jobs/{id}/reset); a CDC job's dates replay its log
        "parameters": {reset: False, **({"from_date": None, "to_date": None} if job.method == "cdc" else {})},
        "tasks": [{
            "key": "ingest",
            "type": "python",
            "entrypoint": ENTRYPOINTS[job.method],
            "parameters": {**({"connection": job.connection} if job.method != "upload" else {}), **items,
                           **({"start_date": job.start_date} if job.method in ("stream", "files") else {}),
                           **({"continuous": True} if job.continuous else {}),
                           reset: f"${{params.{reset}}}",
                           **({"from_date": "${params.from_date}", "to_date": "${params.to_date}"}
                              if job.method == "cdc" else {})},
        }],
    }
    text = HEADERS[job.method] + yaml.safe_dump(body, sort_keys=False, default_flow_style=None, width=120)
    return set_schedule(text, schedule) if schedule else text


RANGE_PARAMETERS = ("from_date", "to_date")


def takes_dates(definition: PipelineDefinition) -> bool:
    """The job's pipeline has the from_date / to_date parameters (jobs saved before they existed don't)."""
    spec = definition.spec
    return spec is not None and all(p in spec.parameters for p in RANGE_PARAMETERS)


def spec_of(job: dict) -> JobSpec:
    """A job read back from its pipeline, to render it again."""
    return JobSpec(method=job.get("method", "query"), continuous=job.get("continuous", False), name=job["name"], connection=job["connection"] or "", start_date=job["start_date"],
                   tables=job["tables"], schedule=job["schedule"])


def task_project(ws: Workspace) -> Path | None:
    """The project whose src/ has the Spark runtime the ingest task uses (new jobs are saved there)."""
    return runtime_project(ws)


def valid_id(job_id: str) -> bool:
    return bool(re.match(PIPELINE_ID_PATTERN, job_id))
