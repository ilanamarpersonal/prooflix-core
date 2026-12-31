"""``/api/worker`` routes: what a distributed run's worker asks the server (``run_workers.py``, ``worker.py``).

Signed in with the run's own token (``Authorization: Bearer``), never with a user's session: it is random, belongs to
one worker of one run and stops working when that ends. A user can do nothing here, an admin included.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from ..run_workers import BadToken, NotAllowed, RunWorkers, Worker

router = APIRouter(prefix="/api/worker", tags=["worker"], include_in_schema=False)
MAX_BODY = 16 << 20  # a task's output is a summary, not data


def _pool(request: Request) -> RunWorkers:
    pool = request.app.state.executor.compute
    if pool is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This server runs tasks itself (PROOFLIX_COMPUTE=local)")
    length = request.headers.get("content-length", "0" if request.method == "GET" else "")
    if not length.isdigit() or int(length) > MAX_BODY:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE,
                            f"A worker's message is at most {MAX_BODY >> 20} MB: return a summary, write data to tables")
    return pool


def _token(request: Request) -> str:
    kind, _, token = request.headers.get("authorization", "").partition(" ")
    if kind.lower() != "bearer" or not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "A worker's token is needed")
    return token


# async: both run on the event loop, where the workers' state lives
async def pool_of(request: Request) -> RunWorkers:
    return _pool(request)


async def worker_of(request: Request, pool: RunWorkers = Depends(pool_of)) -> Worker:
    try:
        return pool.worker_of(_token(request))
    except BadToken:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "This worker's run has ended") from None


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Poll(_Body):
    have: list[str] = Field(default_factory=list, max_length=10_000)


class Heartbeat(_Body):
    seq: int
    logs: dict[str, list[str]] = Field(default_factory=dict)
    progress: dict[str, int] = Field(default_factory=dict)


class Result(_Body):
    seq: int
    logs: dict[str, list[str]] = Field(default_factory=dict)
    output: Any = None
    error: str | None = Field(default=None, max_length=100_000)


@router.post("/register")
async def register(request: Request, pool: RunWorkers = Depends(pool_of)) -> dict:
    try:
        return pool.register(_token(request))
    except BadToken:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "This token was used already, or its run has ended") from None


@router.get("/package")
async def package(pool: RunWorkers = Depends(pool_of), worker: Worker = Depends(worker_of)) -> Response:
    return Response(pool.package_of(worker), media_type="application/gzip")


@router.post("/next")
async def next_call(body: Poll, pool: RunWorkers = Depends(pool_of), worker: Worker = Depends(worker_of)) -> dict:
    return await pool.next_call(worker, body.have)


@router.post("/heartbeat")
async def heartbeat(body: Heartbeat, pool: RunWorkers = Depends(pool_of), worker: Worker = Depends(worker_of)) -> dict:
    return pool.heartbeat(worker, body.seq, body.logs, body.progress)


@router.post("/calls/{call_id}")
async def report(call_id: str, body: Result, pool: RunWorkers = Depends(pool_of),
                 worker: Worker = Depends(worker_of)) -> dict:
    pool.report(worker, call_id, body.seq, body.logs, body.output, body.error)
    return {}


@router.get("/calls/{call_id}/connections/{name}")
async def connection(call_id: str, name: str, pool: RunWorkers = Depends(pool_of),
                     worker: Worker = Depends(worker_of)) -> dict:
    try:
        return pool.connection(worker, call_id, name)
    except NotAllowed as e:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(e)) from None
