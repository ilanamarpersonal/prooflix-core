"""Monitoring: CPU and memory of the Kubernetes cluster, and alerts on limits users define.

A background thread samples the cluster every ``INTERVAL`` seconds from its source
(``monitoring_sources.py``: metrics-server by default, Prometheus when ``PROOFLIX_PROMETHEUS_URL`` is
set) and stores the samples (``monitoring_history.py``: PostgreSQL for 7 days, or the last hour in
memory). Charts read Prometheus's own history when it is the source, else the stored samples. After
each sample the limits are checked.

- **Limits** (``PROOFLIX_HOME/monitoring.json``, mode 600): CPU or memory, on nodes, namespaces
  or pods chosen by name pattern (``*`` matches any), above a percentage or an absolute value
  (cores, bytes). Percentages are of a node's allocatable capacity, of a pod's limits (the sum of
  its containers' limits; a pod with a container without a limit has none, so only absolute
  values apply to it) and, for a namespace, of the whole cluster's allocatable capacity.
- **Alerts** go through the Alerts tab's machinery (``alerts.py``): its channels, its delivery and
  its Recent alerts. A limit alerts once every sample of a target has been at or above it for
  ``sustained_minutes`` (a spike doesn't), then not again for that target until
  ``cooldown_seconds`` have passed; crossings in between are counted. When the value falls back
  below the limit, a "resolved" entry is recorded in Recent alerts (not sent). After a restart the
  minutes are counted again from the first sample.
"""

from __future__ import annotations

import fnmatch
import json
import logging
import math
import threading
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from . import kube
from .alerts import SEVERITIES, _write_private
from .monitoring_history import RANGES, ROLLUP, MemoryHistory, SqlHistory, bucket_for
from .monitoring_sources import MetricsServerSource, MetricsSource, SourceError, prometheus_for
from .ontology_store import StoreError, store_for

log = logging.getLogger(__name__)

MONITORING_FILE = "monitoring.json"
INTERVAL = 30  # seconds between samples
RESOURCES = ("cpu", "memory")
SCOPES = ("node", "namespace", "pod")
KINDS = ("percent", "absolute")
MAX_PATTERN = 253  # a Kubernetes name
MAX_MINUTES = 60


class MonitoringFileError(RuntimeError):
    """monitoring.json exists but can't be read: refuse rather than treat it as empty (principle 11)."""


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


# ------------------------------------------------------------ limits
def check_limit(limit: dict, channel_ids: set[str]) -> dict:
    """Validate and normalise a limit. Raises ValueError with a message for the user."""
    try:
        minutes = limit.get("sustained_minutes")
        if minutes is None and limit.get("sustained_polls") is not None:  # limits saved before minutes
            minutes = math.ceil(int(limit["sustained_polls"]) * INTERVAL / 60)
        out = {
            "name": str(limit.get("name") or "").strip(),
            "enabled": bool(limit.get("enabled", True)),
            "resource": limit.get("resource", "memory"),
            "scope": limit.get("scope", "node"),
            "target": str(limit.get("target") or "*").strip(),
            "namespace": str(limit.get("namespace") or "*").strip(),
            "kind": limit.get("kind", "percent"),
            "threshold": float(limit.get("threshold", 0)),
            "severity": limit.get("severity", "warning"),
            "channels": [str(c) for c in limit.get("channels") or []],
            "sustained_minutes": int(2 if minutes is None else minutes),
            "cooldown_seconds": int(limit.get("cooldown_seconds", 900)),
        }
    except (TypeError, ValueError):
        raise ValueError("threshold, sustained_minutes and cooldown_seconds must be numbers") from None
    if not out["name"] or len(out["name"]) > 100:
        raise ValueError("name: 1 to 100 characters")
    if out["resource"] not in RESOURCES:
        raise ValueError("resource: cpu or memory")
    if out["scope"] not in SCOPES:
        raise ValueError("scope: node, namespace or pod")
    if out["kind"] not in KINDS:
        raise ValueError("kind: percent or absolute")
    for key in ("target", "namespace"):
        if not out[key] or len(out[key]) > MAX_PATTERN or any(c.isspace() for c in out[key]):
            raise ValueError(f"{key}: a name or a pattern with * (no spaces, at most {MAX_PATTERN} characters)")
    if out["scope"] != "pod":
        out["namespace"] = "*"
    if not out["threshold"] > 0 or out["threshold"] != out["threshold"]:
        raise ValueError("The limit must be above 0")
    if out["kind"] == "percent" and out["threshold"] > 1000:
        raise ValueError("A percentage limit: above 0 and at most 1000")
    if out["severity"] not in SEVERITIES:
        raise ValueError(f"severity: one of {', '.join(SEVERITIES)}")
    if not 0 <= out["sustained_minutes"] <= MAX_MINUTES:
        raise ValueError(f"For how long: 0 to {MAX_MINUTES} minutes")
    if not 0 <= out["cooldown_seconds"] <= 86400:
        raise ValueError("cooldown: 0 to 86400 seconds")
    unknown = [c for c in out["channels"] if c not in channel_ids]
    if unknown:
        raise ValueError(f"Unknown channel {', '.join(unknown)}; add it in IngestIQ's Alerts tab")
    return out


class MonitoringStore:
    """The limits in ``<home>/monitoring.json`` (in memory when home is None)."""

    def __init__(self, home: Path | None):
        self.file = home / MONITORING_FILE if home is not None else None
        self._memory: dict = {"limits": {}}
        self._lock = threading.RLock()

    def _read(self) -> dict:
        if self.file is None:
            return json.loads(json.dumps(self._memory))
        try:
            data = json.loads(self.file.read_text())
        except FileNotFoundError:
            return {"limits": {}}
        except (OSError, ValueError) as e:
            log.error("%s can't be read: %s", self.file, e)
            raise MonitoringFileError("The monitoring file can't be read; fix or restore it (see the server log)") from None
        if not isinstance(data, dict) or not isinstance(data.get("limits"), dict):
            raise MonitoringFileError("The monitoring file isn't valid; fix or restore it (see the server log)")
        return data

    def _write(self, data: dict) -> None:
        if self.file is None:
            self._memory = json.loads(json.dumps(data))
        else:
            _write_private(self.file, data)

    def limits(self) -> dict[str, dict]:
        with self._lock:
            out = {}
            for lid, lim in self._read()["limits"].items():
                try:
                    out[lid] = check_limit(lim, set(lim.get("channels") or []))  # normalised (old fields)
                except ValueError:
                    out[lid] = lim
            return out

    def save_limit(self, lid: str | None, limit: dict, channel_ids: set[str]) -> tuple[str, dict]:
        checked = check_limit(limit, channel_ids)
        with self._lock:
            data = self._read()
            if lid is not None and lid not in data["limits"]:
                raise KeyError(lid)
            lid = lid or uuid.uuid4().hex[:10]
            data["limits"][lid] = checked
            self._write(data)
            return lid, checked

    def delete_limit(self, lid: str) -> None:
        with self._lock:
            data = self._read()
            if data["limits"].pop(lid, None) is None:
                raise KeyError(lid)
            self._write(data)


# ------------------------------------------------------------ checking limits
def _targets(snapshot: dict, limit: dict) -> list[tuple[str, float, float | None]]:
    """(target label, usage, capacity or None) for every node, namespace or pod the limit covers."""
    res, out = limit["resource"], []
    if limit["scope"] in ("node", "namespace"):
        for n in snapshot[f"{limit['scope']}s"]:
            if fnmatch.fnmatchcase(n["name"], limit["target"]):
                out.append((n["name"], n[res], n[f"{res}_capacity"]))
    else:
        for p in snapshot["pods"]:
            if fnmatch.fnmatchcase(p["namespace"], limit["namespace"]) and fnmatch.fnmatchcase(p["name"], limit["target"]):
                out.append((f"{p['namespace']}/{p['name']}", p[res], p[f"{res}_limit"]))
    return out


def format_value(resource: str, value: float) -> str:
    if resource == "cpu":
        return f"{value * 1000:.0f}m CPU" if value < 1 else f"{value:.2f} CPU cores"
    for unit, size in (("GiB", 2**30), ("MiB", 2**20), ("KiB", 2**10)):
        if value >= size:
            return f"{value / size:.1f} {unit}"
    return f"{value:.0f} B"


def measure(limit: dict, usage: float, capacity: float | None) -> float | None:
    """The value compared with the threshold: a percentage of capacity, or the usage itself."""
    if limit["kind"] == "absolute":
        return usage
    return usage / capacity * 100 if capacity else None


def describe(limit: dict, value: float) -> tuple[str, str]:
    """(value, limit) as text: ("92.1%", "90%") or ("1.2 GiB", "1.0 GiB")."""
    if limit["kind"] == "percent":
        return f"{value:.1f}%", f"{limit['threshold']:g}%"
    return format_value(limit["resource"], value), format_value(limit["resource"], limit["threshold"])


def _points(snapshot: dict) -> dict[str, tuple[float, float]]:
    points = {"cluster": (snapshot["cluster"]["cpu"], snapshot["cluster"]["memory"])}
    points.update({f"node/{n['name']}": (n["cpu"], n["memory"]) for n in snapshot["nodes"]})
    points.update({f"namespace/{n['name']}": (n["cpu"], n["memory"]) for n in snapshot["namespaces"]})
    points.update({f"pod/{p['namespace']}/{p['name']}": (p["cpu"], p["memory"]) for p in snapshot["pods"]})
    return points


# ------------------------------------------------------------ the monitor
Notify = Callable[[dict, list[str], str | None], None]  # (event, channel ids ([] = every channel), note)


class Monitor:
    """Samples the cluster on a thread, stores the samples, checks the limits."""

    def __init__(self, store: MonitoringStore, settings: Callable[[], object] = lambda: None,
                 client_factory=kube.from_environment, interval: int = INTERVAL,
                 clock: Callable[[], float] = time.time, memory: MemoryHistory | None = None):
        self.store = store
        self.settings = settings  # the app's current settings, read on every sample (principle 5)
        self.metrics_server = MetricsServerSource(client_factory)
        self.interval = interval
        self.clock = clock
        self.memory = memory or MemoryHistory(interval)
        self.source_override: MetricsSource | None = None  # tests
        self.snapshot: dict | None = None
        self.status: dict = {"state": "starting", "message": "The first sample hasn't been taken yet", "source": None,
                             "context": None, "server": None, "last_poll": None, "last_success": None}
        self._sql: SqlHistory | None = None
        self._last_maintain = 0.0
        self._state: dict[tuple[str, str], dict] = {}  # (limit id, target) -> since, firing, last, suppressed...
        self._lock = threading.Lock()  # one sample at a time
        self._data_lock = threading.Lock()  # snapshot, status, state
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -------------------------------------------------- source and history
    def source(self) -> MetricsSource:
        if self.source_override is not None:
            return self.source_override
        return prometheus_for(self.settings()) or self.metrics_server

    def sql(self) -> SqlHistory | None:
        """The database history of the current settings (PROOFLIX_DATABASE_URL), or None."""
        settings = self.settings()
        db = store_for(settings) if settings is not None else None
        if db is None:
            self._sql = None
        elif self._sql is None or self._sql.db is not db:
            self._sql = SqlHistory(db, self.interval)
        return self._sql

    def history_status(self) -> dict:
        sql = self.sql()
        if sql is None:
            return self.memory.status()
        return sql.status()

    # -------------------------------------------------- sampling
    def poll(self, notify: Notify | None = None) -> dict:
        """Sample the cluster once, store it and check the limits. Returns the status."""
        with self._lock:
            now = self.clock()
            source = self.source()
            try:
                snapshot = source.read(now)
            except kube.NotConfigured as e:
                return self._set_status(now, "not_configured", str(e), source)
            except (kube.KubeError, SourceError) as e:
                return self._set_status(now, "error", str(e), source)
            self._record(snapshot, now)
            try:
                limits = self.store.limits()
            except MonitoringFileError as e:
                log.error("Limits not checked: %s", e)
                limits = {}
            events = self.evaluate(snapshot, limits, now)
            status = self._set_status(now, "ok", None, source)
        for event, channels, note in events:
            if notify is not None:
                try:
                    notify(event, channels, note)
                except Exception:  # noqa: BLE001 - a broken alerts file must not stop monitoring
                    log.exception("Monitoring alert %s couldn't be recorded", event["id"])
        return status

    def _set_status(self, now: float, state: str, message: str | None, source: MetricsSource) -> dict:
        with self._data_lock:
            self.status = {**self.status, **source.describe(), "state": state, "message": message,
                           "last_poll": _iso(now)}
            if state == "ok":
                self.status["last_success"] = _iso(now)
            elif state == "not_configured":
                self.snapshot = None  # nothing to show: not stale data from another cluster
            return dict(self.status)

    def _record(self, snapshot: dict, now: float) -> None:
        points = _points(snapshot)
        with self._data_lock:
            self.snapshot = snapshot
        self.memory.write(now, points)  # always: the fallback when the database can't be reached
        sql = self.sql()
        if sql is None:
            return
        try:
            sql.write(now, points)
            if now - self._last_maintain >= ROLLUP:
                sql.maintain(now)
                self._last_maintain = now
        except StoreError as e:
            log.warning("Monitoring samples not stored: %s", e)

    # -------------------------------------------------- limits
    def evaluate(self, snapshot: dict, limits: dict[str, dict], now: float) -> list[tuple[dict, list[str], str | None]]:
        """Update each (limit, target)'s state; the alerts to record: (event, channels, note)."""
        events, seen = [], set()
        with self._data_lock:
            for lid, limit in limits.items():
                if not limit.get("enabled", True):
                    continue
                for target, usage, capacity in _targets(snapshot, limit):
                    value = measure(limit, usage, capacity)
                    if value is None:
                        continue  # a percentage of a pod without limits: nothing to compare
                    key = (lid, target)
                    seen.add(key)
                    st = self._state.setdefault(key, {"since": None, "firing": False, "last": None, "suppressed": 0,
                                                      "counted": False, "value": None})
                    st["value"] = value
                    if value < limit["threshold"]:
                        if st["firing"]:
                            events.append((self._event(lid, limit, target, value, "resolved", now, 0), [],
                                           "resolved: recorded only, not sent"))
                        st.update(since=None, firing=False, counted=False)
                        continue
                    st["since"] = st["since"] or now
                    if st["firing"] or now - st["since"] < limit.get("sustained_minutes", 2) * 60:
                        continue  # alerted already, or not above it for long enough yet
                    if st["last"] is not None and now - st["last"] < limit["cooldown_seconds"]:
                        if not st["counted"]:
                            st["suppressed"] += 1  # a new sustained crossing during the cooldown
                            st["counted"] = True
                        continue
                    st["firing"], st["last"] = True, now
                    events.append((self._event(lid, limit, target, value, "firing", now, st["suppressed"]),
                                   limit["channels"], None))
                    st["suppressed"] = 0
            for key in [k for k in self._state if k not in seen]:
                del self._state[key]  # the limit or the target is gone
        return events

    def _event(self, lid: str, limit: dict, target: str, value: float, state: str, now: float, suppressed: int) -> dict:
        shown, threshold = describe(limit, value)
        what = {"cpu": "CPU", "memory": "Memory"}[limit["resource"]]
        minutes = limit.get("sustained_minutes", 2)
        line = (f"{what} of {limit['scope']} {target} is {shown} (limit {threshold}"
                f"{f', above it for {minutes} min' if minutes else ''})" if state == "firing"
                else f"{what} of {limit['scope']} {target} is back to {shown} (limit {threshold})")
        return {
            "id": uuid.uuid4().hex[:12], "at": _iso(now), "source": "monitoring", "state": state,
            "rule_id": lid, "rule": limit["name"], "severity": "info" if state == "resolved" else limit["severity"],
            "pipeline": "", "run_id": "", "task": "", "line": line, "suppressed": suppressed,
            "fields": {"scope": limit["scope"], "target": target, "resource": limit["resource"], "value": shown,
                       "limit": threshold},
        }

    def active(self) -> dict[str, list[dict]]:
        """Limit id -> its targets at or above the limit now (alerted, or not for long enough yet)."""
        out: dict[str, list[dict]] = {}
        with self._data_lock:
            for (lid, target), st in self._state.items():
                if st["since"] is not None:
                    out.setdefault(lid, []).append({"target": target, "value": st["value"], "since": _iso(st["since"]),
                                                    "firing": st["firing"]})
        return out

    # -------------------------------------------------- reading
    def ranges(self) -> list[str]:
        """The chart ranges there is history for."""
        keep = 7 * 24 * 3600 if self.source().has_history else self.history_status()["keep_seconds"]
        return [r for r, s in RANGES.items() if s <= keep]

    def current(self) -> dict:
        with self._data_lock:
            status, snapshot = dict(self.status), self.snapshot
        return {"status": status, "interval_seconds": self.interval, "history": self.history_status(),
                "ranges": self.ranges(), "snapshot": snapshot}

    def history(self, range_: str, keys: list[str] = (), prefixes: list[str] = ()) -> dict[str, list[dict]]:
        """Series over a range ("1h", "6h", "24h", "7d"), from Prometheus when it is the source, else from the
        stored samples (the database, or memory when there is none or it fails)."""
        seconds = RANGES[range_]
        end = self.clock()
        start = end - seconds
        series = None
        source = self.source()
        if source.has_history:
            try:
                series = self._prometheus_history(source, keys, prefixes, start, end,
                                                  bucket_for(seconds, self.interval))
            except SourceError as e:
                log.warning("Prometheus history unavailable, using the stored samples: %s", e)
        if series is None:
            sql = self.sql()
            try:
                series = sql.read(list(keys), list(prefixes), start, end) if sql is not None else None
            except StoreError:
                series = None
            if series is None:
                series = self.memory.read(list(keys), list(prefixes), start, end)
        out = {k: [] for k in keys}
        for k, points in series.items():
            out[k] = [{"at": _iso(t), "cpu": c, "memory": m} for t, c, m in points]
        return out

    @staticmethod
    def _prometheus_history(source, keys, prefixes, start, end, step) -> dict:
        series: dict = {}
        for key in keys:
            if key == "cluster":
                series.update(source.range("cluster", start, end, step))
            elif key.startswith("pod/"):
                series.update(source.range("pod", start, end, step, name=key[len("pod/"):]))
            else:
                kind, _, name = key.partition("/")
                series.update({k: v for k, v in source.range(kind, start, end, step).items() if k == key})
        for prefix in prefixes:
            series.update(source.range(prefix.rstrip("/"), start, end, step))
        return series

    # -------------------------------------------------- the thread
    def start(self, notify: Notify) -> None:
        if self._thread is not None:
            return

        def loop():
            while not self._stop.is_set():
                try:
                    self.poll(notify)
                except Exception:  # noqa: BLE001 - keep sampling whatever happens
                    log.exception("Monitoring sample failed")
                self._stop.wait(self.interval)

        self._thread = threading.Thread(target=loop, name="prooflix-monitoring", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()


def alerts_notifier(app) -> Notify:
    """Record and send monitoring alerts through the Alerts tab's engine (read from app.state on every
    alert, so a workspace switch or restart is followed)."""

    def notify(event: dict, channel_ids: list[str], note: str | None) -> None:
        channels = app.state.alert_store.snapshot()["channels"]
        if note is not None:  # recorded only
            app.state.alerts.fire(event, {}, note=note)
            return
        targets = channel_ids or list(channels)  # none chosen: every channel
        app.state.alerts.fire(event, {c: channels[c] for c in targets if c in channels})

    return notify
