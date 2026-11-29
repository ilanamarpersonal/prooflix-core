"""``/api/monitoring`` routes: Kubernetes CPU and memory usage, limits and their alerts (the Monitoring tab)."""

from __future__ import annotations

import asyncio
import re

from fastapi import APIRouter, HTTPException, Query, Request, status
from typing import Literal

from pydantic import BaseModel

from ..monitoring import Monitor, MonitoringStore, alerts_notifier

Range = Literal["1h", "6h", "24h", "7d"]

router = APIRouter(prefix="/api/monitoring", tags=["monitoring"])

SERIES_KEY = re.compile(r"^(cluster|node/[^/]{1,253}|namespace/[^/]{1,253}|pod/[^/]{1,253}/[^/]{1,253})$")


def _monitor(request: Request) -> Monitor:
    return request.app.state.monitor


def _store(request: Request) -> MonitoringStore:
    return request.app.state.monitor.store


def _channels(request: Request) -> dict:
    return request.app.state.alert_store.snapshot()["channels"]


class LimitIn(BaseModel):
    name: str
    enabled: bool = True
    resource: str = "memory"  # cpu or memory
    scope: str = "node"  # node, namespace or pod
    target: str = "*"  # a name or a pattern with *
    namespace: str = "*"  # pods only
    kind: str = "percent"  # percent or absolute (cores for CPU, bytes for memory)
    threshold: float
    severity: str = "warning"
    channels: list[str] = []  # [] = every channel of the Alerts tab
    sustained_minutes: int = 2  # above the limit for this long before an alert (0: the first sample)
    cooldown_seconds: int = 900


@router.get("/status")
def get_status(request: Request) -> dict:
    current = _monitor(request).current()
    return {**current["status"], "interval_seconds": current["interval_seconds"], "history": current["history"],
            "ranges": current["ranges"]}


@router.post("/poll")
async def poll_now(request: Request) -> dict:
    """Read the cluster now instead of waiting for the next poll."""
    return await asyncio.to_thread(_monitor(request).poll, alerts_notifier(request.app))


def _range(m: Monitor, range_: str) -> str:
    if range_ not in m.ranges():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"No history for {range_}: samples are kept in memory for an hour; set PROOFLIX_DATABASE_URL "
                            "to keep 7 days, or PROOFLIX_PROMETHEUS_URL to read Prometheus's history")
    return range_


def _by_prefix(series: dict, prefix: str) -> dict:
    return {k[len(prefix):]: v for k, v in series.items() if k.startswith(prefix)}


@router.get("/usage")
def usage(request: Request, range: Range = "1h") -> dict:  # noqa: A002 - the query parameter's name
    """The latest snapshot, with the history of the cluster, every node and every namespace over the range."""
    m = _monitor(request)
    current = m.current()
    series = m.history(_range(m, range), keys=["cluster"], prefixes=["node/", "namespace/"])
    return {
        **current,
        "range": range,
        "series": {
            "cluster": series.get("cluster", []),
            "nodes": _by_prefix(series, "node/"),
            "namespaces": _by_prefix(series, "namespace/"),
        },
    }


@router.get("/history")
def history(request: Request, key: str = Query(..., max_length=520), range: Range = "1h") -> dict:  # noqa: A002
    """One series over the range: ``cluster``, ``node/<name>``, ``namespace/<name>`` or ``pod/<ns>/<name>``."""
    if not SERIES_KEY.match(key):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "key: cluster, node/<name>, namespace/<name> or pod/<namespace>/<name>")
    m = _monitor(request)
    return {"key": key, "range": range, "points": m.history(_range(m, range), keys=[key]).get(key, [])}


@router.get("/limits")
def list_limits(request: Request) -> list[dict]:
    active = _monitor(request).active()
    return [{"id": lid, **lim, "active": active.get(lid, [])} for lid, lim in _store(request).limits().items()]


@router.post("/limits", status_code=status.HTTP_201_CREATED)
def create_limit(body: LimitIn, request: Request) -> dict:
    try:
        lid, lim = _store(request).save_limit(None, body.model_dump(), set(_channels(request)))
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    return {"id": lid, **lim, "active": []}


@router.put("/limits/{lid}")
def update_limit(lid: str, body: LimitIn, request: Request) -> dict:
    try:
        lid, lim = _store(request).save_limit(lid, body.model_dump(), set(_channels(request)))
    except KeyError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No limit {lid}") from None
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    return {"id": lid, **lim, "active": _monitor(request).active().get(lid, [])}


@router.delete("/limits/{lid}", status_code=status.HTTP_204_NO_CONTENT)
def delete_limit(lid: str, request: Request) -> None:
    try:
        _store(request).delete_limit(lid)
    except KeyError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No limit {lid}") from None


@router.get("/channels")
def list_channels(request: Request) -> list[dict]:
    """The Alerts tab's channels a limit can notify: names only, never their settings."""
    return [{"id": cid, "name": ch["name"], "kind": ch["kind"]} for cid, ch in sorted(_channels(request).items())]


@router.get("/alerts")
def recent_alerts(request: Request) -> list[dict]:
    """Recent alerts raised by limits (the Alerts tab's history, Monitoring's entries only)."""
    return [e for e in request.app.state.alert_store.history() if e.get("source") == "monitoring"]
