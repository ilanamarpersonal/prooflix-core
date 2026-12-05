"""The trigger API (/api/v1): pipelines tokens, their scope and pipeline list, starting runs with
parameters, their status, cancelling, the call limit and the GUI's token management."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from prooflix.api import trigger as trigger_api
from prooflix.config import Settings
from prooflix.main import create_app
from prooflix.mcp_tokens import TokenError, TokenStore

GOOD = "Correct-horse-9"

TYPED = """name: Typed
parameters:
  run_date: {type: date, required: true, description: The day to load}
  tenant: {type: identifier, default: tenant1, choices: [tenant1, tenant2]}
  limit: {type: integer, default: 10}
tasks:
  - key: greet
    type: shell
    command: echo "${params.run_date} ${params.tenant} ${params.limit}"
"""


@pytest.fixture(autouse=True)
def _fresh_limiter(monkeypatch):
    monkeypatch.setattr(trigger_api, "_limiter", trigger_api._Limiter(trigger_api.CALLS_PER_MINUTE))


@pytest.fixture
def client(sample_workspace, tmp_path: Path):
    (sample_workspace / "pipelines" / "typed.yaml").write_text(TYPED)
    (sample_workspace / "pipelines" / "slow.yaml").write_text("tasks: [{key: wait, type: shell, command: 'sleep 30'}]\n")
    settings = Settings(workspace=sample_workspace, home=tmp_path / "home", client_dist=tmp_path / "no-client",
                        scheduler=False, auth=True, mcp=True)
    with TestClient(create_app(settings), base_url="http://localhost:8000") as c:
        c.post("/api/auth/setup", json={"username": "boss", "password": GOOD})
        c.post("/api/users", json={"username": "dana", "password": GOOD, "tabs": ["pipelines", "objects"]})
        c.post("/api/users", json={"username": "carl", "password": GOOD, "tabs": ["sql"]})
        yield c


def _login(c, name):
    c.post("/api/auth/logout")
    assert c.post("/api/auth/login", json={"username": name, "password": GOOD}).status_code == 200


def _token(c, name="dana", pipelines=None) -> str:
    _login(c, name)
    r = c.post("/api/trigger-tokens", json={"name": "CI", "days": 30, "pipelines": pipelines})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token"].startswith("pfx_") and body["scope"] == "pipelines" and body["pipelines"] == pipelines
    c.post("/api/auth/logout")  # the API is used without the browser session
    return body["token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _wait(c, token, run_id, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = c.get(f"/api/v1/runs/{run_id}", headers=_auth(token)).json()
        if run["status"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
            return run
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not finish")


def test_trigger_with_parameters_and_follow_the_run(client):
    c = client
    token = _token(c)
    info = c.get("/api/v1/pipelines/typed", headers=_auth(token)).json()
    assert info["parameters"]["run_date"] == {"type": "date", "default": None, "required": True,
                                              "description": "The day to load", "choices": None, "pattern": None}
    assert info["parameters"]["tenant"]["choices"] == ["tenant1", "tenant2"]
    assert info["runs_url"] == "http://localhost:8000/api/v1/pipelines/typed/runs"

    r = c.post("/api/v1/pipelines/typed/runs", json={"parameters": {"run_date": "2026-12-01", "limit": "5"}},
               headers=_auth(token))
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["parameters"] == {"run_date": "2026-12-01", "tenant": "tenant1", "limit": 5}  # typed, defaults filled
    assert body["status_url"] == f"http://localhost:8000/api/v1/runs/{body['run_id']}"
    run = _wait(c, token, body["run_id"])
    assert run["status"] == "SUCCEEDED" and run["trigger"] == "api" and run["triggered_by"] == "dana"
    assert run["tasks"]["greet"]["status"] == "SUCCEEDED"

    _login(c, "dana")  # the run shows in the GUI like any other, with who started it
    assert c.get(f"/api/runs/{body['run_id']}").json()["triggered_by"] == "dana"


def test_bad_parameters_and_unknown_pipelines(client):
    c = client
    token = _token(c)
    r = c.post("/api/v1/pipelines/typed/runs", json={"parameters": {}}, headers=_auth(token))
    assert r.status_code == 422 and any("run_date" in e for e in r.json()["detail"]["errors"])
    r = c.post("/api/v1/pipelines/typed/runs", json={"parameters": {"run_date": "2026-12-01", "tenant": "tenant9"}},
               headers=_auth(token))
    assert r.status_code == 422
    r = c.post("/api/v1/pipelines/typed/runs", json={"parameters": {"run_date": "yesterday"}}, headers=_auth(token))
    assert r.status_code == 422
    r = c.post("/api/v1/pipelines/hello_world/runs", json={"parameters": {"nope": 1}}, headers=_auth(token))
    assert r.status_code == 422
    assert c.post("/api/v1/pipelines/nope/runs", headers=_auth(token)).status_code == 404
    assert c.get("/api/v1/pipelines/nope", headers=_auth(token)).status_code == 404
    assert c.get("/api/v1/runs/nope", headers=_auth(token)).status_code == 404
    r = c.post("/api/v1/pipelines/hello_world/runs", headers=_auth(token))  # no body: the defaults
    assert r.status_code == 202 and r.json()["parameters"] == {"who": "world"}


def test_sign_in_with_a_pipelines_token_only(client):
    c = client
    assert c.post("/api/v1/pipelines/hello_world/runs").status_code == 401
    r = c.post("/api/v1/pipelines/hello_world/runs", headers=_auth("pfx_wrong"))
    assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Bearer")

    _login(c, "dana")  # the browser session doesn't open /api/v1
    assert c.post("/api/v1/pipelines/hello_world/runs").status_code == 401
    mcp = c.post("/api/mcp/tokens", json={"name": "Claude", "days": 30}).json()["token"]
    c.post("/api/auth/logout")
    assert c.post("/api/v1/pipelines/hello_world/runs", headers=_auth(mcp)).status_code == 401  # wrong scope

    token = _token(c)
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    assert c.post("/mcp", json=ping, headers=_auth(token)).status_code == 401  # and the other way
    assert c.post("/mcp", json=ping, headers=_auth(mcp)).status_code == 200
    # a pipelines token is no session either: the rest of the API stays closed to it
    assert c.get("/api/pipelines", headers=_auth(token)).status_code == 401

    carl, _ = c.app.state.mcp_tokens.create("carl", "CI", 30, "pipelines")  # a user without the Pipelines tab
    assert c.get("/api/v1/pipelines/hello_world", headers=_auth(carl)).status_code == 403

    c.app.state.users.update("dana", actor="boss", disabled=True)
    assert c.get("/api/v1/pipelines/hello_world", headers=_auth(token)).status_code == 401


def test_a_token_limited_to_some_pipelines(client):
    c = client
    other = _token(c)
    run_id = c.post("/api/v1/pipelines/hello_world/runs", headers=_auth(other)).json()["run_id"]
    token = _token(c, pipelines=["typed"])
    assert c.get("/api/v1/pipelines/typed", headers=_auth(token)).status_code == 200
    assert c.get("/api/v1/pipelines/hello_world", headers=_auth(token)).status_code == 404
    assert c.post("/api/v1/pipelines/hello_world/runs", headers=_auth(token)).status_code == 404
    assert c.get(f"/api/v1/runs/{run_id}", headers=_auth(token)).status_code == 404  # another pipeline's run
    assert c.post(f"/api/v1/runs/{run_id}/cancel", headers=_auth(token)).status_code == 404


def test_cancel(client):
    c = client
    token = _token(c)
    run_id = c.post("/api/v1/pipelines/slow/runs", headers=_auth(token)).json()["run_id"]
    time.sleep(0.2)
    r = c.post(f"/api/v1/runs/{run_id}/cancel", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert _wait(c, token, run_id)["status"] == "CANCELLED"
    assert c.post(f"/api/v1/runs/{run_id}/cancel", headers=_auth(token)).status_code == 409


def test_calls_are_limited_per_token(client, monkeypatch):
    c = client
    monkeypatch.setattr(trigger_api, "_limiter", trigger_api._Limiter(3))
    token = _token(c)
    for _ in range(3):
        assert c.get("/api/v1/pipelines/hello_world", headers=_auth(token)).status_code == 200
    r = c.get("/api/v1/pipelines/hello_world", headers=_auth(token))
    assert r.status_code == 429 and r.headers["retry-after"] == "60"
    assert c.get("/api/v1/pipelines/hello_world", headers=_auth(_token(c))).status_code == 200  # another token


def test_token_management(client):
    c = client
    _token(c, "dana")
    c.app.state.mcp_tokens.create("carl", "old", 30, "pipelines")  # made while carl had the tab
    _login(c, "dana")
    listed = c.get("/api/trigger-tokens").json()
    assert [t["username"] for t in listed["tokens"]] == ["dana"] and "token" not in listed["tokens"][0]
    assert "hash" not in listed["tokens"][0] and listed["base_url"] == "http://localhost:8000/api/v1"
    assert c.get("/api/trigger-tokens", params={"everyone": True}).status_code == 403
    assert c.get("/api/mcp/tokens").json() == []  # the MCP list shows MCP tokens only
    r = c.post("/api/trigger-tokens", json={"name": "x", "days": 5})
    assert r.status_code == 422
    r = c.post("/api/trigger-tokens", json={"name": "x", "days": 30, "pipelines": []})
    assert r.status_code == 422

    _login(c, "carl")  # no Pipelines tab: no token management
    assert c.get("/api/trigger-tokens").status_code == 403

    _login(c, "boss")
    everyone = c.get("/api/trigger-tokens", params={"everyone": True}).json()["tokens"]
    assert sorted(t["username"] for t in everyone) == ["carl", "dana"]
    dana = next(t for t in everyone if t["username"] == "dana")
    assert c.delete(f"/api/mcp/tokens/{dana['id']}").status_code == 404  # the MCP door doesn't revoke it
    _login(c, "dana")
    assert c.delete(f"/api/trigger-tokens/{dana['id']}").status_code == 204
    assert c.delete(f"/api/trigger-tokens/{dana['id']}").status_code == 404
    assert c.get("/api/trigger-tokens").json()["tokens"] == []


def test_users_off_needs_no_token(sample_workspace, tmp_path):
    settings = Settings(workspace=sample_workspace, client_dist=tmp_path / "no-client", scheduler=False, auth=False)
    with TestClient(create_app(settings)) as c:
        r = c.post("/api/v1/pipelines/hello_world/runs", json={"parameters": {"who": "you"}})
        assert r.status_code == 202 and r.json()["triggered_by"] is None
        assert c.post("/api/trigger-tokens", json={"name": "x", "days": 30}).status_code == 409


def test_store_scopes(tmp_path):
    store = TokenStore(tmp_path)
    mcp, _ = store.create("dana", "Claude", 30)
    pipe, rec = store.create("dana", "CI", 30, "pipelines", [" b ", "a", "a"])
    assert rec["pipelines"] == ["a", "b"]
    assert store.check(mcp, "mcp") and store.check(mcp, "pipelines") is None
    assert store.check(pipe, "pipelines") and store.check(pipe, "mcp") is None
    with pytest.raises(TokenError):
        store.create("dana", "x", 30, "mcp", ["a"])
    with pytest.raises(TokenError):
        store.create("dana", "x", 30, "admin")
    # a record from before scopes existed is an MCP token
    import json

    data = json.loads((tmp_path / "mcp_tokens.json").read_text())
    for t in data["tokens"]:
        t.pop("scope", None)
    (tmp_path / "mcp_tokens.json").write_text(json.dumps(data))
    assert store.check(mcp, "mcp") and store.check(pipe, "pipelines") is None
