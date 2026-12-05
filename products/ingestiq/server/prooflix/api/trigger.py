"""The trigger API: systems outside Prooflix (a scheduler, CI, another service) start pipelines.

``/api/v1`` is signed in with a personal token of the ``pipelines`` scope (``mcp_tokens.py``), not
the browser session: ``Authorization: Bearer pfx_...``. The token acts as its user, who needs the
Pipelines tab; a token may be limited to some pipelines, and then the others (and their runs) don't
exist for it (``404``). With users off (``PROOFLIX_AUTH`` false) no token is needed, like the rest
of the API. Calls are limited per token.

    GET  /api/v1/pipelines/{id}          the pipeline and the parameters it declares
    POST /api/v1/pipelines/{id}/runs     start a run: {"parameters": {...}} -> 202 {run_id, status_url, ...}
    GET  /api/v1/runs/{run_id}           the run's status, times, error, outputs and tasks
    POST /api/v1/runs/{run_id}/cancel    stop a run that is running

Parameters are checked like every other run (``pipelines/parameters.py``): a missing required value,
an unknown name or a value of the wrong type answers ``422`` with ``{"detail": {"errors": [...]}}``.
Runs started here have ``trigger`` "api" and ``triggered_by`` the token's user.

``/api/trigger-tokens`` (signed in with the browser session, the Pipelines tab) lists, creates and
revokes the user's pipelines tokens; an admin sees and revokes everyone's.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from ..auth import can_access
from ..engine import PipelineExecutor, RunNotActive
from ..mcp_tokens import DAYS, TokenError, TokenStore
from ..pipelines import PipelineNotFound, PipelineValidationError
from ..runs import Run, RunStore
from .deps import get_executor, get_store, get_workspace

log = logging.getLogger(__name__)

SCOPE = "pipelines"
CALLS_PER_MINUTE = 60  # per token (per server while users are off)


class _Denied(Exception):
    def __init__(self, code: int, detail: str):
        self.code, self.detail = code, detail


class _Limiter:
    """Calls per minute per key."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self._calls: dict[str, deque] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._calls.setdefault(key, deque())
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= self.per_minute:
                return False
            q.append(now)
            return True


_limiter = _Limiter(CALLS_PER_MINUTE)


def _tokens(request: Request) -> TokenStore:
    return request.app.state.mcp_tokens


class Caller:
    """Who is calling: the token (None while users are off) and its user."""

    def __init__(self, token: dict | None, username: str | None):
        self.token, self.username = token, username

    def may_use(self, pipeline_id: str) -> bool:
        allowed = (self.token or {}).get("pipelines")
        return allowed is None or pipeline_id in allowed


def caller(request: Request) -> Caller:
    """Signs the call in with its bearer token (the dependency of every /api/v1 route)."""
    settings = request.app.state.settings
    token = None
    username = None
    if settings.auth:
        header = request.headers.get("authorization", "")
        given = header[7:].strip() if header.lower().startswith("bearer ") else None
        try:
            token = _tokens(request).check(given, SCOPE)
        except TokenError as e:  # fail closed: an unreadable token file signs nobody in
            log.error("%s", e)
            raise _Denied(500, "Tokens can't be checked; see the server log") from None
        if token is None:
            raise _Denied(401, "Give a valid pipelines token: Authorization: Bearer pfx_... (IngestIQ → a pipeline → "
                               "API)")
        user = request.app.state.users.get(token["username"])
        if user is None or user.disabled:
            raise _Denied(401, "The token's user can't sign in")
        if not can_access(user, "/api/pipelines"):
            raise _Denied(403, "The token's user doesn't have the Pipelines tab")
        request.state.user = user
        username = user.username
    if not _limiter.allow(token["id"] if token else "-"):
        raise _Denied(429, f"Too many calls: at most {CALLS_PER_MINUTE} a minute per token")
    return Caller(token, username)


async def denied_handler(request: Request, exc: _Denied) -> JSONResponse:
    headers = {"WWW-Authenticate": 'Bearer realm="prooflix"'} if exc.code == 401 else None
    if exc.code == 429:
        headers = {"Retry-After": "60"}
    return JSONResponse({"detail": exc.detail}, status_code=exc.code, headers=headers)


router = APIRouter(prefix="/api/v1", tags=["trigger"], dependencies=[Depends(caller)])


def _not_found(pipeline_id: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"Pipeline '{pipeline_id}' not found")


def _run_or_404(store: RunStore, who: Caller, run_id: str) -> Run:
    run = store.get(run_id)
    if run is None or not who.may_use(run.pipeline):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Run '{run_id}' not found")
    return run


def _run_out(request: Request, run: Run) -> dict[str, Any]:
    return {
        "run_id": run.id,
        "pipeline": run.pipeline,
        "status": run.status.value,
        "trigger": run.trigger,
        "triggered_by": run.triggered_by,
        "parameters": run.parameters,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "ended_at": run.ended_at,
        "error": run.error,
        "outputs": run.outputs,
        "tasks": {
            k: {"status": t.status.value, "attempt": t.attempt, "started_at": t.started_at, "ended_at": t.ended_at,
                "error": t.error}
            for k, t in run.tasks.items()
        },
        "status_url": f"{request.base_url}api/v1/runs/{run.id}",
    }


class TriggerIn(BaseModel):
    parameters: dict[str, Any] = Field(default_factory=dict)


@router.get("/pipelines/{pipeline_id}")
async def describe_pipeline(pipeline_id: str, request: Request, who: Caller = Depends(caller)) -> dict[str, Any]:
    """The pipeline and its declared parameters: what a run may be given."""
    if not who.may_use(pipeline_id):
        raise _not_found(pipeline_id)
    definition = get_workspace(request).load_all().get(pipeline_id)
    if definition is None:
        raise _not_found(pipeline_id)
    params = definition.spec.parameters if definition.spec else {}
    return {
        "id": pipeline_id,
        "name": definition.name,
        "valid": definition.valid,
        "errors": definition.errors,
        "parameters": {
            name: {"type": p.type, "default": p.default, "required": p.required, "description": p.description,
                   "choices": p.choices, "pattern": p.pattern}
            for name, p in params.items()
        },
        "runs_url": f"{request.base_url}api/v1/pipelines/{pipeline_id}/runs",
    }


@router.post("/pipelines/{pipeline_id}/runs", status_code=status.HTTP_202_ACCEPTED)
async def trigger_pipeline(
    pipeline_id: str,
    request: Request,
    body: TriggerIn | None = None,
    who: Caller = Depends(caller),
    executor: PipelineExecutor = Depends(get_executor),
) -> dict[str, Any]:
    """Start a run of the pipeline with these parameters; it runs in the background (poll ``status_url``)."""
    if not who.may_use(pipeline_id):
        raise _not_found(pipeline_id)
    try:
        run = executor.start(pipeline_id, (body or TriggerIn()).parameters, trigger="api",
                             triggered_by=who.username)
    except PipelineNotFound as exc:
        raise _not_found(pipeline_id) from exc
    except PipelineValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"errors": exc.errors}) from exc
    log.info("api run %s of %s by %s (token %s)", run.id, pipeline_id, who.username or "-",
             (who.token or {}).get("name", "-"))
    return _run_out(request, run.model_copy(deep=True))


@router.get("/runs/{run_id}")
async def run_status(run_id: str, request: Request, who: Caller = Depends(caller),
                     store: RunStore = Depends(get_store)) -> dict[str, Any]:
    return _run_out(request, _run_or_404(store, who, run_id))


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: str, request: Request, who: Caller = Depends(caller),
                     store: RunStore = Depends(get_store),
                     executor: PipelineExecutor = Depends(get_executor)) -> dict[str, Any]:
    run = _run_or_404(store, who, run_id)
    if run.status.terminal:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Run is already {run.status.value}")
    try:
        executor.cancel(run_id)
    except RunNotActive as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "Run is not active on this server") from exc
    return _run_out(request, _run_or_404(store, who, run_id))


# ------------------------------------------------------------ token management (browser session)
tokens_router = APIRouter(prefix="/api/trigger-tokens", tags=["trigger"])


class TokenIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    days: int = 90
    pipelines: list[str] | None = Field(default=None, description="Only these pipelines; none for every pipeline")


def _user(request: Request):
    return getattr(request.state, "user", None)


@tokens_router.get("")
def list_tokens(request: Request, everyone: bool = False) -> dict[str, Any]:
    """The user's pipelines tokens (``everyone=true``: every user's, admins only), and the choices for a new one."""
    user = _user(request)
    if everyone and user is not None and user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an admin sees everyone's tokens")
    try:
        tokens = _tokens(request).list(None if everyone or user is None else user.username, SCOPE)
    except TokenError as e:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, str(e)) from None
    return {"tokens": tokens, "users": request.app.state.settings.auth, "days": list(DAYS),
            "admin": user is None or user.role == "admin", "base_url": f"{request.base_url}api/v1"}


@tokens_router.post("")
def create_token(body: TokenIn, request: Request) -> dict[str, Any]:
    """A new pipelines token, returned once (``token``); then only its last four characters are shown."""
    user = _user(request)
    if user is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Users are off on this server: the trigger API needs no token")
    try:
        token, record = _tokens(request).create(user.username, body.name, body.days, SCOPE, body.pipelines)
    except TokenError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    log.info("pipelines token %s created by %s", record["id"], user.username)
    return {"token": token, **record}


@tokens_router.delete("/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_token(token_id: str, request: Request) -> Response:
    """Revoke a pipelines token: the user's own; an admin can revoke anyone's."""
    user = _user(request)
    owner = None if user is None or user.role == "admin" else user.username
    try:
        found = _tokens(request).revoke(token_id, owner, SCOPE)
    except TokenError as e:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, str(e)) from None
    if not found:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such token")
    log.info("pipelines token %s revoked by %s", token_id, user.username if user else "-")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
