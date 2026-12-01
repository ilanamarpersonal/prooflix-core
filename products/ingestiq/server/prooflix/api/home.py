"""``/api/home``: the live figures on the portal's home page, for the products the signed-in user can open.

Each product's figures come only when the user has a tab that shows them (runs: Pipelines or Ingestion;
objects: Objects or Object Model; the cluster: Monitoring), so the home page never reveals more than the
products themselves do. A product whose figures can't be read (OpenSearch down, no cluster) is left out
rather than failing the page.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Request

from ..auth import TABS
from ..runs import RunStatus
from . import ontology as objects_api

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/home", tags=["home"])
RECENT = timedelta(hours=24)


def _tabs(request: Request) -> set[str]:
    user = objects_api._user(request)
    return set(TABS) if user is None else set(user.visible_tabs)


def _runs(request: Request) -> dict:
    now = datetime.now(timezone.utc)
    runs = request.app.state.store.list(root_only=True, limit=500)
    recent = [r for r in runs if r.created_at >= now - RECENT]
    ended = [r.ended_at for r in runs if r.ended_at]
    return {
        "runs": len(recent),
        "failed": sum(1 for r in recent if r.status == RunStatus.FAILED),
        "running": sum(1 for r in runs if not r.status.terminal),
        "last_finished": max(ended).isoformat() if ended else None,
    }


def _objects(request: Request) -> dict:
    types = objects_api._visible(request)
    searchable = None
    try:
        status = request.app.state.indexer.status(request.app, types)
        if status.get("ok"):
            searchable = sum((t.get("state") or {}).get("docs") or 0 for t in status["types"].values())
    except Exception as e:  # noqa: BLE001 - fast search being down mustn't break the home page
        log.info("Fast search figures unavailable for the home page: %s", e)
    return {"types": len(types), "searchable": searchable}


def _cluster(request: Request) -> dict:
    current = request.app.state.monitor.current()
    snapshot = current.get("snapshot") or {}
    cluster = snapshot.get("cluster") or {}

    def pct(used: str, cap: str) -> float | None:
        return round(100 * cluster[used] / cluster[cap], 1) if cluster.get(cap) else None

    alerts = [e for e in request.app.state.alert_store.history()
              if e.get("source") == "monitoring" and e.get("state") != "resolved" and not e.get("dismissed")]
    return {"state": current["status"].get("state"), "cpu": pct("cpu", "cpu_capacity"),
            "memory": pct("memory", "memory_capacity"), "alerts": len(alerts)}


@router.get("")
def home(request: Request) -> dict:
    """``{products: {ingestiq?, insightiq?, monitoring?}, attention: [{text, href, tone}]}``."""
    tabs = _tabs(request)
    products: dict[str, dict] = {}
    attention: list[dict] = []
    readers = (
        ("ingestiq", {"pipelines", "ingestion"}, _runs),
        ("insightiq", {"objects", "ontology"}, _objects),
        ("monitoring", {"monitoring"}, _cluster),
    )
    for product, needs, read in readers:
        if not tabs & needs:
            continue
        try:
            products[product] = read(request)
        except Exception as e:  # noqa: BLE001 - one product's figures failing leaves the others
            log.warning("Home figures for %s unavailable: %s", product, e)
    runs = products.get("ingestiq")
    if runs and runs["failed"]:
        n = runs["failed"]
        attention.append({"text": f"{n} failed run{'s' if n > 1 else ''} in the last 24 h", "tone": "danger",
                          "href": "/ingestiq/pipelines" if "pipelines" in tabs else "/ingestiq/ingestion"})
    cluster = products.get("monitoring")
    if cluster and cluster["alerts"]:
        n = cluster["alerts"]
        attention.append({"text": f"{n} Kubernetes alert{'s' if n > 1 else ''} to look at", "tone": "warning",
                          "href": "/monitoring/kubernetes/alerts"})
    return {"products": products, "attention": attention}
