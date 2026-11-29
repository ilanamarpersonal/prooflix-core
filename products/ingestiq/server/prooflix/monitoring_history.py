"""Monitoring's usage history: the samples Prooflix takes every 30 s, kept for the charts.

- **In PostgreSQL** (the object model's database, ``PROOFLIX_DATABASE_URL``): table
  ``prooflix_monitoring_sample``. Raw samples are kept for ``RAW_KEEP`` (24 hours); every 5 minutes
  the finished 5-minute buckets are rolled up (average and peak) and kept for ``ROLLUP_KEEP``
  (7 days). Older rows are deleted. It survives restarts.
- **In memory** without a database: the last hour of raw samples, lost on restart.

Series keys: ``cluster``, ``node/<name>``, ``namespace/<name>``, ``pod/<namespace>/<name>``.
Reads return about ``POINTS`` points per series whatever the range, averaged into buckets.
"""

from __future__ import annotations

import logging
import threading
from collections import deque

from .ontology_store import OntologyStore, StoreError

log = logging.getLogger(__name__)

RAW = 0  # the ``res`` of a raw sample
ROLLUP = 300  # seconds per rollup bucket (and its ``res``)
RAW_KEEP = 24 * 3600
ROLLUP_KEEP = 7 * 24 * 3600
MEMORY_KEEP = 3600
POINTS = 240  # about this many points per series in a read
RANGES = {"1h": 3600, "6h": 6 * 3600, "24h": 24 * 3600, "7d": 7 * 24 * 3600}

Points = dict[str, tuple[float, float]]  # series key -> (cpu cores, memory bytes)
Series = dict[str, list[tuple[float, float, float]]]  # series key -> [(ts, cpu, memory)]


def bucket_for(seconds: int, interval: int) -> int:
    return max(interval, seconds // POINTS)


def _downsample(points: list[tuple[float, float, float]], bucket: int) -> list[tuple[float, float, float]]:
    out: dict[int, list] = {}
    for ts, cpu, mem in points:
        b = int(ts) // bucket * bucket
        acc = out.setdefault(b, [0.0, 0.0, 0])
        acc[0] += cpu
        acc[1] += mem
        acc[2] += 1
    return [(float(b), c / n, m / n) for b, (c, m, n) in sorted(out.items())]


class MemoryHistory:
    """The last hour, in memory."""

    kind = "memory"
    keep = MEMORY_KEEP

    def __init__(self, interval: int = 30, keep: int = MEMORY_KEEP):
        self.interval = interval
        self.keep = keep
        self._series: dict[str, deque] = {}
        self._lock = threading.Lock()

    def write(self, now: float, points: Points) -> None:
        oldest = now - self.keep
        with self._lock:
            for key, (cpu, mem) in points.items():
                d = self._series.setdefault(key, deque(maxlen=max(2, self.keep // self.interval)))
                d.append((now, cpu, mem))
            for key in [k for k, d in self._series.items() if not d or d[-1][0] < oldest]:
                del self._series[key]  # gone for longer than the history (a deleted pod)

    def read(self, keys: list[str], prefixes: list[str], start: float, end: float) -> Series:
        bucket = bucket_for(int(end - start), self.interval)
        with self._lock:
            wanted = [k for k in self._series if k in keys or any(k.startswith(p) for p in prefixes)]
            raw = {k: [p for p in self._series[k] if start <= p[0] <= end] for k in wanted}
        return {k: (_downsample(v, bucket) if bucket > self.interval else v) for k, v in raw.items()}

    def maintain(self, now: float) -> None:
        pass

    def status(self) -> dict:
        return {"store": "memory", "keep_seconds": self.keep, "error": None}


class SqlHistory:
    """Samples in the object model's database (PostgreSQL; SQLite for tests)."""

    kind = "postgresql"
    keep = ROLLUP_KEEP

    def __init__(self, db: OntologyStore, interval: int = 30):
        self.db = db
        self.interval = interval
        self._ready = False
        self._lock = threading.Lock()
        self._rolled_to: float | None = None  # rollups are complete before this time
        self.error: str | None = None

    def _ensure(self) -> None:
        if self._ready:
            return
        with self._lock:
            if self._ready:
                return
            real = "REAL" if self.db.kind == "sqlite" else "DOUBLE PRECISION"
            with self.db.cursor() as cur:
                cur.execute(
                    "CREATE TABLE IF NOT EXISTS prooflix_monitoring_sample (ts BIGINT NOT NULL, res INTEGER NOT NULL, "
                    f"series TEXT NOT NULL, cpu {real} NOT NULL, memory {real} NOT NULL, cpu_max {real}, "
                    f"memory_max {real})"
                )
                cur.execute("CREATE INDEX IF NOT EXISTS prooflix_monitoring_series "
                            "ON prooflix_monitoring_sample (res, series, ts)")
                cur.execute("CREATE INDEX IF NOT EXISTS prooflix_monitoring_time ON prooflix_monitoring_sample (res, ts)")
            self._ready = True

    def _run(self, fn):
        try:
            self._ensure()
            result = fn()
            self.error = None
            return result
        except StoreError as e:
            self.error = str(e)
            raise

    def write(self, now: float, points: Points) -> None:
        rows = [(int(now), RAW, k, cpu, mem) for k, (cpu, mem) in points.items()]

        def go():
            with self.db.cursor() as cur:
                cur.executemany(self.db.sql("INSERT INTO prooflix_monitoring_sample (ts, res, series, cpu, memory) "
                                            "VALUES (?, ?, ?, ?, ?)"), rows)

        self._run(go)

    def maintain(self, now: float) -> None:
        """Roll up the finished 5-minute buckets and delete what is past its retention."""
        done = int(now) // ROLLUP * ROLLUP  # buckets before this are finished

        def go():
            with self.db.cursor() as cur:
                if self._rolled_to is None:
                    cur.execute(self.db.sql("SELECT MAX(ts) FROM prooflix_monitoring_sample WHERE res = ?"), (ROLLUP,))
                    last = cur.fetchall()[0][0]
                    self._rolled_to = (int(last) + ROLLUP) if last is not None else done - RAW_KEEP
                start = max(int(self._rolled_to), done - RAW_KEEP)
                if start < done:
                    cur.execute(self.db.sql(
                        "INSERT INTO prooflix_monitoring_sample (ts, res, series, cpu, memory, cpu_max, memory_max) "
                        "SELECT (ts / ?) * ?, ?, series, AVG(cpu), AVG(memory), MAX(cpu), MAX(memory) "
                        "FROM prooflix_monitoring_sample WHERE res = ? AND ts >= ? AND ts < ? "
                        "GROUP BY 1, 3"), (ROLLUP, ROLLUP, ROLLUP, RAW, start, done))
                cur.execute(self.db.sql("DELETE FROM prooflix_monitoring_sample WHERE res = ? AND ts < ?"),
                            (RAW, int(now) - RAW_KEEP))
                cur.execute(self.db.sql("DELETE FROM prooflix_monitoring_sample WHERE res = ? AND ts < ?"),
                            (ROLLUP, int(now) - ROLLUP_KEEP))
            self._rolled_to = done

        self._run(go)

    def read(self, keys: list[str], prefixes: list[str], start: float, end: float) -> Series:
        span = int(end - start)
        res = RAW if span <= RAW_KEEP else ROLLUP
        bucket = bucket_for(span, self.interval if res == RAW else ROLLUP)
        where = " OR ".join(["series = ?"] * len(keys) + ["series LIKE ?"] * len(prefixes)) or "1 = 0"
        args = [*keys, *[p.replace("%", "").replace("_", "") + "%" for p in prefixes]]

        def go():
            with self.db.cursor() as cur:
                cur.execute(self.db.sql(
                    f"SELECT (ts / ?) * ?, series, AVG(cpu), AVG(memory) FROM prooflix_monitoring_sample "
                    f"WHERE res = ? AND ts >= ? AND ts <= ? AND ({where}) GROUP BY 1, 2"),
                    (bucket, bucket, res, int(start), int(end), *args))
                return cur.fetchall()

        out: Series = {}
        for ts, series, cpu, mem in self._run(go):
            out.setdefault(series, []).append((float(ts), float(cpu), float(mem)))
        for v in out.values():
            v.sort()
        return out

    def status(self) -> dict:
        return {"store": "postgresql" if self.db.kind != "sqlite" else "sqlite", "keep_seconds": ROLLUP_KEEP,
                "error": self.error}
