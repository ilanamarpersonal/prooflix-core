"""``/api/ingestion`` routes: database connections and ingestion jobs (the Ingestion tab).

Connections live in ``PROOFLIX_HOME/connections.json``; jobs are pipelines (see
``ingestion.py``), run through ``POST /api/ingestion/jobs/{id}/runs``, and their
cron schedule is part of the job form.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response, status
from pydantic import BaseModel, Field

from ..connections import (KINDS, Connection, ConnectionStore, DatabaseUnreachable, cdc_check, describe,
                           kinds_for_client, topics)
from .. import uploads
from ..clickhouse import ClickHouse, ClickHouseError
from ..db_exports import export_of
from ..storage import folders as storage_folders
from ..engine import PipelineExecutor, Scheduler
from ..flows import flow_of, folder_readers
from ..ingest_steps import database_targets
from ..ingestion import (ENTRYPOINT, FAMILY, TARGET_PATTERN, JobTable, RESET_PARAMETER, TASK_MODULE, JobSpec, Method, is_flow, job_of, render, spec_of,
                         takes_dates, task_project, valid_id)
from ..runs.models import Run
from ..pipelines import Workspace
from ..pipelines.errors import PipelineValidationError
from ..runs import RunStatus
from ..runs.store import RunStore
from .deps import get_executor, get_scheduler, get_store, get_workspace

router = APIRouter(prefix="/api/ingestion", tags=["ingestion"])


def get_connections(request: Request) -> ConnectionStore:
    return request.app.state.connections


# ------------------------------------------------------------ connections
class ConnectionIn(BaseModel):
    kind: str
    host: str = Field(min_length=1)
    port: int | None = Field(default=None, ge=1, le=65535)
    database: str = ""  # required for the database types (not Kafka)
    user: str = ""  # required for the database types
    password: str = ""  # "********" keeps the saved one
    options: dict = {}  # per type: connect_by (Oracle), encrypt / trust_server_certificate (SQL Server)


class ConnectionOut(BaseModel):
    name: str
    kind: str
    host: str
    port: int
    database: str
    user: str
    password: str  # "********" when set
    options: dict
    jdbc_url: str


class ColumnOut(BaseModel):
    name: str
    type: str
    watermark: bool  # a date, timestamp or integer column: can mark which rows are new


class SourceTable(BaseModel):
    schema_: str = Field(alias="schema", serialization_alias="schema")
    name: str
    primary_key: list[str] = []
    columns: list[ColumnOut]

    model_config = {"populate_by_name": True}


class TestResult(BaseModel):
    ok: bool
    tables: int | None = None  # tables, topics for Kafka, folders with files for cloud storage
    error: str | None = None


class FolderOut(BaseModel):
    name: str  # the folder's prefix in the bucket ("" = the top)
    files: int
    bytes: int
    format: str | None  # the most common file format in it
    modified: str | None  # the newest file's time


class TopicOut(BaseModel):
    name: str
    partitions: int
    messages: int


class CdcCheckItem(BaseModel):
    key: str
    label: str
    ok: bool
    detail: str
    fix: str | None = None


class CdcCheck(BaseModel):
    ready: bool  # every required check passes
    checks: list[CdcCheckItem]


def _jobs_using(ws: Workspace, name: str) -> list[str]:
    return [j["id"] for d in ws.load_all().values() if (j := job_of(d) or export_of(d)) and j["connection"] == name]


def _find(store: ConnectionStore, name: str) -> Connection:
    conn = store.get(name)
    if conn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No connection named '{name}'")
    return conn


@router.get("/kinds")
def kinds() -> list[dict]:
    """The database types and the fields each one's connection form asks for."""
    return kinds_for_client()


@router.get("/connections", response_model=list[ConnectionOut])
def list_connections(store: ConnectionStore = Depends(get_connections)) -> list[dict]:
    return [c.public() for c in store.list()]


@router.put("/connections/{name}", response_model=ConnectionOut)
def save_connection(name: str, body: ConnectionIn, store: ConnectionStore = Depends(get_connections)) -> dict:
    kind = KINDS.get(body.kind)
    if kind is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"type must be one of {', '.join(KINDS)}")
    default_port = next(f.default for f in kind.fields if f.key == "port")
    conn = Connection(name=name, kind=body.kind, host=body.host.strip(), port=body.port or default_port,
                      database=body.database.strip(), user=body.user.strip(), password=body.password,
                      options=dict(body.options))
    try:
        return store.save(conn).public()
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None


@router.delete("/connections/{name}", status_code=status.HTTP_204_NO_CONTENT)
def delete_connection(name: str, store: ConnectionStore = Depends(get_connections),
                      ws: Workspace = Depends(get_workspace)) -> Response:
    used = _jobs_using(ws, name)
    if used:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Used by job{'s' if len(used) > 1 else ''} "
                            f"{', '.join(used)}; delete or change those first")
    if not store.delete(name):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No connection named '{name}'")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/connections/{name}/test", response_model=TestResult)
async def test_connection(name: str, store: ConnectionStore = Depends(get_connections)) -> TestResult:
    conn = _find(store, name)
    try:
        family = KINDS[conn.kind].family
        if family == "storage":
            found = await asyncio.to_thread(_folders, conn)
        elif family == "warehouse":
            found = await asyncio.to_thread(_warehouse_tables, conn)
        else:
            found = await asyncio.to_thread(topics if family == "stream" else describe, conn)
    except DatabaseUnreachable as e:
        return TestResult(ok=False, error=str(e))
    return TestResult(ok=True, tables=len(found))


@router.get("/connections/{name}/tables", response_model=list[SourceTable], response_model_by_alias=True)
async def source_tables(name: str, store: ConnectionStore = Depends(get_connections)) -> list[dict]:
    conn = _find(store, name)
    if KINDS[conn.kind].family != "database":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{name} is not a database; list its topics")
    try:
        return await asyncio.to_thread(describe, conn)
    except DatabaseUnreachable as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from None


@router.get("/connections/{name}/topics", response_model=list[TopicOut])
async def source_topics(name: str, store: ConnectionStore = Depends(get_connections)) -> list[dict]:
    """A Kafka connection's topics, with their partitions and message counts."""
    conn = _find(store, name)
    if KINDS[conn.kind].family != "stream":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{name} is not a Kafka connection")
    try:
        return await asyncio.to_thread(topics, conn)
    except DatabaseUnreachable as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from None


def _warehouse_tables(conn: Connection) -> list[tuple[str, str]]:
    try:
        return ClickHouse.of(conn.for_task()).tables()
    except ClickHouseError as e:
        raise DatabaseUnreachable(str(e)) from None


def _folders(conn: Connection) -> list[dict]:
    try:
        return storage_folders(conn.for_task())
    except Exception as e:  # noqa: BLE001 - boto3, azure and google errors, timeouts, DNS
        text = (str(e).strip() or type(e).__name__).splitlines()[0][:500]
        if conn.password:
            text = text.replace(conn.password, "********")
        raise DatabaseUnreachable(text) from None


@router.get("/connections/{name}/folders", response_model=list[FolderOut])
async def source_folders(name: str, store: ConnectionStore = Depends(get_connections)) -> list[dict]:
    """A storage connection's folders that hold files (each a possible table), with their file counts."""
    conn = _find(store, name)
    if KINDS[conn.kind].family != "storage":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{name} is not a storage connection")
    try:
        return await asyncio.to_thread(_folders, conn)
    except DatabaseUnreachable as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from None


@router.get("/connections/{name}/cdc-check", response_model=CdcCheck)
async def check_cdc(name: str, store: ConnectionStore = Depends(get_connections)) -> dict:
    """Whether Database CDC can read this database's change log, and how to turn on what is missing."""
    conn = _find(store, name)
    try:
        return await asyncio.to_thread(cdc_check, conn)
    except DatabaseUnreachable as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from None


# ------------------------------------------------------------ jobs
class JobSchedule(BaseModel):
    cron: str
    timezone: str
    enabled: bool
    next_run: str | None = None


class JobOut(BaseModel):
    id: str
    method: Method = "query"
    continuous: bool = False  # runs all the time; the scheduler starts it again after a failure or a restart
    name: str
    connection: str | None
    start_date: str | None
    tables: list[dict]
    schedule: JobSchedule | None
    errors: list[str] = []


class JobsOut(BaseModel):
    jobs: list[JobOut]
    task_ready: bool  # the workspace has the Spark runtime (src/runtime/spark_session.py) the task uses
    task_module: str


def _job_out(d, scheduler: Scheduler) -> JobOut | None:
    job = job_of(d)
    if job is None:
        return None
    s = job["schedule"]
    if s:
        nxt = scheduler.next_run(d.id, s["cron"], s["timezone"], s["enabled"])
        job["schedule"] = JobSchedule(**s, next_run=nxt.isoformat() if nxt else None)
    return JobOut(**job, errors=d.errors)


# ------------------------------------------------------------ method stats
# the Ingestion tab's method cards, by the job method (or the shared folder's pipelines)
CARD_OF_JOB = {"query": "database", "cdc": "cdc", "stream": "kafka", "files": "cloud", "upload": "upload"}
CARDS = ("database", "folder", "cloud", "cdc", "kafka", "upload")  # sources; flows have their own tab
HOURS = 24


class HourStats(BaseModel):
    runs: int = 0
    failed: int = 0
    rows: int = 0


class LastRun(BaseModel):
    id: str
    status: str
    at: str  # when it ended, else when it started or was created


class MethodStats(BaseModel):
    method: str
    pipelines: int = 0  # its jobs (for the shared folder: the pipelines that read it)
    connections: int = 0  # connections it can use (None for the shared folder and File upload)
    running: int = 0
    continuous: int = 0
    scheduled: int = 0  # with a schedule switched on
    paused: int = 0  # with a schedule switched off
    runs_24h: int = 0
    failed_24h: int = 0
    rows_24h: int = 0
    last_run: LastRun | None = None
    next_run: str | None = None  # the soonest scheduled start of its pipelines (none when none is scheduled)
    hours: list[HourStats]  # the last 24 hours, oldest first


def run_rows(run: Run) -> int:
    """Rows the run wrote: its rows output, else the sum of its tasks' rows outputs."""
    if isinstance(rows := run.outputs.get("rows"), int):
        return rows
    return sum(t.output["rows"] for t in run.tasks.values()
               if isinstance(t.output, dict) and isinstance(t.output.get("rows"), int))


def card_of(definition) -> str | None:
    if job := job_of(definition):
        return CARD_OF_JOB.get(job["method"])
    if is_flow(definition):
        return None  # the Flows tab, not a source card (even with a source_dir parameter)
    spec = definition.spec
    return "folder" if spec is not None and "source_dir" in spec.parameters else None


@router.get("/methods", response_model=list[MethodStats])
def method_stats(ws: Workspace = Depends(get_workspace), store: RunStore = Depends(get_store),
                 connections: ConnectionStore = Depends(get_connections),
                 scheduler: Scheduler = Depends(get_scheduler)) -> list[MethodStats]:
    """Per method card: its pipelines and their schedules, connections, and the runs of the last 24 hours."""
    out = {m: MethodStats(method=m, hours=[HourStats() for _ in range(HOURS)]) for m in CARDS}
    owner: dict[str, str] = {}
    for d in ws.load_all().values():
        if (m := card_of(d)) is None:
            continue
        owner[d.id] = m
        stats, spec = out[m], d.spec
        stats.pipelines += 1
        if spec.continuous:
            stats.continuous += 1
        elif spec.schedule:
            if spec.schedule.enabled:
                stats.scheduled += 1
                nxt = scheduler.next_run(d.id, spec.schedule.cron, spec.schedule.timezone, True)
                if nxt and (stats.next_run is None or nxt < datetime.fromisoformat(stats.next_run)):
                    stats.next_run = nxt.astimezone(timezone.utc).isoformat()
            else:
                stats.paused += 1
    for c in connections.list():
        kind = KINDS.get(c.kind)
        if kind is None:
            continue
        cards = {"database": ["database"] + (["cdc"] if kind.cdc else []), "stream": ["kafka"],
                 "storage": ["cloud"]}.get(kind.family, [])
        for m in cards:
            out[m].connections += 1
    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=HOURS)
    for r in store.list(root_only=True, limit=2000):  # newest first
        if (m := owner.get(r.pipeline)) is None:
            continue
        stats = out[m]
        if not r.status.terminal:
            stats.running += 1
        if stats.last_run is None and r.status != RunStatus.PENDING:
            at = r.ended_at or r.started_at or r.created_at
            stats.last_run = LastRun(id=r.id, status=r.status.value, at=at.isoformat())
        if r.created_at < since:
            continue
        hour = stats.hours[min(HOURS - 1, HOURS - 1 - int((now - r.created_at) / timedelta(hours=1)))]
        rows = run_rows(r)
        failed = r.status == RunStatus.FAILED
        hour.runs += 1
        hour.failed += failed
        hour.rows += rows
        stats.runs_24h += 1
        stats.failed_24h += failed
        stats.rows_24h += rows
    return list(out.values())


@router.get("/jobs", response_model=JobsOut)
def list_jobs(ws: Workspace = Depends(get_workspace), scheduler: Scheduler = Depends(get_scheduler)) -> JobsOut:
    jobs = [j for d in ws.load_all().values() if (j := _job_out(d, scheduler))]
    return JobsOut(jobs=jobs, task_ready=task_project(ws) is not None, task_module=TASK_MODULE.as_posix())


@router.put("/jobs/{job_id}", response_model=JobOut)
def save_job(job_id: str, body: JobSpec, response: Response, create_only: bool = False,
             ws: Workspace = Depends(get_workspace), scheduler: Scheduler = Depends(get_scheduler),
             store: ConnectionStore = Depends(get_connections)) -> JobOut:
    """Create or replace a job, schedule included (None: runs only when started)."""
    if not valid_id(job_id):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "Job id: lowercase letters, digits, _ and -, starting with a letter or digit")
    if body.method == "upload":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "File upload jobs are made by uploading files (POST /api/ingestion/uploads/{table}/load)")
    check_connection(store, body.method, body.connection)
    if ws.exists(job_id):
        current = ws.load(job_id)
        if create_only:
            raise HTTPException(status.HTTP_409_CONFLICT, f"A pipeline with id '{job_id}' already exists")
        if (existing := job_of(current)) is None:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"Pipeline '{job_id}' exists and isn't an ingestion job; choose another id")
        if existing["method"] != body.method:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"'{job_id}' is an ingestion job of another method; choose another id")
    else:
        response.status_code = status.HTTP_201_CREATED
    refuse_shared_targets(ws, job_id, {t.target for t in body.tables})
    project = _task_project(ws)
    try:
        definition = ws.save(job_id, render(job_id, body), project=project)
    except PipelineValidationError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "; ".join(e.errors)) from None
    return _job_out(definition, scheduler)


def check_connection(store: ConnectionStore, method: str, name: str, what: str = "job") -> None:
    """The connection exists and suits the method (a job's, or a flow's Ingest tables step)."""
    conn = store.get(name)
    if conn is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"No connection named '{name}'")
    kind = KINDS[conn.kind]
    if FAMILY[method] != kind.family:
        reads = {"stream": f"A Kafka {what} reads a Kafka connection",
                 "files": f"A Cloud storage {what} reads a storage connection (S3, Azure, GCS)"}
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, reads.get(method) or (
            f"{name} is a Kafka connection: use the Kafka method" if kind.family == "stream"
            else f"{name} is a {kind.label} connection: tables are only exported to it" if kind.family == "warehouse"
            else f"{name} is cloud storage: use the Cloud storage method"))
    if method == "cdc" and not kind.cdc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"Change data capture doesn't support {kind.label} yet (MySQL, PostgreSQL and SQL Server do)")


def bronze_writers(ws: Workspace, skip: str) -> dict[str, tuple[str, set[str]]]:
    """Every job, flow and pipeline with ingestion steps but ``skip``: its kind and the bronze tables it writes."""
    out: dict[str, tuple[str, set[str]]] = {}
    definitions = ws.load_all()
    readers = folder_readers(definitions)
    for other in definitions.values():
        if other.id == skip:
            continue
        if (j := job_of(other)) is not None:
            out[other.id] = ("job", {t.get("target") for t in j["tables"] if isinstance(t, dict)})
        elif (f := flow_of(other, readers)) is not None:
            out[other.id] = ("flow", {t.get("target") for s in f["steps"] if s.get("kind") == "ingest"
                                      for t in s.get("tables") or [] if isinstance(t, dict)})
        elif theirs := database_targets(other):
            out[other.id] = ("pipeline", theirs)
    return out


def refuse_shared_targets(ws: Workspace, pipeline_id: str, targets: set[str], what: str = "job") -> None:
    """Two writers of one bronze table mix their rows (and a CDC snapshot or Kafka replay replaces the other's)."""
    for other, (kind, theirs) in bronze_writers(ws, pipeline_id).items():
        shared = targets & theirs
        if shared:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"The {kind} {other} already writes bronze.{', bronze.'.join(sorted(shared))}: "
                                f"give this {what}'s tables other bronze names")



def _task_project(ws: Workspace):
    project = task_project(ws)
    if project is None:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"The workspace has no {TASK_MODULE.as_posix()}: {ENTRYPOINT} needs its Spark runtime")
    return project


@router.delete("/jobs/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_job(job_id: str, ws: Workspace = Depends(get_workspace),
                     store: ConnectionStore = Depends(get_connections)) -> Response:
    if not ws.exists(job_id) or (job := job_of(ws.load(job_id))) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No ingestion job '{job_id}'")
    callers = [c for c in ws.callers_of(job_id) if c != job_id]
    if callers:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Called by pipeline {', '.join(callers)}")
    ws.delete(job_id)
    if job["method"] == "cdc" and (conn := store.get(job["connection"] or "")) is not None:
        from ..tasks.cdc_ingest import drop_slot  # a PostgreSQL slot keeps the database's log until dropped

        await asyncio.to_thread(drop_slot, conn.for_task(), job_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class RangeRun(BaseModel):
    from_date: str | None = None  # YYYY-MM-DD, included; None: from the beginning
    to_date: str | None = None  # YYYY-MM-DD, included; None: up to now


@router.post("/jobs/{job_id}/runs", response_model=Run, status_code=status.HTTP_202_ACCEPTED)
async def run_job_for_dates(job_id: str, body: RangeRun, ws: Workspace = Depends(get_workspace),
                      executor: PipelineExecutor = Depends(get_executor),
                      store: ConnectionStore = Depends(get_connections)) -> Run:
    """Run a job: normally (no dates), or for the rows between two dates only (each
    table with a date or timestamp watermark copies that range and overwrites it in
    bronze; a Database CDC job replays its change log between them, MySQL and SQL Server).
    The Ingestion tab runs its jobs here, not through /api/pipelines."""
    try:
        low = date.fromisoformat(body.from_date) if body.from_date else None
        high = date.fromisoformat(body.to_date) if body.to_date else None
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Dates are YYYY-MM-DD") from None
    if low and high and high < low:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The to date is before the from date")
    if not ws.exists(job_id) or (job := job_of(definition := ws.load(job_id))) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No ingestion job '{job_id}'")
    if job["method"] == "cdc" and (low or high):
        conn = store.get(job["connection"] or "")
        if conn is not None and conn.kind == "postgresql":
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                "PostgreSQL can't replay its change log between two dates (its replication slot "
                                "keeps only the changes not read yet): Reset the job for a new snapshot instead")
    elif job["method"] != "query":  # Kafka, Cloud storage and upload jobs have no date range
        if low or high:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                "Only database and CDC jobs ingest between two dates")
        return _start(executor, job_id, {})
    if not takes_dates(definition):  # saved before date ranges existed: write it again with them
        try:
            ws.save(job_id, render(job_id, spec_of(job)))
        except PipelineValidationError as e:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "; ".join(e.errors)) from None
    return _start(executor, job_id, {"from_date": body.from_date or None, "to_date": body.to_date or None})


def _start(executor: PipelineExecutor, job_id: str, params: dict) -> Run:
    try:
        return executor.start(job_id, params).model_copy(deep=True)
    except PipelineValidationError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "; ".join(e.errors)) from None


EARLIEST = "1900-01-01"  # a reset with no start date at all: every row with a date watermark


@router.post("/jobs/{job_id}/reset", response_model=Run, status_code=status.HTTP_202_ACCEPTED)
async def reset_job(job_id: str, request: Request, ws: Workspace = Depends(get_workspace),
                    executor: PipelineExecutor = Depends(get_executor)) -> Run:
    """Forget a job's progress: run it again from its start date (else the system start date, else
    the beginning), as a date range up to now. Each table with a date or timestamp watermark copies
    those rows again and replaces them in bronze (merged by key, or that range replaced), so nothing
    is duplicated; the next normal run continues from there. Tables with an integer watermark are
    skipped, and tables without a watermark are copied whole on every run anyway.

    A Database CDC job takes a new snapshot of its tables (and reads the log from there); a Kafka job
    reads its topics again from the start (its start date), replacing its bronze tables."""
    if not ws.exists(job_id) or (job := job_of(ws.load(job_id))) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No ingestion job '{job_id}'")
    if job["method"] in RESET_PARAMETER:
        return _start(executor, job_id, {RESET_PARAMETER[job["method"]]: True})
    system = request.app.state.settings.start_date  # ISO 8601 time, or None
    start = job["start_date"] or (system[:10] if system else None) or EARLIEST
    return await run_job_for_dates(job_id, RangeRun(from_date=start, to_date=None), ws, executor,
                                   request.app.state.connections)


# ------------------------------------------------------------ file upload
# Files uploaded in the tab, one folder per bronze table (uploads.py), loaded by the table's job upload_<table>.
Table = Path(pattern=TARGET_PATTERN, max_length=64, description="the bronze table the files load into")


class UploadedFile(BaseModel):
    name: str
    bytes: int
    modified: str


class UploadedTable(BaseModel):
    table: str
    format: str | None
    files: list[UploadedFile]
    job: str | None  # the job that loads it (made by the first load)


class UploadResult(BaseModel):
    name: str
    bytes: int
    replaced: bool  # a file of that name was there: its old rows stay in bronze until a Replace load


class LoadIn(BaseModel):
    replace: bool = False  # read every file again and replace the table (else only files not loaded yet)


@router.get("/uploads", response_model=list[UploadedTable])
def list_uploads(ws: Workspace = Depends(get_workspace)) -> list[UploadedTable]:
    defs = ws.load_all()
    return [UploadedTable(**t, job=uploads.job_id(t["table"]) if uploads.job_id(t["table"]) in defs else None)
            for t in uploads.tables(ws.root)]


@router.put("/uploads/{table}/files/{name}", response_model=UploadResult, status_code=status.HTTP_201_CREATED)
async def upload_file(request: Request, name: str, table: str = Table, overwrite: bool = False,
                      ws: Workspace = Depends(get_workspace)) -> UploadResult:
    """One file, as the request body (any content type). ``overwrite`` replaces a file of the same name."""
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > uploads.MAX_FILE_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE,
                            f"{name} is over {uploads.MAX_FILE_BYTES >> 20} MB: load bigger files from a shared "
                            "folder or cloud storage")
    refuse_shared_targets(ws, uploads.job_id(table), {table})
    try:
        return UploadResult(**await uploads.save(ws.root, table, name, request.stream(), overwrite))
    except uploads.UploadError as e:
        code = status.HTTP_409_CONFLICT if "already" in str(e) else status.HTTP_422_UNPROCESSABLE_CONTENT
        raise HTTPException(code, str(e)) from None


@router.delete("/uploads/{table}/files/{name}", status_code=status.HTTP_204_NO_CONTENT)
def delete_uploaded_file(name: str, table: str = Table, ws: Workspace = Depends(get_workspace)) -> Response:
    """Delete an uploaded file; the rows loaded from it stay in bronze until a Replace load."""
    try:
        found = uploads.delete_file(ws.root, table, name)
    except uploads.UploadError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    if not found:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No uploaded file {name} in {table}")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/uploads/{table}/load", response_model=Run, status_code=status.HTTP_202_ACCEPTED)
async def load_uploads(body: LoadIn, table: str = Table, ws: Workspace = Depends(get_workspace),
                       executor: PipelineExecutor = Depends(get_executor)) -> Run:
    """Load the table's uploaded files into bronze.<table>, through its job (written here the first time)."""
    fmt = uploads.table_format(ws.root, table)
    if fmt is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Upload files to {table} first")
    job_id = uploads.job_id(table)
    if ws.exists(job_id) and (job_of(ws.load(job_id)) or {}).get("method") != "upload":
        raise HTTPException(status.HTTP_409_CONFLICT, f"Pipeline '{job_id}' exists and isn't this table's upload job")
    refuse_shared_targets(ws, job_id, {table})
    spec = JobSpec(method="upload", name=f"Upload {table}", tables=[JobTable(source=table, target=table, format=fmt)])
    try:
        ws.save(job_id, render(job_id, spec), project=None if ws.exists(job_id) else _task_project(ws))
    except PipelineValidationError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "; ".join(e.errors)) from None
    return _start(executor, job_id, {"reload": body.replace})


@router.delete("/uploads/{table}", status_code=status.HTTP_204_NO_CONTENT)
def delete_upload(table: str = Table, ws: Workspace = Depends(get_workspace),
                  executor: PipelineExecutor = Depends(get_executor)) -> Response:
    """Delete the table's uploaded files and its job. bronze.<table> itself stays (drop it in the Catalog)."""
    job_id = uploads.job_id(table)
    if any(executor.is_active(r.id) for r in executor.store.list(pipeline=job_id, limit=5)):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{table} is loading: wait for it, or stop it")
    had_job = ws.exists(job_id) and (job_of(ws.load(job_id)) or {}).get("method") == "upload"
    if had_job:
        ws.delete(job_id)
    if not uploads.delete_table(ws.root, table) and not had_job:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No uploaded table {table}")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
