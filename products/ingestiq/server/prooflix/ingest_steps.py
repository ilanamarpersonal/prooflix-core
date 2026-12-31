"""Ingestion steps of ordinary pipelines: a step of a hand-written pipeline that is one of the ingestion methods.

The Pipelines tab adds, changes and removes them from a pipeline's graph. They are the same tasks a flow's
Ingest tables step makes (``steps.py``), written into the pipeline's YAML with only that task's lines changed
(``pipelines/task_yaml.py``). Files another screen generates (jobs, exports, computed links) are
changed there: saving them there rewrites the file.

**Tenant.** In a pipeline with a ``tenant_id`` parameter, the step writes that tenant's catalog
(``tenant_id: ${params.tenant_id}``). Not Database CDC: its position in the database's log is kept once for a
pipeline, so it writes the default catalog.
"""

from __future__ import annotations

from typing import Any

import yaml

from .ingestion import FLOW_MARK, ITEMS, METHOD_OF
from .pipelines.models import PipelineSpec
from .pipelines.task_yaml import insert_task, remove_task, replace_task, set_depends_on
from .pipelines.workspace import PipelineDefinition
from .steps import SEARCH_ENTRYPOINT, CodeStep, IngestStep, PipelineStep, SearchStep, task_of
from .tasks import LEGACY_ENTRYPOINTS, is_platform

OtherStep = CodeStep | PipelineStep | SearchStep

GENERATED = "# Managed by "
TENANT = "tenant_id"
TENANT_METHODS = ("query", "stream", "files")


def generated_by(definition: PipelineDefinition) -> str | None:
    """The screen that generates the file ("the Ingestion tab"), or None for a pipeline written by hand."""
    first = definition.source.split("\n", 1)[0]
    if first.startswith(FLOW_MARK):  # flows had a screen of their own once
        return None
    return first[len(GENERATED):].split(":", 1)[0].strip() if first.startswith(GENERATED) else None


def tasks_of(source: str) -> list[dict[str, Any]]:
    """The file's tasks as written (the models would add their defaults)."""
    return [t for t in yaml.safe_load(source)["tasks"]]


def step_of(task: dict[str, Any], readers: set[str]) -> dict[str, Any] | None:
    """The ingestion step a task is, or None: another kind of task, or one whose tables, connection or start date
    come from ``${...}``, which the form can't show."""
    params = task.get("parameters") or {}
    step: dict[str, Any] = {
        "kind": "ingest", "key": task.get("key"), "description": task.get("description"),
        "after": list(task.get("depends_on") or []), "retries": task.get("retries", 0),
        "timeout_seconds": task.get("timeout_seconds"),
    }
    if task.get("type") == "pipeline" and task.get("pipeline") in readers:
        tables = params.get("tables") or []
        if not isinstance(tables, list) or not all(isinstance(t, str) and "${" not in t for t in tables):
            return None
        return step | {"method": "folder", "connection": "", "start_date": None, "pipeline": task["pipeline"],
                       "tables": [{"source": t, "target": t, "columns": [], "watermark": None} for t in tables]}
    method = METHOD_OF.get(task.get("entrypoint") or "") if task.get("type") == "python" else None
    if method is None or method == "upload":
        return None
    tables = params.get(ITEMS.get(method, "tables")) or []
    fixed = [params.get("connection"), params.get("start_date"), tables]
    if not isinstance(tables, list) or "${" in str(fixed):
        return None
    start = params.get("start_date")
    return step | {"method": method, "connection": params.get("connection") or "",
                   "start_date": str(start) if start else None, "pipeline": None, "tables": tables}


def other_step_of(task: dict[str, Any], readers: set[str]) -> dict[str, Any] | None:
    """The step a task is when it isn't an ingestion step, as a flow's: Run pipeline, Run workspace code or Rebuild
    fast search. None: a shell command, or another of Prooflix's own tasks, which have no form."""
    if step_of(task, readers) is not None:
        return None
    params = task.get("parameters") or {}
    step = {"key": task.get("key"), "description": task.get("description"),
            "after": list(task.get("depends_on") or []), "retries": task.get("retries", 0),
            "timeout_seconds": task.get("timeout_seconds")}
    if task.get("type") == "pipeline":
        return step | {"kind": "pipeline", "pipeline": task.get("pipeline"), "parameters": params}
    entrypoint = task.get("entrypoint") or ""
    if task.get("type") != "python":
        return None
    if entrypoint == SEARCH_ENTRYPOINT:
        types = params.get("types") or []
        if not isinstance(types, list) or "${" in str(params):
            return None
        return step | {"kind": "search", "types": types, "full": bool(params.get("full"))}
    if entrypoint in METHOD_OF or entrypoint in LEGACY_ENTRYPOINTS or is_platform(entrypoint):
        return None
    return step | {"kind": "code", "entrypoint": entrypoint, "arguments": params}


def other_task_for(step: OtherStep, old: dict[str, Any] | None) -> dict[str, Any]:
    """The task such a step is written as. ``old``: the task it replaces."""
    task = task_of(step)
    if old is not None:
        task |= {k: v for k, v in old.items() if k in ("reads", "writes")}
    if not task["parameters"]:
        del task["parameters"]
    return task


def _own_parameters(task: dict[str, Any]) -> set[str]:
    """The parameters the form sets; the others (dates, a reset) are kept when a step is changed."""
    if task["type"] == "pipeline":
        return {"tables"}
    return {"connection", "start_date", "tables", *ITEMS.values()}


def task_for(step: IngestStep, spec: PipelineSpec, reader: PipelineSpec | None, old: dict[str, Any] | None) -> dict:
    """The task a step is written as. ``old``: the task it replaces, whose other settings stay when it still
    calls the same thing."""
    task = task_of(step)
    params = task["parameters"]
    called = ("type", "entrypoint", "pipeline")
    if old is not None and all(old.get(k) == task.get(k) for k in called):
        own = _own_parameters(task)
        params |= {k: v for k, v in (old.get("parameters") or {}).items() if k not in own}
        task |= {k: v for k, v in old.items() if k in ("reads", "writes")}
    elif TENANT in spec.parameters and (
            step.method in TENANT_METHODS or (reader is not None and TENANT in reader.parameters)):
        params[TENANT] = f"${{params.{TENANT}}}"
    if not params:
        del task["parameters"]
    return task


def _rewire(source: str, key: str, before: list[str]) -> str:
    """Make exactly the tasks in ``before`` wait for ``key``."""
    for task in tasks_of(source):
        if task["key"] == key:
            continue
        depends = list(task.get("depends_on") or [])
        wanted = [d for d in depends if d != key or task["key"] in before]
        if task["key"] in before and key not in wanted:
            wanted.append(key)
        source = set_depends_on(source, task["key"], wanted)
    return source


def add(source: str, task: dict[str, Any], before: list[str]) -> str:
    """The YAML with a new task, written above the first task that waits for it (else last)."""
    keys = [t["key"] for t in tasks_of(source)]
    index = min((keys.index(b) for b in before if b in keys), default=len(keys))
    return _rewire(insert_task(source, task, index), task["key"], before)


def change(source: str, key: str, task: dict[str, Any], before: list[str]) -> str:
    """The YAML with the task ``key`` replaced; a new name is followed by every task and output that uses it."""
    source = replace_task(source, key, task)
    new = task["key"]
    if new != key:
        for other in tasks_of(source):
            depends = list(other.get("depends_on") or [])
            if key in depends:
                source = set_depends_on(source, other["key"], [new if d == key else d for d in depends])
        source = source.replace(f"${{tasks.{key}.", f"${{tasks.{new}.")
    return _rewire(source, new, before)


def remove(source: str, key: str) -> str:
    """The YAML without the task: the tasks that waited for it wait for what it waited for."""
    tasks = {t["key"]: t for t in tasks_of(source)}
    upstream = list(tasks[key].get("depends_on") or [])
    for other in tasks.values():
        depends = list(other.get("depends_on") or [])
        if key in depends:
            kept = [d for d in depends if d != key]
            source = set_depends_on(source, other["key"], kept + [u for u in upstream if u not in kept])
    return remove_task(source, key)


# ------------------------------------------------------------------ which bronze tables they write
def written_tables(step: dict[str, Any], reader: PipelineDefinition | None) -> set[str]:
    """The bronze tables a step writes; a Shared folder step that chooses none writes one for each sub-folder."""
    if step["method"] != "folder" or step["tables"]:
        return {t["target"] for t in step["tables"] if isinstance(t, dict) and t.get("target")}
    source_dir = reader.spec.defaults.get("source_dir") if reader is not None and reader.spec else None
    if reader is None or reader.path is None or not isinstance(source_dir, str) or not source_dir:
        return set()
    folder = reader.path.parent.parent / source_dir
    if not folder.is_dir():
        return set()
    return {p.name for p in folder.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))}


def database_targets(definition: PipelineDefinition) -> set[str]:
    """The bronze tables a pipeline's own ingestion steps write (its runs of the Shared folder's reader aside:
    every pipeline that runs Bronze would count)."""
    if definition.spec is None:
        return set()
    out: set[str] = set()
    for task in definition.spec.tasks:
        if task.type == "python" and (step := step_of(task.model_dump(), set())) is not None:
            out |= {t["target"] for t in step["tables"] if isinstance(t, dict) and t.get("target")}
    return out
