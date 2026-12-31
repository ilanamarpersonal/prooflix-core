"""The code a run's worker executes: the workspace's projects, packed once for the whole run.

A worker has no access to the server's workspace folder, so it gets each project's ``src/``, ``conf/`` and ``seeds/`` as
one archive. The run keeps that version, also when somebody edits a file meanwhile. ``data/`` and ``source/`` aren't in
it: they are folders on a shared volume, and the worker links to them, so task code finds them where it always does.
"""

from __future__ import annotations

import hashlib
import io
import os
import tarfile
from dataclasses import dataclass
from pathlib import Path

FOLDERS = ("src", "conf", "seeds")
LINKS = ("data", "source")
MAX_BYTES = 256 << 20


class PackageError(RuntimeError):
    """The workspace's code can't be packed; the message says why."""


@dataclass(frozen=True)
class CodePackage:
    data: bytes
    sha256: str
    projects: tuple[str, ...]  # relative to the workspace root, "." for the root
    links: dict[str, str]  # "<project>/data" -> the folder it stands for


def build(root: Path, projects: list[Path]) -> CodePackage:
    root = Path(root).resolve()
    buffer, size = io.BytesIO(), 0
    links: dict[str, str] = {}
    names = []
    with tarfile.open(fileobj=buffer, mode="w:gz", compresslevel=1) as tar:
        for project in {p.resolve(): None for p in [root, *projects]}:
            rel = project.relative_to(root)
            names.append(rel.as_posix())
            for name in LINKS:
                if (project / name).exists():
                    links[(rel / name).as_posix()] = str((project / name).resolve())
            for folder in FOLDERS:
                for file in _files(project / folder):
                    size += file.stat().st_size
                    if size > MAX_BYTES:
                        raise PackageError(f"The workspace's code ({', '.join(FOLDERS)}) is over {MAX_BYTES >> 20} MB: "
                                           "keep data in source/ or data/")
                    info = tar.gettarinfo(str(file), arcname=file.relative_to(root).as_posix())
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    with file.open("rb") as f:
                        tar.addfile(info, f)
    data = buffer.getvalue()
    return CodePackage(data, hashlib.sha256(data).hexdigest(), tuple(names), links)


def _files(folder: Path):
    """Regular files only: a symbolic link could bring in files from outside the workspace."""
    if folder.is_symlink():
        return
    for at, dirs, files in os.walk(folder, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__" and not d.startswith("."))
        for name in sorted(files):
            path = Path(at) / name
            if not name.startswith(".") and not name.endswith(".pyc") and path.is_file() and not path.is_symlink():
                yield path


def unpack(data: bytes, sha256: str, target: Path) -> None:
    if hashlib.sha256(data).hexdigest() != sha256:
        raise PackageError("The code package arrived damaged")
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        tar.extractall(target, filter="data")


def pack_unpacked(code: Path, archive: Path) -> None:
    """The worker's code folder for its executors. data/ and source/ stay links: their volumes are mounted there too."""
    with tarfile.open(archive, mode="w:gz", compresslevel=1, dereference=False) as tar:
        tar.add(code, arcname=".")
