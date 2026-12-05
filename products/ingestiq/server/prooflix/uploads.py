"""Files uploaded in the Ingestion tab (File upload): small datasets loaded into bronze without a connection.

Each bronze table made by uploading has a folder of the workspace's data lake,
``<workspace>/data/_uploads/<table>/``, holding the files as uploaded (one format per table: csv,
json, parquet or avro). The data lake stays out of git, and folders starting with ``_`` are not
tables to the catalog, so the files are kept where the tables are without showing up as one.

Loading a table runs its ingestion job (``upload_<table>``, method ``upload``), which reads the
folder's new files into ``bronze.<table>`` the way a Cloud storage job reads a bucket folder
(``prooflix.tasks.object_ingest:run_uploads``); "Replace" reads every file again and replaces the table.
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path

from .storage import FORMATS, format_of

UPLOADS = Path("data") / "_uploads"
MAX_FILE_BYTES = 1 << 30  # 1 GiB per file: bigger data belongs in a shared folder or cloud storage
MAX_FILES = 1000  # per table
NAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ ()-]{0,199}")
JOB_PREFIX = "upload_"


class UploadError(ValueError):
    """A refused upload; the message says why."""


def folder(root: Path, table: str) -> Path:
    return Path(root) / UPLOADS / table


def job_id(table: str) -> str:
    return JOB_PREFIX + table


def check_name(name: str) -> str:
    """The file's name, if it is a plain name with a format Prooflix reads."""
    if not NAME_PATTERN.fullmatch(name) or ".." in name:
        raise UploadError(f"{name!r}: a file name is letters, digits, spaces and . _ - ( ), up to 200 characters")
    if format_of(name) not in FORMATS:
        raise UploadError(f"{name}: upload csv, tsv, json (or jsonl), parquet or avro files")
    return name


def _files(d: Path) -> list[dict]:
    out = []
    for p in sorted(d.iterdir()) if d.is_dir() else []:
        if p.is_file() and not p.name.startswith("."):
            st = p.stat()
            out.append({"name": p.name, "bytes": st.st_size,
                        "modified": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="seconds")})
    return out


def table_format(root: Path, table: str) -> str | None:
    files = _files(folder(root, table))
    return format_of(files[0]["name"]) if files else None


def tables(root: Path) -> list[dict]:
    """The uploaded tables: [{table, format, files: [{name, bytes, modified}]}]."""
    base = Path(root) / UPLOADS
    out = []
    for d in sorted(base.iterdir()) if base.is_dir() else []:
        if d.is_dir() and not d.name.startswith("."):
            files = _files(d)
            out.append({"table": d.name, "format": format_of(files[0]["name"]) if files else None, "files": files})
    return out


async def save(root: Path, table: str, name: str, chunks: AsyncIterator[bytes], overwrite: bool = False) -> dict:
    """Write one uploaded file into the table's folder; returns {name, bytes, replaced}.

    A file is written under a hidden name first and renamed when complete, so a load never reads half
    a file. The table's files all have one format."""
    import asyncio

    check_name(name)
    d = folder(root, table)
    files = _files(d)
    fmt, current = format_of(name), table_format(root, table)
    if current and fmt != current:
        raise UploadError(f"bronze.{table} is loaded from {current} files: upload {current} files to it, "
                          f"or give the {fmt} files another table")
    target = d / name
    replaced = target.is_file()
    if replaced and not overwrite:
        raise UploadError(f"{name} is uploaded to {table} already: upload it again to replace it")
    if not replaced and len(files) >= MAX_FILES:
        raise UploadError(f"{table} has {MAX_FILES} files: delete some, or load bigger data from a shared folder")
    await asyncio.to_thread(d.mkdir, parents=True, exist_ok=True)
    part = d / f".{name}.part"
    size = 0
    try:
        f = await asyncio.to_thread(open, part, "wb")
        try:
            async for chunk in chunks:
                size += len(chunk)
                if size > MAX_FILE_BYTES:
                    raise UploadError(f"{name} is over {MAX_FILE_BYTES >> 20} MB: load bigger files from a shared "
                                      "folder or cloud storage")
                await asyncio.to_thread(f.write, chunk)
        finally:
            await asyncio.to_thread(f.close)
        if size == 0:
            raise UploadError(f"{name} is empty")
        await asyncio.to_thread(os.replace, part, target)
    finally:
        if part.exists():
            part.unlink()
    return {"name": name, "bytes": size, "replaced": replaced}


def delete_file(root: Path, table: str, name: str) -> bool:
    check_name(name)
    p = folder(root, table) / name
    if not p.is_file():
        return False
    p.unlink()
    return True


def delete_table(root: Path, table: str) -> bool:
    d = folder(root, table)
    if not d.is_dir():
        return False
    shutil.rmtree(d)
    return True
