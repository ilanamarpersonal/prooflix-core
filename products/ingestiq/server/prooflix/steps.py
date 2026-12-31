"""A pipeline's steps that have a form (the Add step menu of the pipeline's page), each written as a task:

    ingest    a python task calling a method's platform task (``prooflix.tasks.jdbc_ingest:run``, ...); the
              ``folder`` method (Shared folder) is a pipeline task instead: the pipeline that reads the shared folder
              (Bronze, see ``folder_readers``) with the sub-folders chosen as its ``tables`` parameter
    code      a python task calling a function in the project's ``src/`` (workspace code only, principle 14)
    pipeline  a pipeline task: another pipeline as a child run, with parameters
    search    a python task calling ``prooflix.tasks.fast_search:rebuild``: rebuilds the Object Model's fast-search
              indexes of the types it names (all the types with Fast search on when it names none)

Values pass between steps with ``${params.<name>}`` and ``${tasks.<step>.output.<key>}``. ``ingest_steps.py`` puts
the tasks into the pipeline's YAML.

The **step catalog** tells the forms what a step can call: the functions in the project's ``src/``, read with
``ast`` and never imported, and every pipeline with its declared parameters.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .ingestion import ENTRYPOINTS, ITEMS, TARGET_PATTERN, JobSpec, JobTable
from .pipelines.models import ENTRYPOINT_PATTERN, PIPELINE_ID_PATTERN, TASK_KEY_PATTERN
from .pipelines.workspace import PipelineDefinition
from .runs import RunStatus

# continuous jobs never end, uploads have their own screen; folder: the shared folder, read by its reader pipeline
FlowMethod = Literal["query", "cdc", "stream", "files", "folder"]
MAX_SOURCE_BYTES = 1_000_000  # larger source files are skipped by the catalog


class _Step(BaseModel):
    key: str = Field(pattern=TASK_KEY_PATTERN, max_length=64, description="unique in the pipeline; ${tasks.<key>...}")
    description: str | None = Field(default=None, max_length=500)
    after: list[str] | None = Field(default=None, description="steps it waits for; none: it starts with the run")
    retries: int = Field(default=0, ge=0, le=10)
    timeout_seconds: float | None = Field(default=None, gt=0)


class IngestStep(_Step):
    kind: Literal["ingest"]
    method: FlowMethod = "query"
    connection: str = ""
    start_date: str | None = None
    tables: list[JobTable] = Field(default_factory=list)
    pipeline: str | None = Field(default=None, pattern=PIPELINE_ID_PATTERN,
                                 description="folder: the pipeline that reads the shared folder (Bronze)")

    @model_validator(mode="after")
    def _as_job(self) -> "IngestStep":
        """The method's rules are the job form's: checked, and the tables normalized, by ``JobSpec``. A Shared
        folder step names its reader pipeline and the sub-folders it reads, each into the bronze table of its name
        (none: every sub-folder, new ones included)."""
        if self.method == "folder":
            if not self.pipeline:
                raise ValueError(f"{self.key}: choose the pipeline that reads the shared folder")
            if self.connection:
                raise ValueError(f"{self.key}: a Shared folder step reads no connection")
            for t in self.tables:
                if not re.fullmatch(TARGET_PATTERN, t.source):
                    raise ValueError(f"{self.key}: sub-folder {t.source!r} can't be a bronze table name (a-z, 0-9, _)")
            self.start_date = None
            self.tables = [JobTable(source=t.source, target=t.source) for t in self.tables]
            return self
        if self.pipeline:
            raise ValueError(f"{self.key}: only a Shared folder step names a pipeline")
        if not self.tables:
            raise ValueError(f"{self.key}: add a table")
        job = JobSpec(method=self.method, connection=self.connection, start_date=self.start_date, tables=self.tables)
        self.start_date, self.tables = job.start_date, job.tables
        return self


class CodeStep(_Step):
    kind: Literal["code"]
    entrypoint: str = Field(pattern=ENTRYPOINT_PATTERN, description="module:function in the project's src/")
    arguments: dict[str, Any] = Field(default_factory=dict, description="keyword arguments; may hold ${...}")

    @field_validator("entrypoint")
    @classmethod
    def _workspace_code(cls, v: str) -> str:
        if v.startswith("prooflix."):
            raise ValueError(f"{v}: a code step runs workspace code; ingest with an Ingest tables step")
        if any(part == "ctx" or part.startswith("_") for part in v.split(":")[1:]):
            raise ValueError(f"{v}: choose a public function")
        return v

    @field_validator("arguments")
    @classmethod
    def _no_ctx(cls, v: dict[str, Any]) -> dict[str, Any]:
        if "ctx" in v:
            raise ValueError("ctx is given by Prooflix, not set by the step")
        return v


class PipelineStep(_Step):
    kind: Literal["pipeline"]
    pipeline: str = Field(pattern=PIPELINE_ID_PATTERN)
    parameters: dict[str, Any] = Field(default_factory=dict)


SEARCH_ENTRYPOINT = "prooflix.tasks.fast_search:rebuild"
OBJECT_TYPE_PATTERN = r"^[A-Za-z][A-Za-z0-9_]{0,63}$"


class SearchStep(_Step):
    kind: Literal["search"]
    types: list[Annotated[str, Field(pattern=OBJECT_TYPE_PATTERN)]] = Field(
        default_factory=list, max_length=100, description="object types to rebuild; empty: all with Fast search on")
    full: bool = Field(default=False, description="build each index from scratch; False: apply the table's new "
                                                  "Delta versions (the indexer falls back to a full build itself)")

    @field_validator("types")
    @classmethod
    def _once(cls, v: list[str]) -> list[str]:
        repeated = sorted({t for t in v if v.count(t) > 1})
        if repeated:
            raise ValueError(f"{', '.join(repeated)} is listed twice")
        return v


Step = IngestStep | CodeStep | PipelineStep | SearchStep


def folder_readers(definitions: dict[str, PipelineDefinition]) -> set[str]:
    """The pipelines a Shared folder step can run: valid ones that read the shared folder (a
    ``source_dir`` parameter) and can read only some of its sub-folders (a ``tables`` parameter), like Bronze."""
    return {d.id for d in definitions.values()
            if d.valid and {"source_dir", "tables"} <= set(d.spec.parameters)}


# ------------------------------------------------------------------ YAML
def _ingest_parameters(step: IngestStep) -> dict:
    """The platform task's parameters, as the method's job writes them (without Reset or date ranges)."""
    if step.method == "query":
        return {"connection": step.connection, "start_date": step.start_date,
                "tables": [t.model_dump() for t in step.tables]}
    if step.method == "cdc":
        return {"connection": step.connection, "tables": [
            {"source": t.source, "target": t.target, "columns": t.columns, "keys": t.keys} for t in step.tables]}
    return {"connection": step.connection, "start_date": step.start_date,
            ITEMS[step.method]: [{"source": t.source, "target": t.target, "format": t.format} for t in step.tables]}


def task_of(step: Step) -> dict:
    """The task a step is written as."""
    task: dict[str, Any] = {"key": step.key}
    if step.description:
        task["description"] = step.description
    if isinstance(step, IngestStep) and step.method == "folder":
        tables = [t.source for t in step.tables]
        task |= {"type": "pipeline", "pipeline": step.pipeline, "parameters": {"tables": tables} if tables else {}}
    elif isinstance(step, IngestStep):
        task |= {"type": "python", "entrypoint": ENTRYPOINTS[step.method], "parameters": _ingest_parameters(step)}
    elif isinstance(step, CodeStep):
        task |= {"type": "python", "entrypoint": step.entrypoint, "parameters": step.arguments}
    elif isinstance(step, SearchStep):
        task |= {"type": "python", "entrypoint": SEARCH_ENTRYPOINT, "parameters": {"types": step.types, "full": step.full}}
    else:
        task |= {"type": "pipeline", "pipeline": step.pipeline, "parameters": step.parameters}
    if step.after:
        task["depends_on"] = step.after
    if step.retries:
        task["retries"] = step.retries
    if step.timeout_seconds:
        task["timeout_seconds"] = step.timeout_seconds
    return task


# ------------------------------------------------------------------ step catalog: workspace functions
TYPE_OF = {"str": "string", "int": "integer", "float": "number", "bool": "boolean", "date": "date",
           "datetime.date": "date", "list": "list", "List": "list", "typing.List": "list", "tuple": "list",
           "dict": "object", "Dict": "object", "typing.Dict": "object"}


def _type(annotation: ast.expr | None) -> str:
    """A form field type from a type hint: ``list[str]`` -> list, ``int | None`` -> integer, else any."""
    if annotation is None:
        return "any"
    if isinstance(annotation, ast.Subscript):  # list[str], Optional[int], dict[str, Any]
        base = ast.unparse(annotation.value)
        if base in ("Optional", "typing.Optional"):
            return _type(annotation.slice)
        return TYPE_OF.get(base, "any")
    if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):  # int | None
        sides = [s for s in (annotation.left, annotation.right) if ast.unparse(s) != "None"]
        return _type(sides[0]) if len(sides) == 1 else "any"
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):  # "int" (a string hint)
        try:
            return _type(ast.parse(annotation.value, mode="eval").body)
        except SyntaxError:
            return "any"
    return TYPE_OF.get(ast.unparse(annotation), "any")


def _arguments(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[dict]:
    a = node.args
    positional = a.posonlyargs + a.args
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(a.defaults)) + list(a.defaults)
    pairs = list(zip(positional, defaults)) + list(zip(a.kwonlyargs, a.kw_defaults))
    out = []
    for arg, default in pairs:
        if arg.arg == "ctx":
            continue
        item: dict[str, Any] = {"name": arg.arg, "type": _type(arg.annotation), "required": default is None,
                                "annotation": ast.unparse(arg.annotation) if arg.annotation else None,
                                "default": None}
        if default is not None:
            try:
                item["default"] = ast.literal_eval(default)
            except (ValueError, SyntaxError, TypeError, RecursionError):
                item["default_text"] = ast.unparse(default)  # an expression: shown, not run
        out.append(item)
    return out


def _module_name(src: Path, file: Path) -> str | None:
    parts = list(file.relative_to(src).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts or not all(p.isidentifier() for p in parts):
        return None
    return ".".join(parts)


def workspace_functions(project: Path) -> tuple[list[dict], list[str]]:
    """The public top-level functions in ``<project>/src``, read from their source without running it."""
    src = project / "src"
    found: list[dict] = []
    problems: list[str] = []
    if not src.is_dir():
        return found, problems
    root = src.resolve()
    for file in sorted(src.rglob("*.py")):
        rel = file.relative_to(src)
        if any(p.startswith((".", "__pycache__")) for p in rel.parts) or file.is_symlink():
            continue
        if not file.resolve().is_relative_to(root):
            continue
        module = _module_name(src, file)
        if module is None:
            continue
        try:
            if file.stat().st_size > MAX_SOURCE_BYTES:
                problems.append(f"src/{rel.as_posix()}: larger than 1 MB, skipped")
                continue
            tree = ast.parse(file.read_text(encoding="utf-8"), filename=f"src/{rel.as_posix()}")
        except SyntaxError as e:
            problems.append(f"src/{rel.as_posix()} line {e.lineno}: {e.msg}")
            continue
        except (OSError, UnicodeDecodeError, ValueError) as e:
            problems.append(f"src/{rel.as_posix()}: {e}")
            continue
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name.startswith("_"):
                continue
            doc = ast.get_docstring(node) or ""
            found.append({
                "entrypoint": f"{module}:{node.name}",
                "module": module,
                "name": node.name,
                "file": f"src/{rel.as_posix()}",
                "line": node.lineno,
                "description": doc.split("\n\n", 1)[0].strip() or None,
                "arguments": _arguments(node),
                "takes_ctx": any(x.arg == "ctx" for x in node.args.args + node.args.kwonlyargs),
                "outputs": [],
            })
    return found, problems


def last_outputs(definitions: dict[str, PipelineDefinition], runs) -> dict[str, list[str]]:
    """Per entrypoint, the output keys of its newest successful task run (dict outputs only)."""
    entry: dict[tuple[str, str], str] = {}
    for d in definitions.values():
        if d.spec is None:
            continue
        for t in d.spec.tasks:
            if t.type == "python":
                entry[(d.id, t.key)] = t.entrypoint
    out: dict[str, list[str]] = {}
    for run in runs:  # newest first
        for key, task in run.tasks.items():
            ep = entry.get((run.pipeline, key))
            if ep is None or ep in out or task.status != RunStatus.SUCCEEDED or not isinstance(task.output, dict):
                continue
            out[ep] = sorted(str(k) for k in task.output)[:50]
    return out
