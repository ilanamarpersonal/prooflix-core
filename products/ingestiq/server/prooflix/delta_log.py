"""The files of a Delta table's current version, read from its ``_delta_log``.

A Delta table is a folder of Parquet files plus a ``_delta_log`` folder that says
which files make up each version: JSON commits (``00000000000000000012.json``) with
``add`` and ``remove`` actions, and every so often a Parquet checkpoint that holds
the state at that version (``_last_checkpoint`` points at the newest). Files that
were overwritten or removed stay in the folder until they are vacuumed, so reading
every Parquet file of a Delta table would count rows twice. This module replays the
log (newest checkpoint, then the commits after it) to get only the current files.

Supported: classic and multi-part checkpoints, plain (unpartitioned or partitioned)
tables. Not supported (the table is then reported unreadable): deletion vectors and
column mapping, which change how the Parquet files must be read.

``snapshot`` keeps what it read until the table changes, and uses the smallest and largest values the
log has per file to say which files can hold a value (``Snapshot.may_hold``), so a lookup by key opens
those and not the whole table.
"""

from __future__ import annotations

import json
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

import pyarrow.parquet as pq

LOG = "_delta_log"
_COMMIT = re.compile(r"^(\d{20})\.json$")


class UnsupportedDeltaTable(ValueError):
    """The table uses a Delta feature the catalog can't read."""


@dataclass(frozen=True)
class DeltaFile:
    path: Path
    rows: int | None  # from the log's statistics, when written
    stats: str | None = field(default=None, compare=False, repr=False)  # those statistics, as the log has them (JSON)


def is_delta_table(folder: Path) -> bool:
    return (folder / LOG).is_dir()


def _checkpoint(log: Path) -> tuple[int, list[Path]]:
    """(version, checkpoint files) of the newest checkpoint, or (-1, [])."""
    marker = log / "_last_checkpoint"
    if not marker.is_file():
        return -1, []
    info = json.loads(marker.read_text())
    version = int(info["version"])
    parts = info.get("parts")
    if parts:
        files = [log / f"{version:020d}.checkpoint.{i:010d}.{parts:010d}.parquet" for i in range(1, parts + 1)]
    else:
        files = [log / f"{version:020d}.checkpoint.parquet"]
    if not all(f.is_file() for f in files):
        return -1, []  # the commits are still there: replay them all
    return version, files


def _rows(stats: str | None) -> int | None:
    if not stats:
        return None
    try:
        return int(json.loads(stats)["numRecords"])
    except (ValueError, KeyError, TypeError):
        return None


def current_files(table: Path) -> list[DeltaFile]:
    """The Parquet files of the table's current version, in a stable order."""
    log = table / LOG
    live: dict[str, str | None] = {}  # path -> its statistics

    def check_features(metadata: dict | None, protocol: dict | None) -> None:
        if protocol and "deletionVectors" in (protocol.get("readerFeatures") or []):
            raise UnsupportedDeltaTable("deletion vectors")
        mode = ((metadata or {}).get("configuration") or {}).get("delta.columnMapping.mode", "none")
        if mode != "none":
            raise UnsupportedDeltaTable(f"column mapping ({mode})")

    version, checkpoint = _checkpoint(log)
    for part in checkpoint:
        cols = [c for c in ("add", "metaData", "protocol") if c in pq.read_schema(part).names]
        for row in pq.read_table(part, columns=cols).to_pylist():
            if row.get("add"):
                add = row["add"]
                if add.get("deletionVector"):
                    raise UnsupportedDeltaTable("deletion vectors")
                live[add["path"]] = add.get("stats")
            check_features(row.get("metaData"), row.get("protocol"))

    commits = sorted(
        (int(m.group(1)), p) for p in log.iterdir() if (m := _COMMIT.match(p.name)) and int(m.group(1)) > version
    )
    for _, commit in commits:
        for line in commit.read_text().splitlines():
            if not line.strip():
                continue
            action = json.loads(line)
            if "add" in action:
                add = action["add"]
                if add.get("deletionVector"):
                    raise UnsupportedDeltaTable("deletion vectors")
                live[add["path"]] = add.get("stats")
            elif "remove" in action:
                live.pop(action["remove"]["path"], None)
            elif "metaData" in action or "protocol" in action:
                check_features(action.get("metaData"), action.get("protocol"))

    out = []
    for rel, stats in sorted(live.items()):
        path = Path(unquote(rel)) if rel.startswith("/") else table / unquote(rel)
        out.append(DeltaFile(path, _rows(stats), stats))
    return out


# ------------------------------------------------------------ snapshots
INTEGERS = {"TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT"}
KEPT = 256  # tables whose snapshot is kept


@dataclass
class Snapshot:
    """A table's current files, kept until the table changes."""

    files: list[DeltaFile]
    # (name, DuckDB type) of the table's columns, kept here by who described it (api/sql.py); None: not yet
    columns: list[tuple[str, str]] | None = None
    _bounds: dict[str, list[tuple | None]] = field(default_factory=dict, repr=False)

    def _bounds_of(self, column: str) -> list[tuple | None]:
        """Each file's (smallest, largest) value of a column; None when the log doesn't say."""
        if column not in self._bounds:
            out: list[tuple | None] = []
            for f in self.files:
                try:
                    stats = json.loads(f.stats or "{}")
                    out.append((stats["minValues"][column], stats["maxValues"][column]))
                except (ValueError, KeyError, TypeError):
                    out.append(None)
            self._bounds[column] = out
        return self._bounds[column]

    def may_hold(self, column: str, kind: str, values: list[str]) -> list[Path] | None:
        """The files that can have a row whose ``column`` (of DuckDB type ``kind``), written as text, is one of
        ``values``. A file the log has no bounds for is always in. None: the column's type can't be told from
        bounds (only whole numbers and text can: others are rounded or cut in the log)."""
        if kind in INTEGERS:
            wanted = [int(v) for v in values if re.fullmatch(r"-?[0-9]{1,40}", v)]  # other text is no whole number
            fits = int
        elif kind == "VARCHAR":
            wanted, fits = list(values), str
        else:
            return None
        out = []
        for f, b in zip(self.files, self._bounds_of(column)):
            if b is None or type(b[0]) is not fits or type(b[1]) is not fits or any(b[0] <= v <= b[1] for v in wanted):
                out.append(f.path)
        return out


_snapshots: OrderedDict[str, tuple[tuple, Snapshot]] = OrderedDict()  # table folder -> (its log's stamp, snapshot)
_snapshots_lock = threading.Lock()


def _stamp(table: Path) -> tuple:
    """Changes with every commit, and when the table is deleted and made again."""
    log = table / LOG
    newest = max((p.name for p in log.iterdir() if _COMMIT.match(p.name)), default=None)
    out = []
    for name in (newest, "_last_checkpoint"):
        try:
            st = (log / name).stat() if name else None
        except OSError:
            st = None
        out.append((name, st.st_ino, st.st_mtime_ns, st.st_size) if st else None)
    return tuple(out)


def snapshot(table: Path) -> Snapshot:
    """``current_files`` of a table, read again only when its log changed."""
    key, stamp = str(table.resolve()), _stamp(table)
    with _snapshots_lock:
        kept = _snapshots.get(key)
        if kept and kept[0] == stamp:
            _snapshots.move_to_end(key)
            return kept[1]
    # the stamp is from before reading: a commit in between is read, and read once more the next time
    found = Snapshot(current_files(table))
    with _snapshots_lock:
        _snapshots[key] = (stamp, found)
        _snapshots.move_to_end(key)
        while len(_snapshots) > KEPT:
            _snapshots.popitem(last=False)
    return found


def current_version(table: Path) -> int:
    """The table's newest version (the highest commit), or -1 when it has none."""
    log = table / LOG
    versions = [int(m.group(1)) for p in log.iterdir() if (m := _COMMIT.match(p.name))] if log.is_dir() else []
    if versions:
        return max(versions)
    version, _ = _checkpoint(log)
    return version


@dataclass(frozen=True)
class Changes:
    version: int  # the newest version read
    added: list[Path]
    removed: list[Path]
    # True when the changes can't be followed file by file (a schema change, commits already
    # cleaned up, removed files already vacuumed, deletion vectors): rebuild from the whole table
    rebuild: bool
    reason: str = ""


def changes_since(table: Path, since: int) -> Changes:
    """The data files added and removed by the commits after version ``since``."""
    log = table / LOG
    commits = sorted((int(m.group(1)), p) for p in log.iterdir() if (m := _COMMIT.match(p.name)) and int(m.group(1)) > since)
    newest = commits[-1][0] if commits else since
    if commits and commits[0][0] != since + 1:
        return Changes(newest, [], [], True, f"commits {since + 1}..{commits[0][0] - 1} are no longer in the log")
    added: dict[str, None] = {}
    removed: dict[str, None] = {}

    def path_of(rel: str) -> Path:
        return Path(unquote(rel)) if rel.startswith("/") else table / unquote(rel)

    for _, commit in commits:
        for line in commit.read_text().splitlines():
            if not line.strip():
                continue
            action = json.loads(line)
            if "metaData" in action:
                return Changes(newest, [], [], True, "the table's schema or settings changed")
            if "add" in action:
                if action["add"].get("deletionVector"):
                    return Changes(newest, [], [], True, "deletion vectors")
                if action["add"].get("dataChange", True):
                    added[action["add"]["path"]] = None
            elif "remove" in action and action["remove"].get("dataChange", True):
                rel = action["remove"]["path"]
                if rel in added:
                    del added[rel]  # added and removed again within these commits
                else:
                    removed[rel] = None
    gone = [r for r in removed if not path_of(r).is_file()]
    if gone:
        return Changes(newest, [], [], True, f"{len(gone)} removed files are already vacuumed")
    return Changes(newest, [path_of(a) for a in added], [path_of(r) for r in removed], False)
