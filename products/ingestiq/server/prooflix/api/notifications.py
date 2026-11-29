"""``/api/notifications`` routes: where alerts go (Settings & Management → Notifications).

Channels (Email, Slack, Microsoft Teams, webhook), each named; IngestIQ's alert rules and Monitoring's
limits choose among them by name, and their own routes read the channels' names only.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from ..alerts import CHANNEL_KINDS, AlertEngine, AlertStore, public_channel

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


def _store(request: Request) -> AlertStore:
    return request.app.state.alert_store


def _engine(request: Request) -> AlertEngine:
    return request.app.state.alerts


def _fields(fields) -> list[dict]:
    return [{"key": f, "label": lbl, "secret": s, "required": r} for f, lbl, s, r in fields]


class ChannelIn(BaseModel):
    kind: str
    name: str = Field("", max_length=100)
    config: dict = {}  # secrets as "********" keep the saved value (or the copied one, with copy_from)
    copy_from: str | None = Field(None, max_length=48, description="duplicating: the channel whose secrets to keep")


@router.get("/kinds")
def kinds() -> dict:
    return {
        "channels": [{"kind": k, "label": label, "fields": _fields(fields)}
                     for k, (label, fields) in CHANNEL_KINDS.items()],
    }


@router.get("/channels")
def list_channels(request: Request) -> list[dict]:
    """Every channel, secrets masked, with what uses it (alert rules and Monitoring limits)."""
    data = _store(request).snapshot()
    limits = request.app.state.monitor.store.limits()
    out = []
    for cid, ch in sorted(data["channels"].items()):
        used = [f"rule {r['name']}" for r in data["rules"].values() if cid in r.get("channels", [])]
        used += [f"limit {lim['name']}" for lim in limits.values() if cid in lim.get("channels", [])]
        out.append({**public_channel(cid, ch), "used_by": used})
    return out


@router.put("/channels/{cid}")
def save_channel(cid: str, body: ChannelIn, request: Request) -> dict:
    store = _store(request)
    if body.copy_from and body.copy_from not in store.snapshot()["channels"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No channel {body.copy_from} to copy")
    try:
        return public_channel(cid, store.save_channel(cid, body.kind, body.name, body.config, body.copy_from))
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None


@router.delete("/channels/{cid}", status_code=status.HTTP_204_NO_CONTENT)
def delete_channel(cid: str, request: Request) -> None:
    limits = [lim["name"] for lim in request.app.state.monitor.store.limits().values()
              if cid in lim.get("channels", [])]
    if limits:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Used by Monitoring limit {', '.join(limits)}; remove it there first")
    try:
        _store(request).delete_channel(cid)
    except KeyError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No channel {cid}") from None
    except ValueError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from None


@router.post("/channels/{cid}/test")
async def test_channel(cid: str, request: Request) -> dict:
    """Send a test alert to the channel now: {ok, error}."""
    try:
        return await asyncio.to_thread(_engine(request).test_channel, cid)
    except KeyError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No channel {cid}") from None
