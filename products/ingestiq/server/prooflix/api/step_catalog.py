"""``/api/pipelines/{id}/step-catalog``: what a pipeline's steps can call (``steps.py``), and the checks of a step
that only the workspace can answer.

Under ``/api/pipelines``, so it needs the Pipelines tab, which may run any function of ``src/`` and any pipeline.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from .. import ontology
from ..ingestion import task_project, valid_id
from ..pipelines import Workspace
from ..runs import RunStore
from ..steps import CodeStep, SearchStep, Step, folder_readers, last_outputs, workspace_functions
from .deps import get_store, get_workspace

router = APIRouter(prefix="/api/pipelines", tags=["pipelines"])

SEARCH_TAB = "ontology"
SEARCH_REFUSED = "Rebuild fast search steps need the Object Model tab"


def may_rebuild_search(request: Request) -> bool:
    """A Rebuild fast search step does what the Object Model's Rebuild does, so it needs that tab."""
    user = getattr(request.state, "user", None)
    return user is None or SEARCH_TAB in user.visible_tabs


def _project(ws: Workspace, pipeline_id: str) -> Path:
    """Where the pipeline is (or will be): its own project, else the one with the Spark runtime, else the root."""
    if valid_id(pipeline_id) and ws.exists(pipeline_id):
        return ws.project_dir_for(pipeline_id)
    return task_project(ws) or ws.root


def _relative(ws: Workspace, project: Path) -> str:
    rel = project.resolve().relative_to(ws.root).as_posix()
    return "" if rel == "." else rel


def check_step(ws: Workspace, pipeline_id: str, step: Step) -> None:
    """The function is in the project's src/, the object types have Fast search on; else ``422``."""
    problem = None
    if isinstance(step, CodeStep):
        project = _project(ws, pipeline_id)
        if step.entrypoint not in {f["entrypoint"] for f in workspace_functions(project)[0]}:
            where = _relative(ws, project)
            problem = f"{step.key}: no function {step.entrypoint} in {where + '/' if where else ''}src/"
    elif isinstance(step, SearchStep) and step.types:
        indexed = {t.api_name for t in ontology.load_all(ws.root)[0] if t.index}
        if unknown := [t for t in step.types if t not in indexed]:
            problem = f"{step.key}: no published type with Fast search on: {', '.join(unknown)}"
    if problem:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"errors": [problem]})


class CatalogArgument(BaseModel):
    name: str
    type: str  # a form field: string, integer, number, boolean, date, list, object or any
    required: bool
    annotation: str | None = None
    default: Any = None
    default_text: str | None = None  # a default that is an expression, shown as written


class CatalogFunction(BaseModel):
    entrypoint: str
    module: str
    name: str
    file: str
    line: int
    description: str | None
    arguments: list[CatalogArgument]
    takes_ctx: bool
    outputs: list[str]  # keys of its newest successful run's output; [] until it ran


class CatalogPipeline(BaseModel):
    id: str
    name: str
    description: str | None
    parameters: dict[str, dict]  # name -> declaration (type, default, required, description, choices, pattern)


class CatalogSearchType(BaseModel):
    api_name: str
    table: str  # its source table


class CatalogReader(BaseModel):
    id: str
    name: str
    source_dir: Any = None  # its source_dir parameter's default, e.g. "source"
    file_format: Any = None  # its file_format parameter's default, e.g. "avro"


class StepCatalog(BaseModel):
    project: str  # the project the pipeline is in: code steps call functions in its src/
    functions: list[CatalogFunction]
    pipelines: list[CatalogPipeline]
    problems: list[str]  # source files the catalog couldn't read
    ingest_ready: bool  # the project has the Spark runtime Ingest tables steps need
    can_search: bool = False  # the user may add Rebuild fast search steps (the Object Model tab)
    search_types: list[CatalogSearchType] = []  # published types with Fast search on
    folder_readers: list[CatalogReader] = []  # pipelines a Shared folder step can run (Bronze)


@router.get("/{pipeline_id}/step-catalog", response_model=StepCatalog)
def step_catalog(pipeline_id: str, request: Request, ws: Workspace = Depends(get_workspace),
                 store: RunStore = Depends(get_store)) -> StepCatalog:
    """What the pipeline's steps can call: the public functions in the project's ``src/`` (read with ``ast``, never
    imported) and every valid pipeline with its declared parameters. ``-``: a pipeline that isn't there yet."""
    project = _project(ws, pipeline_id)
    can_search = may_rebuild_search(request)
    search_types = [CatalogSearchType(api_name=t.api_name, table=t.source.table)
                    for t in sorted(ontology.load_all(ws.root)[0], key=lambda t: t.api_name) if t.index] \
        if can_search else []
    definitions = ws.load_all()
    readers = [CatalogReader(id=d.id, name=d.name, source_dir=_default(d, "source_dir"),
                             file_format=_default(d, "file_format"))
               for d in sorted(definitions.values(), key=lambda d: d.id) if d.id in folder_readers(definitions)]
    functions, problems = workspace_functions(project)
    outputs = last_outputs(definitions, store.list(root_only=False, limit=1000))
    for f in functions:
        f["outputs"] = outputs.get(f["entrypoint"], [])
    pipelines = [
        CatalogPipeline(id=d.id, name=d.name, description=d.spec.description,
                        parameters={n: p.model_dump(exclude_none=True) for n, p in d.spec.parameters.items()})
        for d in sorted(definitions.values(), key=lambda d: d.id)
        if d.valid and d.id != pipeline_id
    ]
    return StepCatalog(project=_relative(ws, project), functions=functions, pipelines=pipelines,
                       problems=problems, ingest_ready=task_project(ws) is not None,
                       can_search=can_search, search_types=search_types, folder_readers=readers)


def _default(d, name: str) -> Any:
    """A pipeline parameter's default value (None when it has none)."""
    p = d.spec.parameters.get(name)
    return getattr(p, "default", p) if p is not None else None
