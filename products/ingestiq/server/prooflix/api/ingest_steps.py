"""``/api/pipelines/{id}/ingest-steps``: a pipeline's steps that are ingestion methods (``ingest_steps.py``).

Under ``/api/pipelines``, so they need the Pipelines tab (``TAB_PATHS``); adding, changing or removing a step
sets what Ingestion ingests, so it needs the Ingestion tab too.

``/api/pipelines/{id}/steps`` adds and changes the other steps with a form: another pipeline, workspace code,
fast search (what they can call: ``step_catalog.py``).
``DELETE /api/pipelines/{id}/tasks/{key}`` removes any step, an ingestion step or not; admins only.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from ..connections import ConnectionStore
from ..engine import Scheduler
from ..ingest_steps import (
    OtherStep,
    add,
    change,
    generated_by,
    other_step_of,
    other_task_for,
    remove,
    step_of,
    task_for,
    tasks_of,
    written_tables,
)
from ..ingestion import without_flow_header
from ..pipelines import PipelineValidationError, Workspace
from ..pipelines.task_yaml import TaskEditError
from ..pipelines.workspace import PipelineDefinition
from ..steps import IngestStep, folder_readers
from ..tasks import RUNTIME_MODULE
from .deps import get_scheduler, get_workspace
from .ingestion import check_connection, get_connections, refuse_shared_targets
from .schemas import PipelineDetail, detail_of
from .step_catalog import SEARCH_REFUSED, check_step, may_rebuild_search
from .step_rights import is_admin

router = APIRouter(prefix="/api/pipelines", tags=["pipelines"])

INGESTION_TAB = "ingestion"


class IngestStepIn(BaseModel):
    step: IngestStep
    before: list[str] = Field(default_factory=list, max_length=200, description="the steps that wait for it")


class StepIn(BaseModel):
    step: Annotated[OtherStep, Field(discriminator="kind")]
    before: list[str] = Field(default_factory=list, max_length=200, description="the steps that wait for it")


class IngestSteps(BaseModel):
    steps: list[dict[str, Any]]  # the steps the form can show, as the Ingest tables form's steps
    refused: str | None = None  # why this pipeline's steps can't be changed here
    generated: bool = False  # made by another screen: none of its steps can be changed here
    other_steps: list[dict[str, Any]] = Field(default_factory=list)  # its other steps that have a form
    folder_readers: list[str] = Field(default_factory=list)  # pipelines that are run by an ingestion step instead


def _errors(code: int, *errors: str) -> HTTPException:
    return HTTPException(code, detail={"errors": list(errors)})


def _refused(request: Request, d: PipelineDefinition, ingestion: bool = True) -> tuple[int, str] | None:
    """Why the pipeline's steps can't be changed; ``ingestion``: the change is to an ingestion step."""
    user = getattr(request.state, "user", None)
    if ingestion and user is not None and INGESTION_TAB not in user.visible_tabs:
        return status.HTTP_403_FORBIDDEN, "Ingestion steps need the Ingestion tab"
    if (owner := generated_by(d)) is not None:
        return status.HTTP_409_CONFLICT, f"This pipeline is made by {owner}: change it there"
    if d.spec is None:
        return status.HTTP_422_UNPROCESSABLE_CONTENT, "Fix the pipeline's YAML first"
    return None


def _load(ws: Workspace, pipeline_id: str) -> tuple[PipelineDefinition, dict[str, PipelineDefinition]]:
    definitions = ws.load_all()
    if pipeline_id not in definitions:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Pipeline '{pipeline_id}' not found")
    return definitions[pipeline_id], definitions


def _editable(request: Request, ws: Workspace, pipeline_id: str, ingestion: bool = True):
    d, definitions = _load(ws, pipeline_id)
    if (refused := _refused(request, d, ingestion)) is not None:
        raise _errors(*refused)
    return d, definitions


def _check_place(tasks: dict[str, dict], key: str | None, body: IngestStepIn | StepIn) -> None:
    """The step's name is free, and the steps around it are there."""
    if body.step.key in tasks and body.step.key != key:
        raise _errors(status.HTTP_409_CONFLICT, f"The pipeline already has a step called {body.step.key}")
    unknown = sorted({*(body.step.after or []), *body.before} - (set(tasks) - {key}))
    if unknown:
        raise _errors(status.HTTP_422_UNPROCESSABLE_CONTENT, f"No other step called {', '.join(unknown)}")


def _edited(source: str, key: str | None, task: dict[str, Any], before: list[str]) -> str:
    try:
        return add(source, task, before) if key is None else change(source, key, task, before)
    except TaskEditError as e:
        raise _errors(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None


def _saved(ws: Workspace, scheduler: Scheduler, pipeline_id: str, source: str) -> PipelineDetail:
    try:
        ws.save(pipeline_id, without_flow_header(source))
    except PipelineValidationError as e:
        raise _errors(status.HTTP_422_UNPROCESSABLE_CONTENT, *e.errors) from None
    d, definitions = _load(ws, pipeline_id)
    used_by = [p for p, x in definitions.items() if x.spec and pipeline_id in x.spec.sub_pipelines]
    return detail_of(d, used_by, ws.root, scheduler)


def _write(request: Request, ws: Workspace, scheduler: Scheduler, store: ConnectionStore, pipeline_id: str,
           key: str | None, body: IngestStepIn) -> PipelineDetail:
    d, definitions = _editable(request, ws, pipeline_id)
    step = body.step
    readers = folder_readers(definitions)
    tasks = {t["key"]: t for t in tasks_of(d.source)}
    old = None
    if key is not None:
        old = _own_step(tasks, key, readers)
    _check_place(tasks, key, body)

    project = ws.project_dir_for(pipeline_id)
    reader = None
    if step.method == "folder":
        if step.pipeline not in readers or step.pipeline == pipeline_id:
            raise _errors(status.HTTP_422_UNPROCESSABLE_CONTENT,
                          f"Pipeline {step.pipeline} doesn't read the shared folder "
                          "(it needs source_dir and tables parameters, like Bronze)")
        reader = definitions[step.pipeline]
    else:
        if not (project / RUNTIME_MODULE).is_file():
            raise _errors(status.HTTP_409_CONFLICT, f"The pipeline's project has no {RUNTIME_MODULE.as_posix()}: "
                                                    "this method needs its Spark runtime")
        check_connection(store, step.method, step.connection, what="step")
        refuse_shared_targets(ws, pipeline_id, {t.target for t in step.tables}, what="step")

    # two steps of one pipeline writing the same bronze table would mix their rows
    mine = written_tables(step.model_dump(), reader)
    for name, task in tasks.items():
        other = step_of(task, readers) if name != key else None
        if other is None:
            continue
        theirs = written_tables(other, definitions.get(other["pipeline"] or ""))
        if step.method == other["method"] == "cdc" and step.connection == other["connection"]:
            raise _errors(status.HTTP_409_CONFLICT, f"The step {name} already follows the change log of "
                                                    f"{step.connection}: add the tables to it")
        if shared := mine & theirs:
            raise _errors(status.HTTP_409_CONFLICT,
                          f"The step {name} already writes bronze.{', bronze.'.join(sorted(shared))}: "
                          "a table is ingested once")
    task = task_for(step, d.spec, reader.spec if reader else None, old)
    saved = _saved(ws, scheduler, pipeline_id, _edited(d.source, key, task, body.before))
    if old is not None:
        _forget_log(store, pipeline_id, old, step)
    return saved


def _forget_log(store: ConnectionStore, pipeline_id: str, old: dict[str, Any], new: IngestStep | None = None) -> None:
    """A Database CDC step gone (or reading another database now): drop its PostgreSQL slot, which would keep
    the database's log for ever."""
    step = step_of(old, set())
    if step is None or step["method"] != "cdc":
        return
    if new is not None and new.method == "cdc" and new.connection == step["connection"]:
        return
    if (conn := store.get(step["connection"])) is not None:
        from ..tasks.cdc_ingest import drop_slot

        drop_slot(conn.for_task(), pipeline_id)


def _own_step(tasks: dict[str, dict], key: str, readers: set[str]) -> dict[str, Any]:
    if key not in tasks:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No step '{key}'")
    if step_of(tasks[key], readers) is None:
        raise _errors(status.HTTP_409_CONFLICT, f"{key} isn't an ingestion step the form can show: edit it in the YAML")
    return tasks[key]


@router.get("/{pipeline_id}/ingest-steps", response_model=IngestSteps)
def list_ingest_steps(pipeline_id: str, request: Request, ws: Workspace = Depends(get_workspace)) -> IngestSteps:
    d, definitions = _load(ws, pipeline_id)
    refused = _refused(request, d)
    if _refused(request, d, ingestion=False) is not None:
        return IngestSteps(steps=[], refused=refused[1], generated=generated_by(d) is not None)
    readers = folder_readers(definitions)
    tasks = tasks_of(d.source)
    return IngestSteps(
        steps=[] if refused else [s for t in tasks if (s := step_of(t, readers)) is not None],
        refused=refused[1] if refused else None,
        other_steps=[s for t in tasks if (s := other_step_of(t, readers)) is not None],
        folder_readers=sorted(readers))


@router.post("/{pipeline_id}/ingest-steps", response_model=PipelineDetail, status_code=status.HTTP_201_CREATED)
def add_ingest_step(pipeline_id: str, body: IngestStepIn, request: Request, ws: Workspace = Depends(get_workspace),
                    scheduler: Scheduler = Depends(get_scheduler),
                    store: ConnectionStore = Depends(get_connections)) -> PipelineDetail:
    return _write(request, ws, scheduler, store, pipeline_id, None, body)


@router.put("/{pipeline_id}/ingest-steps/{key}", response_model=PipelineDetail)
def change_ingest_step(pipeline_id: str, key: str, body: IngestStepIn, request: Request,
                       ws: Workspace = Depends(get_workspace), scheduler: Scheduler = Depends(get_scheduler),
                       store: ConnectionStore = Depends(get_connections)) -> PipelineDetail:
    """Replace a step, its method included. A new name is followed wherever the old one is used."""
    return _write(request, ws, scheduler, store, pipeline_id, key, body)


def _write_step(request: Request, ws: Workspace, scheduler: Scheduler, pipeline_id: str, key: str | None,
                body: StepIn) -> PipelineDetail:
    d, definitions = _editable(request, ws, pipeline_id, ingestion=False)
    readers = folder_readers(definitions)
    tasks = {t["key"]: t for t in tasks_of(d.source)}
    kinds = {body.step.kind}
    if key is not None:
        if key not in tasks:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No step '{key}'")
        if (old := other_step_of(tasks[key], readers)) is None:
            raise _errors(status.HTTP_409_CONFLICT, f"{key} can't be changed here: edit it in the YAML tab")
        kinds.add(old["kind"])
    if "search" in kinds and not may_rebuild_search(request):
        raise _errors(status.HTTP_403_FORBIDDEN, SEARCH_REFUSED)
    _check_place(tasks, key, body)
    if key is None or body.step.kind != "code" or tasks[key].get("entrypoint") != body.step.entrypoint:
        check_step(ws, pipeline_id, body.step)
    task = other_task_for(body.step, tasks[key] if key is not None else None)
    if step_of(task, readers) is not None:  # it would skip the Ingestion tab's checks
        raise _errors(status.HTTP_409_CONFLICT, f"Pipeline {body.step.pipeline} loads the shared folder: "
                                                "add it with Ingest tables (Shared folder)")
    return _saved(ws, scheduler, pipeline_id, _edited(d.source, key, task, body.before))


@router.post("/{pipeline_id}/steps", response_model=PipelineDetail, status_code=status.HTTP_201_CREATED)
def add_step(pipeline_id: str, body: StepIn, request: Request, ws: Workspace = Depends(get_workspace),
             scheduler: Scheduler = Depends(get_scheduler)) -> PipelineDetail:
    """Add a step that runs another pipeline or workspace code, or rebuilds the fast search. The workspace's checks
    (the pipeline exists, its parameters, no pipeline that runs itself) are those of saving the YAML."""
    return _write_step(request, ws, scheduler, pipeline_id, None, body)


@router.put("/{pipeline_id}/steps/{key}", response_model=PipelineDetail)
def change_step(pipeline_id: str, key: str, body: StepIn, request: Request, ws: Workspace = Depends(get_workspace),
                scheduler: Scheduler = Depends(get_scheduler)) -> PipelineDetail:
    return _write_step(request, ws, scheduler, pipeline_id, key, body)


@router.delete("/{pipeline_id}/tasks/{key}", response_model=PipelineDetail)
def remove_step(pipeline_id: str, key: str, request: Request, ws: Workspace = Depends(get_workspace),
                scheduler: Scheduler = Depends(get_scheduler),
                store: ConnectionStore = Depends(get_connections)) -> PipelineDetail:
    """Remove any step; the steps that waited for it wait for what it waited for. Tables it wrote stay.

    With sign-in on, only an admin may."""
    if not is_admin(request):
        raise _errors(status.HTTP_403_FORBIDDEN, "Only an admin can delete a step")
    d, definitions = _load(ws, pipeline_id)
    tasks = {t["key"]: t for t in tasks_of(d.source)} if d.spec else {}
    ingestion = key in tasks and step_of(tasks[key], folder_readers(definitions)) is not None
    if (refused := _refused(request, d, ingestion)) is not None:
        raise _errors(*refused)
    if key not in tasks:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No step '{key}'")
    if len(tasks) == 1 and (callers := [c for c in ws.callers_of(pipeline_id) if c != pipeline_id]):
        raise _errors(status.HTTP_409_CONFLICT, f"It is the only step, and {', '.join(callers)} runs this pipeline: "
                                                "a pipeline without steps can't run")
    try:
        source = remove(d.source, key)
    except TaskEditError as e:
        raise _errors(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    saved = _saved(ws, scheduler, pipeline_id, source)
    _forget_log(store, pipeline_id, tasks[key])
    return saved
