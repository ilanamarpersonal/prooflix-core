"""``prooflix storage-check <folder>``: may several Spark applications write Delta tables in this folder?

Several writers race to create the same commit files with the log store workers use
(``products/ingestiq/spark/delta-storage``). Every file must have exactly one winner. Run it in the ``prooflix-spark``
image on the real share: on one machine it starts all writers; to race machines against each other, start it on each with
``--writer 0 --of 3``, ``--writer 1 --of 3``, ... and the same ``--name``, then once with ``--count 3``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections import Counter
from pathlib import Path

LOG_STORE = "io.prooflix.delta.CreateOnceFileLogStore"
MAIN = "io.prooflix.delta.StorageCheck"


def _classpath() -> str:
    import pyspark

    return os.environ.get("PROOFLIX_STORAGE_CHECK_CLASSPATH") or str(Path(pyspark.__file__).parent / "jars" / "*")


def _start(folder: Path, writer: int, writers: int, files: int, log_store: str) -> subprocess.Popen:
    java = Path(os.environ["JAVA_HOME"]) / "bin" / "java" if os.environ.get("JAVA_HOME") else "java"
    out = (folder / f"won-{writer}.txt").open("w")
    with out:
        return subprocess.Popen([str(java), "-Xmx256m", "-cp", _classpath(), MAIN, str(folder), str(writer),
                                 str(writers), str(files), log_store], stdout=out, stderr=subprocess.PIPE, text=True)


def _wait(proc: subprocess.Popen) -> None:
    _, err = proc.communicate()
    if proc.returncode and "LATE: " in err:
        raise RuntimeError("New files of another machine show up here late, or its writer stopped. On NFS, mount the "
                           "folder with acdirmin=0,acdirmax=0,lookupcache=pos on every machine")
    if proc.returncode:
        raise RuntimeError(f"A writer failed: {err.strip()[-2000:]}")


def count(folder: Path, writers: int, files: int) -> tuple[int, int]:
    """(files with two or more winners, files with none)."""
    wins: Counter[str] = Counter()
    for w in range(writers):
        lines = (folder / f"won-{w}.txt").read_text().splitlines()
        if lines[-1:] != ["done"]:
            raise RuntimeError(f"Writer {w} hasn't finished")
        wins.update(line for line in lines if line.startswith("won "))
    return sum(1 for n in wins.values() if n > 1), files - len(wins)


def write(folder: Path, writer: int, writers: int, files: int, log_store: str = LOG_STORE) -> None:
    """One writer, on this machine; the others run elsewhere."""
    folder.mkdir(parents=True, exist_ok=True)
    _wait(_start(folder, writer, writers, files, log_store))


def race(folder: Path, writers: int, files: int, log_store: str = LOG_STORE) -> tuple[int, int]:
    """All writers on this machine; the race's files are removed afterwards."""
    folder.mkdir(parents=True)
    try:
        procs = [_start(folder, w, writers, files, log_store) for w in range(writers)]
        try:
            for p in procs:
                _wait(p)
        finally:
            for p in procs:
                if p.poll() is None:
                    p.kill()
        return count(folder, writers, files)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
