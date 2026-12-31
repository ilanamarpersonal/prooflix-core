"""Only an admin deletes a pipeline or one of its steps, whatever the way (api/step_rights.py)."""

from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient

from prooflix.config import Settings
from prooflix.main import create_app

GOOD = "Secret123"
TWO = """name: Two
tasks:
  - key: first
    type: python
    entrypoint: work:run
  - key: second
    type: python
    entrypoint: work:run
    depends_on: [first]
"""
ONE = TWO[: TWO.index("  - key: second")]


@pytest.fixture
def signed_in(tmp_path):
    """A workspace with a pipeline, at its root and in a project; sign in as boss (admin) or ann."""
    ws = tmp_path / "ws"
    for folder in (ws, ws / "shop"):
        (folder / "pipelines").mkdir(parents=True)
        (folder / "src").mkdir()
        (folder / "src" / "work.py").write_text("def run(ctx=None):\n    return {}\n")
    (ws / "pipelines" / "two.yaml").write_text(TWO)
    (ws / "shop" / "pipelines" / "shop_two.yaml").write_text(TWO)
    settings = Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "catalog", auth=True)
    with TestClient(create_app(settings)) as c:
        c.post("/api/auth/setup", json={"username": "boss", "password": GOOD})
        c.post("/api/users", json={"username": "ann", "password": GOOD, "tabs": ["pipelines", "workspace"]})

        def login(name):
            c.post("/api/auth/logout")
            assert c.post("/api/auth/login", json={"username": name, "password": GOOD}).status_code == 200
            return c
        yield login, ws


def _import(c, path, text):
    return c.post("/api/workspace/import", json={"overwrite": True, "files": [
        {"path": path, "content_base64": base64.b64encode(text.encode()).decode()}]})


def test_others_cant_delete_a_pipeline_or_a_step(signed_in):
    login, ws = signed_in
    c = login("ann")
    files = {"pipelines/two.yaml": ws / "pipelines/two.yaml",
             "shop/pipelines/shop_two.yaml": ws / "shop/pipelines/shop_two.yaml"}
    refused = [c.delete("/api/pipelines/two"), c.put("/api/pipelines/two", json={"source": ONE}),
               c.delete("/api/pipelines/two/tasks/second")]
    for path in files:
        refused += [c.put("/api/workspace/file", json={"path": path, "content": ONE}), _import(c, path, ONE),
                    c.put("/api/workspace/file", json={"path": path, "content": "tasks: ["}),
                    c.delete("/api/workspace/item", params={"path": path})]
    refused += [c.delete("/api/workspace/item", params={"path": p}) for p in ("pipelines", "shop")]
    for r in refused:
        assert r.status_code == 403 and "Only an admin" in r.text, (r.request.method, r.request.url, r.text)
    assert all(f.read_text() == TWO for f in files.values())


def test_others_still_edit_the_rest(signed_in):
    login, ws = signed_in
    c = login("ann")
    more = TWO + "  - key: third\n    type: python\n    entrypoint: work:run\n"
    assert c.put("/api/pipelines/two", json={"source": more}).status_code == 200
    assert c.put("/api/pipelines/new_one", json={"source": ONE}).status_code == 201
    renamed = more.replace("name: Two", "name: Other")
    assert c.put("/api/workspace/file", json={"path": "pipelines/two.yaml", "content": renamed}).status_code == 200
    assert _import(c, "pipelines/two.yaml", more).status_code == 200
    assert c.delete("/api/workspace/item", params={"path": "src/work.py"}).status_code == 200  # not a pipeline


def test_an_admin_can(signed_in):
    login, ws = signed_in
    c = login("boss")
    assert c.put("/api/pipelines/two", json={"source": ONE}).status_code == 200
    assert c.put("/api/workspace/file", json={"path": "shop/pipelines/shop_two.yaml", "content": ONE}).status_code == 200
    assert c.delete("/api/workspace/item", params={"path": "shop"}).status_code == 200
    assert c.delete("/api/pipelines/two").status_code == 204


def test_updating_a_whole_workspace_keeps_its_steps(signed_in, tmp_path):
    login, _ = signed_in

    def upload(c, text):
        return c.post("/api/workspaces/import", json={"name": "team", "overwrite": True, "activate": False, "files": [
            {"path": "pipelines/two.yaml", "content_base64": base64.b64encode(text.encode()).decode()}]})
    first = upload(login("boss"), TWO)
    assert first.status_code == 201, first.text
    r = upload(login("ann"), ONE)
    assert r.status_code == 403 and "Only an admin" in r.text
    assert upload(login("ann"), TWO).status_code == 201
    assert upload(login("boss"), ONE).status_code == 201


def test_a_fast_search_step_needs_the_object_model_tab(signed_in):
    login, _ = signed_in
    step = {"step": {"kind": "search", "key": "find", "types": [], "full": False}}
    r = login("ann").post("/api/pipelines/two/steps", json=step)
    assert r.status_code == 403 and "Object Model tab" in r.text
    assert login("boss").post("/api/pipelines/two/steps", json=step).status_code == 201
