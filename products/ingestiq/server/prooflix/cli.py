"""Command line interface: ``prooflix serve | validate | run | worker | storage-check``."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from dataclasses import replace

from .config import DEFAULT_WORKSPACES, Settings
from .workspaces import WorkspaceRegistry


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="prooflix", description=__doc__)
    parser.add_argument(
        "--workspace",
        type=Path,
        default=None,
        help=f"workspace directory (default: the active workspace, from {DEFAULT_WORKSPACES} or $PROOFLIX_WORKSPACES)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="start the API server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true", help="auto-reload on code changes")

    sub.add_parser("validate", help="validate every pipeline in the workspace")

    run = sub.add_parser("run", help="run a pipeline and wait for it to finish")
    run.add_argument("pipeline")
    run.add_argument(
        "-p", "--param", action="append", default=[], metavar="KEY=VALUE",
        help="parameter override; VALUE is parsed as JSON, else used as text (repeatable)",
    )

    sub.add_parser("worker", help="run a distributed run's tasks (started by the server, in a pod)")

    storage = sub.add_parser("storage-check", help="check that several Spark applications can write to a shared folder")
    storage.add_argument("folder", type=Path, help="a folder on the share; the check makes and removes its own in it")
    storage.add_argument("--writers", type=int, default=4, help="writers on this machine")
    storage.add_argument("--files", type=int, default=500, help="commit files they race for")
    storage.add_argument("--name", help="several machines: the race's name, the same on each")
    storage.add_argument("--writer", type=int, help="several machines: this one's number, from 0")
    storage.add_argument("--of", type=int, help="several machines: how many")
    storage.add_argument("--count", type=int, metavar="WRITERS", help="several machines: count, once all have finished")

    args = parser.parse_args(argv)
    if args.command == "worker":  # before any settings: a worker has none of the server's
        from .worker import main as worker

        return worker()
    if args.command == "storage-check":
        return _storage_check(args)
    if args.workspace:
        os.environ["PROOFLIX_WORKSPACE"] = str(args.workspace.expanduser().resolve())
    settings = Settings.from_env()
    if not args.workspace:  # use the workspace that is active in the web client
        registry = WorkspaceRegistry(settings.workspaces_root, settings.workspaces_file, default=settings.workspace)
        settings = replace(settings, workspace=registry.active)

    if args.command == "serve":
        return _serve(args)
    if args.command == "validate":
        return _validate(settings)
    return asyncio.run(_run(settings, args.pipeline, args.param))


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run(
        "prooflix.main:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
        reload_dirs=[str(Path(__file__).parent)] if args.reload else None,
    )
    return 0


def _validate(settings: Settings) -> int:
    from .pipelines import Workspace

    defs = Workspace(settings.workspace).load_all()
    if not defs:
        print(f"No pipelines found in {settings.pipelines_dir}")
        return 1
    ok = True
    for pid, d in defs.items():
        mark = "ok     " if d.valid else "INVALID"
        print(f"{mark} {pid}")
        for err in d.errors:
            print(f"        - {err}")
        ok &= d.valid
    return 0 if ok else 1


def _storage_check(args: argparse.Namespace) -> int:
    import uuid

    from . import storage_check

    several = args.writer is not None or args.count is not None
    if several and not args.name:
        print("Give the race a --name, the same on every machine", file=sys.stderr)
        return 2
    folder = args.folder / f".prooflix-storage-check-{args.name or uuid.uuid4().hex[:8]}"
    try:
        if args.writer is not None:
            storage_check.write(folder, args.writer, args.of or 1, args.files)
            print("This writer is done")
            return 0
        if args.count is not None:
            twice, none = storage_check.count(folder, args.count, args.files)
        else:
            twice, none = storage_check.race(folder, args.writers, args.files)
    except (OSError, RuntimeError) as e:
        print(f"The check failed: {e}", file=sys.stderr)
        return 1
    print(f"{args.files} commit files: {twice} with two winners, {none} with none")
    print("OK: several Spark applications can write here" if not twice and not none
          else "NOT SAFE: keep PROOFLIX_MAX_WORKERS at 1 on this folder")
    return 0 if not twice and not none else 1


async def _run(settings: Settings, pipeline_id: str, raw_params: list[str]) -> int:
    from .engine import PipelineExecutor
    from .pipelines import PipelineError, Workspace
    from .runs import RunStatus, RunStore
    from .runtime import folder_rule

    if settings.compute != "local":
        print("Tasks run in workers here (PROOFLIX_COMPUTE): start the run in the web client or with the API",
              file=sys.stderr)
        return 2
    params = {}
    for item in raw_params:
        key, sep, value = item.partition("=")
        if not sep:
            print(f"Invalid parameter '{item}', expected KEY=VALUE", file=sys.stderr)
            return 2
        params[key] = _parse_value(value)

    from .connections import ConnectionStore

    store = RunStore(settings.runs_dir)
    connections = ConnectionStore(settings.home)  # PROOFLIX_HOME/connections.json, as the server uses

    def connection(name: str) -> dict | None:
        found = connections.get(name)
        return found.for_task() if found is not None else None

    workspace = Workspace(settings.workspace)
    executor = PipelineExecutor(
        workspace, store, max_depth=settings.max_depth, start_date=settings.start_date,
        connections=connection, refuse=folder_rule(settings, workspace),
    )
    try:
        run = await executor.run(pipeline_id, params)
    except PipelineError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    _print_tree(store, run.id, indent=0)
    if run.outputs:
        print("outputs:", json.dumps(run.outputs, indent=2))
    return 0 if run.status == RunStatus.SUCCEEDED else 1


def _parse_value(value: str):
    """JSON values (numbers, true/false, lists, objects) keep their type; anything else is text."""
    try:
        return json.loads(value)
    except ValueError:
        return value


def _print_tree(store, run_id: str, indent: int) -> None:
    run = store.get(run_id)
    pad = "  " * indent
    print(f"{pad}{run.pipeline} [{run.id}] {run.status.value}")
    for task in run.tasks.values():
        line = f"{pad}  - {task.key} ({task.type}) {task.status.value}"
        if task.error:
            line += f": {task.error}"
        print(line)
        if task.child_run_id:
            _print_tree(store, task.child_run_id, indent + 2)


if __name__ == "__main__":
    raise SystemExit(main())
