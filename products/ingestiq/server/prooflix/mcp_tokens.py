"""Personal tokens: how an app outside Prooflix signs in as a user.

Each token has a ``scope``, the one door it opens (a token never opens the other):

    mcp        the MCP server (``api/mcp.py``): an AI app such as Claude Code or Claude Desktop
    pipelines  the trigger API (``api/trigger.py``, ``/api/v1``): a system that starts pipelines,
               optionally only the pipelines listed in the token's ``pipelines``

Records written before scopes existed are MCP tokens.

A user creates an MCP token in InsightIQ (Objects → Connect an AI app) and a pipelines token in
IngestIQ (a pipeline's API tab). It is shown once; only its
SHA-256 is kept, in ``PROOFLIX_HOME/mcp_tokens.json`` (mode 600, like the users file). A token
acts as its user with that user's current role, tabs and access: a disabled or deleted user's
tokens stop working, and so does an expired or revoked token. At most ``MAX_PER_USER`` per user and scope.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .auth import _write_private

PREFIX = "pfx_"
MAX_PER_USER = 10
DAYS = (7, 30, 90, 365)
MAX_NAME = 80
TOUCH_SECONDS = 60  # last use is written at most once a minute per token
SCOPES = ("mcp", "pipelines")
MAX_PIPELINES = 50  # pipeline ids one token may be limited to


class TokenError(ValueError):
    """A token request that can't be done (too many, a bad name or expiry)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(d: datetime) -> str:
    return d.isoformat(timespec="seconds")


def scope_of(t: dict) -> str:
    return t.get("scope") or "mcp"  # records from before scopes existed


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class TokenStore:
    def __init__(self, home: Path | None):
        self.path = (home / "mcp_tokens.json") if home else None
        self._lock = threading.Lock()
        self._memory: list[dict] = []  # no home (tests without one)

    def _read(self) -> list[dict]:
        if self.path is None:
            return [dict(t) for t in self._memory]
        if not self.path.is_file():
            return []
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError) as e:  # fail closed: an unreadable file signs nobody in
            raise TokenError(f"{self.path} can't be read: {e}") from None
        return list(data.get("tokens", []))

    def _write(self, tokens: list[dict]) -> None:
        if self.path is None:
            self._memory = [dict(t) for t in tokens]
            return
        _write_private(self.path, json.dumps({"tokens": tokens}, indent=2))

    @staticmethod
    def public(t: dict) -> dict:
        out = {k: t.get(k) for k in ("id", "username", "name", "hint", "created", "expires", "last_used")}
        out["scope"] = scope_of(t)
        if out["scope"] == "pipelines":
            out["pipelines"] = t.get("pipelines")  # None: every pipeline
        return out

    def list(self, username: str | None, scope: str = "mcp") -> list[dict]:
        """One user's tokens of a scope (every user's for None: an admin's view), newest first; never the secret."""
        with self._lock:
            tokens = self._read()
        mine = [t for t in tokens if (username is None or t["username"] == username) and scope_of(t) == scope]
        return [self.public(t) for t in sorted(mine, key=lambda t: t["created"], reverse=True)]

    def create(self, username: str, name: str, days: int, scope: str = "mcp",
               pipelines: list[str] | None = None) -> tuple[str, dict]:
        """A new token for the user: (the token, shown once; its public record).

        ``pipelines`` (pipelines scope only) limits the token to those pipeline ids; None allows every one.
        """
        if scope not in SCOPES:
            raise TokenError(f"A token's scope is one of {', '.join(SCOPES)}")
        if pipelines is not None:
            if scope != "pipelines":
                raise TokenError("Only a pipelines token is limited to pipelines")
            pipelines = sorted({p.strip() for p in pipelines if isinstance(p, str) and p.strip()})
            if not pipelines or len(pipelines) > MAX_PIPELINES or any(len(p) > 200 for p in pipelines):
                raise TokenError(f"List 1 to {MAX_PIPELINES} pipelines, or none for every pipeline")
        name = " ".join(name.split())
        if not name or len(name) > MAX_NAME:
            raise TokenError(f"Give the token a name (at most {MAX_NAME} characters), e.g. the app it's for")
        if days not in DAYS:
            raise TokenError(f"A token lasts {', '.join(map(str, DAYS))} days")
        token = PREFIX + secrets.token_urlsafe(32)
        now = _now()
        record = {"id": uuid.uuid4().hex, "username": username, "name": name, "hash": _hash(token),
                  "hint": token[-4:], "created": _iso(now), "expires": _iso(now + timedelta(days=days)),
                  "last_used": None, "scope": scope}
        if scope == "pipelines":
            record["pipelines"] = pipelines
        with self._lock:
            tokens = [t for t in self._read() if t["expires"] > _iso(now)]  # expired ones are dropped
            if sum(t["username"] == username and scope_of(t) == scope for t in tokens) >= MAX_PER_USER:
                raise TokenError(f"You have {MAX_PER_USER} {scope} tokens: revoke one first")
            tokens.append(record)
            self._write(tokens)
        return token, self.public(record)

    def revoke(self, token_id: str, username: str | None, scope: str = "mcp") -> bool:
        """Delete a token of the scope: the user's own, or any for None (an admin). False when there's no such token."""
        with self._lock:
            tokens = self._read()
            keep = [t for t in tokens if not (t["id"] == token_id and scope_of(t) == scope
                                              and (username is None or t["username"] == username))]
            if len(keep) == len(tokens):
                return False
            self._write(keep)
        return True

    def revoke_user(self, username: str) -> None:
        with self._lock:
            tokens = self._read()
            keep = [t for t in tokens if t["username"] != username]
            if len(keep) != len(tokens):
                self._write(keep)

    def check(self, token: str | None, scope: str = "mcp") -> dict | None:
        """The record of a valid, unexpired token of the scope (and its last use noted), or None."""
        if not token or not token.startswith(PREFIX) or len(token) > 200:
            return None
        digest = _hash(token)
        now = _now()
        with self._lock:
            tokens = self._read()
            found = next((t for t in tokens if hmac.compare_digest(t["hash"], digest)), None)
            if found is None or found["expires"] <= _iso(now) or scope_of(found) != scope:
                return None
            last = found.get("last_used")
            if last is None or (now - datetime.fromisoformat(last)).total_seconds() > TOUCH_SECONDS:
                found["last_used"] = _iso(now)
                self._write(tokens)
        return dict(found)
