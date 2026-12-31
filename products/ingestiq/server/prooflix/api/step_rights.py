"""Deleting a pipeline or one of its steps is for admins (when users are on), whatever the way: the Delete
buttons, the pipeline's YAML, or its file in the Workspace tab.

Ingestion's jobs and flows, and exports, are deleted on their own screens, under those tabs' rules.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml
from fastapi import HTTPException, Request, status

# a pipeline's file, in the workspace or in a project of it (any case: macOS folders ignore it)
_PIPELINE_FILE = re.compile(r"(?:^|/)pipelines/[^/]+\.ya?ml$", re.IGNORECASE)


def is_admin(request: Request) -> bool:
    """An admin, or anyone while users are off."""
    user = getattr(request.state, "user", None)
    return user is None or user.role == "admin"


def _forbidden(message: str) -> HTTPException:
    return HTTPException(status.HTTP_403_FORBIDDEN, detail={"errors": [message]})


def step_keys(source: str) -> set[str]:
    """The keys of the YAML's steps; none when it can't be read."""
    try:
        tasks = yaml.safe_load(source)["tasks"]
        return {str(t["key"]) for t in tasks if isinstance(t, dict) and "key" in t}
    except (yaml.YAMLError, TypeError, KeyError):
        return set()


def check_steps_kept(request: Request, old: str, new: str) -> None:
    """403 when someone other than an admin saves a pipeline without one of its steps."""
    if is_admin(request):
        return
    if gone := sorted(step_keys(old) - step_keys(new)):
        raise _forbidden(f"Only an admin can delete or rename a step in the YAML: {', '.join(gone)}")


def check_may_delete_pipeline(request: Request) -> None:
    if not is_admin(request):
        raise _forbidden("Only an admin can delete a pipeline")


def is_pipeline_file(root: Path, target: Path) -> bool:
    """``target`` (resolved) is a pipeline's file of the workspace ``root``."""
    try:
        rel = target.relative_to(root.resolve()).as_posix()
    except ValueError:
        return False
    return bool(_PIPELINE_FILE.search(rel))


def check_file_steps_kept(request: Request, root: Path, target: Path, new: bytes) -> None:
    """``check_steps_kept`` for a file saved or replaced in the Workspace tab."""
    if not is_admin(request) and target.is_file() and is_pipeline_file(root, target):
        check_steps_kept(request, target.read_text(encoding="utf-8", errors="replace"),
                         new.decode("utf-8", errors="replace"))


def check_may_remove(request: Request, root: Path, target: Path) -> None:
    """403 when someone other than an admin removes a pipeline's file, or a folder that holds one."""
    if is_admin(request):
        return
    files = [target] if target.is_file() else (p for p in target.rglob("*") if p.is_file())
    if any(is_pipeline_file(root, f) for f in files):
        raise _forbidden("Only an admin can delete a pipeline")
