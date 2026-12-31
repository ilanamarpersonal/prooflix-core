"""A pipeline's name and description, changed from its page: only those lines of the YAML change."""

import pytest
import yaml

from fastapi.testclient import TestClient

from prooflix.config import Settings
from prooflix.ingest_steps import GENERATED
from prooflix.main import create_app
from prooflix.pipelines.details_yaml import set_details

TASKS = "tasks:\n  # the first\n  - {key: go, type: shell, command: echo go}\n"


@pytest.fixture
def client(tmp_path):
    (tmp_path / "ws" / "pipelines").mkdir(parents=True)
    with TestClient(create_app(Settings(workspace=tmp_path / "ws", home=tmp_path / "home", scheduler=False))) as c:
        yield c


@pytest.mark.parametrize("before, name, description, after", [
    ("# top\nname: Old  # shown\ndescription: Was\n\n", "New", "Is", "# top\nname: New  # shown\ndescription: Is\n\n"),
    ("# top\n", "New", None, "# top\nname: New\n"),
    ("name: Old\nparameters: {a: 1}\n", "New", "Is", "name: New\ndescription: Is\nparameters: {a: 1}\n"),
    ("name: Old\ndescription: Was\n\n", "Old", None, "name: Old\n\n"),
    ("name: Old\ndescription: >\n  Two\n  lines\n\n# next\n", "Old", "One", "name: Old\ndescription: One\n\n# next\n"),
    ("name: Old\ndescription:\n", "Old", "Is", "name: Old\ndescription: Is\n"),
    ("name: Old\n", "a: b # c", "yes", "name: 'a: b # c'\ndescription: 'yes'\n"),
])
def test_only_those_lines_change(before, name, description, after):
    assert set_details(before + TASKS, name, description) == after + TASKS


def test_several_lines_and_other_alphabets():
    got = yaml.safe_load(set_details("name: Old\n" + TASKS, "צינור", "one\n\ntwo: 'x'"))
    assert (got["name"], got["description"]) == ("צינור", "one\n\ntwo: 'x'")


def test_the_route(client):
    url = "/api/pipelines/mine"
    assert client.put(url, json={"source": "name: Old\n" + TASKS}).status_code == 201
    r = client.put(f"{url}/details", json={"name": "  E2E ", "description": ""})
    assert r.status_code == 200, r.text
    assert (r.json()["id"], r.json()["name"], r.json()["description"]) == ("mine", "E2E", None)
    assert r.json()["source"] == "name: E2E\n" + TASKS
    for bad in ({"name": " "}, {"name": "a\nb"}, {"name": "x" * 101}):
        assert client.put(f"{url}/details", json=bad).status_code == 422
    assert client.put("/api/pipelines/nothing/details", json={"name": "x"}).status_code == 404
    assert client.put("/api/pipelines/made", json={"source": f"{GENERATED}the Ingestion tab: x\n{TASKS}"}).status_code == 201
    assert client.put("/api/pipelines/made/details", json={"name": "x"}).status_code == 409
