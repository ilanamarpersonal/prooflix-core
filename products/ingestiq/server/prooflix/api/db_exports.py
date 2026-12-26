"""``/api/ingestion/exports`` routes: gold tables copied out to a database (the Exports tab).

They use the Ingestion tab's connections, and read the data lake: a user needs the Ingestion and the
Catalog tab (the Exports menu item shows only with both).
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel

from ..connections import KINDS, Connection, ConnectionStore, DatabaseUnreachable
from ..db_exports import ExportSpec, can_export, default_schema, export_of, render, target_key
from ..engine import PipelineExecutor, Scheduler
from ..ingestion import valid_id
from ..pipelines import Workspace
from ..pipelines.errors import PipelineValidationError
from ..runs.models import Run
from ..tasks import RUNTIME_MODULE, runtime_project
from ..tasks.db_export import existing_table
from .deps import get_executor, get_scheduler, get_workspace
from .ingestion import JobSchedule, get_connections


def need_catalog(request: Request) -> None:
    user = getattr(request.state, "user", None) if request.app.state.settings.auth else None
    if user is not None and "catalog" not in user.visible_tabs:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Exporting tables needs the Catalog tab")


router = APIRouter(prefix="/api/ingestion/exports", tags=["exports"], dependencies=[Depends(need_catalog)])


class ExportOut(BaseModel):
    id: str
    name: str
    connection: str
    tables: list[dict]  # {source, schema, table, mode?, keys?}
    schedule: JobSchedule | None
    errors: list[str] = []


class Destination(BaseModel):
    """A saved connection tables can be exported to."""

    name: str
    kind: str
    label: str
    default_schema: str


class ExportsOut(BaseModel):
    exports: list[ExportOut]
    destinations: list[Destination]
    task_ready: bool  # the workspace has the Spark runtime the task uses


def _out(definition, scheduler: Scheduler) -> ExportOut | None:
    export = export_of(definition)
    if export is None:
        return None
    if s := export["schedule"]:
        nxt = scheduler.next_run(definition.id, s["cron"], s["timezone"], s["enabled"])
        export["schedule"] = JobSchedule(**s, next_run=nxt.isoformat() if nxt else None)
    return ExportOut(**export, errors=definition.errors)


def _need(ws: Workspace, export_id: str) -> dict:
    export = export_of(ws.load(export_id)) if ws.exists(export_id) else None
    if export is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No export '{export_id}'")
    return export


@router.get("", response_model=ExportsOut)
def list_exports(ws: Workspace = Depends(get_workspace), scheduler: Scheduler = Depends(get_scheduler),
                 store: ConnectionStore = Depends(get_connections)) -> ExportsOut:
    return ExportsOut(
        exports=[e for d in ws.load_all().values() if (e := _out(d, scheduler))],
        destinations=[Destination(name=c.name, kind=c.kind, label=KINDS[c.kind].label, default_schema=default_schema(c))
                      for c in store.list() if c.kind in KINDS and can_export(c)],
        task_ready=runtime_project(ws) is not None)


def _existing(conn: Connection, spec: ExportSpec) -> list[tuple[str, str]]:
    """("schema.table", "TABLE" or "VIEW") of the targets that are in the database already."""
    return [(f"{t.schema_}.{t.table}", found) for t in spec.tables
            if (found := existing_table(conn.for_task(), t.schema_, t.table))]


@router.put("/{export_id}", response_model=ExportOut)
async def save_export(export_id: str, body: ExportSpec, response: Response, create_only: bool = False,
                      replace_existing: bool = False, ws: Workspace = Depends(get_workspace),
                      scheduler: Scheduler = Depends(get_scheduler),
                      store: ConnectionStore = Depends(get_connections)) -> ExportOut:
    """Create or replace an export, schedule included. A table that is in the database already and isn't
    this export's own is refused, unless ``replace_existing`` says the export may change its rows (as is a
    table it merged into and would now overwrite)."""
    if not valid_id(export_id):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "Export id: lowercase letters, digits, _ and -, starting with a letter or digit")
    conn = store.get(body.connection)
    if conn is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"No connection named '{body.connection}'")
    if not can_export(conn):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{conn.name} is not a database")
    project = runtime_project(ws)
    if project is None:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"The workspace has no {RUNTIME_MODULE.as_posix()}: exports need its Spark runtime")
    own: dict[tuple[str, str], str] = {}  # the tables this export writes already, and how
    if ws.exists(export_id):
        current = export_of(ws.load(export_id))
        if create_only or current is None:
            raise HTTPException(status.HTTP_409_CONFLICT, f"A pipeline with id '{export_id}' already exists")
        if current["connection"] == body.connection:
            own = {target_key(t["schema"], t["table"]): t.get("mode", "overwrite") for t in current["tables"]}
    else:
        response.status_code = status.HTTP_201_CREATED
    wanted = {target_key(t.schema_, t.table): t for t in body.tables}
    for d in ws.load_all().values():
        other = export_of(d)
        if other is None or d.id == export_id or other["connection"] != body.connection:
            continue
        for t in other["tables"]:
            if target_key(t["schema"], t["table"]) in wanted:
                raise HTTPException(status.HTTP_409_CONFLICT, f"The export {other['name']} already writes "
                                    f"{t['schema']}.{t['table']}: choose another table name")
    new = ExportSpec(connection=body.connection, tables=fresh) if (
        fresh := [t for k, t in wanted.items()
                  # from merge to overwrite: rows other programs put there would go
                  if k not in own or (own[k] == "merge" and t.mode == "overwrite")]) else None
    if new is not None:
        try:
            found = await asyncio.to_thread(_existing, conn, new)
        except DatabaseUnreachable as e:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from None
        if views := [name for name, kind in found if kind == "VIEW"]:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                f"{', '.join(views)} is a view, not a table: choose another table name")
        if found and not replace_existing:
            raise HTTPException(status.HTTP_409_CONFLICT, {
                "code": "tables_exist", "tables": [name for name, _ in found],
                "message": f"{', '.join(name for name, _ in found)} is already in {conn.name}. "
                           "The export would change its rows."})
    try:
        definition = ws.save(export_id, render(export_id, body), project=None if ws.exists(export_id) else project)
    except PipelineValidationError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "; ".join(e.errors)) from None
    return _out(definition, scheduler)


@router.delete("/{export_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_export(export_id: str, ws: Workspace = Depends(get_workspace)) -> Response:
    """Delete the export. The tables it made in the database stay."""
    _need(ws, export_id)
    if callers := [c for c in ws.callers_of(export_id) if c != export_id]:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Called by pipeline {', '.join(callers)}")
    ws.delete(export_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{export_id}/runs", response_model=Run, status_code=status.HTTP_202_ACCEPTED)
async def run_export(export_id: str, ws: Workspace = Depends(get_workspace),
                     executor: PipelineExecutor = Depends(get_executor)) -> Run:
    _need(ws, export_id)
    try:
        return executor.start(export_id, {}).model_copy(deep=True)
    except PipelineValidationError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "; ".join(e.errors)) from None
