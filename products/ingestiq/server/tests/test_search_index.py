"""Fast search: index builds and alias swaps, incremental updates from Delta versions, and search
through the index, with an in-memory stand-in for OpenSearch."""

from __future__ import annotations

import copy
import json
import time
from dataclasses import replace
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from prooflix import delta_log, search_index
from prooflix.config import Settings
from prooflix.main import create_app
from prooflix.search_index import PK, TITLE, Indexer, SearchError


class FakeSearch:
    """The OpenSearch calls search_index uses, in memory; search is a case-insensitive substring match."""

    def __init__(self):
        self.indexes: dict[str, dict[str, dict]] = {}
        self.aliases: dict[str, str] = {}
        self.state: dict[str, dict] = {}
        self.down = False

    def _check(self):
        if self.down:
            raise SearchError("OpenSearch isn't reachable")

    def status(self):
        return {"configured": True, "ok": not self.down, "version": "fake", "error": None}

    def get_state(self, key):
        self._check()
        return self.state.get(key)

    def put_state(self, key, state):
        self.state[key] = state

    def delete_state(self, key):
        self.state.pop(key, None)

    def states(self):
        self._check()
        return dict(self.state)

    def create_index(self, name, mapping):
        self.indexes[name] = {}

    def finish_index(self, name):
        pass

    def refresh(self, name):
        pass

    def _target(self, name):
        return self.aliases.get(name, name)

    def bulk(self, index, ops):
        docs = self.indexes[self._target(index)]
        for op, doc_id, doc in ops:
            if op == "index":
                docs[doc_id] = doc
            else:
                docs.pop(doc_id, None)

    def indices(self, prefix):
        return sorted(n for n in self.indexes if n.startswith(prefix))

    def alias_targets(self, alias):
        return [self.aliases[alias]] if alias in self.aliases else []

    def swap_alias(self, alias, new):
        old = self.alias_targets(alias)
        self.aliases[alias] = new
        return [o for o in old if o != new]

    def delete_index(self, name):
        self.indexes.pop(name, None)

    def count(self, alias):
        return len(self.indexes.get(self._target(alias), {}))

    def search(self, alias, text, fields, limit, offset, without=()):
        self._check()
        docs = self.indexes[self._target(alias)]
        hits = [(k, d) for k, d in sorted(docs.items())
                if k not in without and (not text or text.lower() == k.lower()
                or any(text.lower() in str(d.get(f, "")).lower() for f in fields))]
        return hits[offset : offset + limit]

    def matches(self, alias, text, fields, without=()):
        return len(self.search(alias, text, fields, 10**9, 0, without))

    def existing(self, alias, keys):
        self._check()
        return set(keys) & set(self.indexes[self._target(alias)])


def _commit(log: Path, version: int, *actions: dict) -> None:
    (log / f"{version:020d}.json").write_text("\n".join(json.dumps(a) for a in actions) + "\n")


def _add(path: str) -> dict:
    return {"add": {"path": path, "size": 1, "dataChange": True}}


CUSTOMER = {
    "api_name": "Customer",
    "source": {"table": "tenant1.silver.customers"},
    "primary_key": "customer_id",
    "title": "full_name",
    "index": True,
    "properties": [
        {"api_name": "customer_id", "column": "customer_id"},
        {"api_name": "full_name", "column": "full_name", "searchable": True},
        {"api_name": "city", "column": "city"},
        {"api_name": "email", "column": "email", "sensitive": True, "searchable": True},
    ],
}


@pytest.fixture
def setup(tmp_path: Path):
    ws = tmp_path / "ws"
    (ws / "pipelines").mkdir(parents=True)
    table = ws / "data" / "tenant1" / "silver" / "customers"
    (table / "_delta_log").mkdir(parents=True)
    pq.write_table(pa.table({"customer_id": [1, 2], "full_name": ["Dana Cohen", "Avi Levi"], "city": ["Haifa", "Eilat"],
                             "email": ["d@x.io", "a@x.io"]}), table / "part-0.parquet")
    _commit(table / "_delta_log", 0, {"protocol": {"minReaderVersion": 1, "minWriterVersion": 2}},
            {"metaData": {"id": "x", "configuration": {}}}, _add("part-0.parquet"))
    fake = FakeSearch()
    settings = Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "catalog",
                        search_url="http://fake:9200")
    app = create_app(settings)
    app.state.indexer = Indexer(backend_factory=lambda s: fake if s.search_url else None)
    with TestClient(app) as c:
        yield c, app, fake, table


def _wait(app, name="Customer"):
    for _ in range(200):
        status = app.state.indexer.status(app, {})
        jobs = [j for j in app.state.indexer.jobs.values() if j.type == name]
        if jobs and jobs[-1].state not in ("queued", "running"):
            return jobs[-1]
        time.sleep(0.02)
    raise AssertionError(f"the index job didn't finish: {status}")


def test_changes_since_follows_files(tmp_path: Path):
    t = tmp_path / "t"
    (t / "_delta_log").mkdir(parents=True)
    for name in ("a.parquet", "b.parquet"):
        pq.write_table(pa.table({"id": [1]}), t / name)
    _commit(t / "_delta_log", 0, _add("a.parquet"))
    _commit(t / "_delta_log", 1, {"remove": {"path": "a.parquet", "dataChange": True}}, _add("b.parquet"))
    assert delta_log.current_version(t) == 1
    c = delta_log.changes_since(t, 0)
    assert not c.rebuild and [p.name for p in c.added] == ["b.parquet"] and [p.name for p in c.removed] == ["a.parquet"]
    (t / "a.parquet").unlink()  # vacuumed
    assert delta_log.changes_since(t, 0).rebuild
    _commit(t / "_delta_log", 2, {"metaData": {"id": "x"}})
    assert "schema" in delta_log.changes_since(t, 1).reason


def test_publish_builds_the_index_and_search_uses_it(setup):
    c, app, fake, table = setup
    assert c.post("/api/ontology/publish", json={"type": CUSTOMER}).status_code == 200
    job = _wait(app)
    assert job.state == "done" and job.kind == "full" and job.done == 2
    alias = search_index.alias_name(app.state.workspace.root, "Customer")
    docs = fake.indexes[fake.aliases[alias]]
    assert docs["1"][TITLE] == "Dana Cohen" and docs["1"][PK] == "1"
    assert "email" not in docs["1"]  # sensitive properties never go into the index

    status = c.get("/api/ontology/index").json()["types"]["Customer"]
    assert status["ready"] and status["state"]["docs"] == 2 and status["state"]["fingerprint"] == "delta:0"
    found = c.get("/api/ontology/objects/search", params={"q": "coh"}).json()["groups"][0]
    assert found["engine"] == "index" and [o["pk"] for o in found["objects"]] == ["1"]
    assert found["objects"][0]["properties"]["city"] == "Haifa" and found["total"] == 1
    paged = c.get("/api/ontology/objects/search", params={"type": "Customer", "limit": 1}).json()["groups"][0]
    assert paged["engine"] == "index" and paged["more"] and paged["total"] == 2  # the index counts every match
    assert c.get("/api/ontology/objects/suggest", params={"q": "avi"}).json() == [
        {"type": "Customer", "pk": "2", "title": "Avi Levi"}]
    assert c.get("/api/ontology/objects/types").json()[0]["indexed"] is True

    # OpenSearch down: search falls back to the lake and says so
    fake.down = True
    found = c.get("/api/ontology/objects/search", params={"q": "coh"}).json()["groups"][0]
    assert found["engine"] == "lake" and [o["pk"] for o in found["objects"]] == ["1"]
    fake.down = False


def test_new_delta_versions_update_only_the_changed_objects(setup):
    c, app, fake, table = setup
    c.post("/api/ontology/publish", json={"type": CUSTOMER})
    _wait(app)
    alias = search_index.alias_name(app.state.workspace.root, "Customer")
    first = fake.aliases[alias]
    # v1: a new customer; v2: part-0 rewritten without Avi (deleted) and with Dana renamed
    pq.write_table(pa.table({"customer_id": [3], "full_name": ["Noa Bar"], "city": ["Acre"], "email": ["n@x.io"]}),
                   table / "part-1.parquet")
    _commit(table / "_delta_log", 1, _add("part-1.parquet"))
    pq.write_table(pa.table({"customer_id": [1], "full_name": ["Dana Cohen-Levi"], "city": ["Haifa"],
                             "email": ["d@x.io"]}), table / "part-2.parquet")
    _commit(table / "_delta_log", 2, {"remove": {"path": "part-0.parquet", "dataChange": True}},
            _add("part-2.parquet"))

    app.state.indexer.tick(app)  # what the watcher does every minute
    job = _wait(app)
    assert job.state == "done" and job.kind == "update" and job.total == 3  # keys 1, 2 and 3
    assert fake.aliases[alias] == first  # updated in place, not rebuilt
    docs = fake.indexes[first]
    assert sorted(docs) == ["1", "3"] and docs["1"][TITLE] == "Dana Cohen-Levi"
    assert fake.state[search_index.state_key(app.state.workspace.root, "Customer")]["fingerprint"] == "delta:2"

    # a changed definition rebuilds into a new index and swaps the alias
    changed = copy.deepcopy(CUSTOMER)
    changed["properties"][2]["searchable"] = True
    c.post("/api/ontology/publish", json={"type": changed, "modified": c.get("/api/ontology/types/Customer").json()["modified"]})
    job = _wait(app)
    assert job.kind == "full" and fake.aliases[alias] != first and first not in fake.indexes

    # Fast search turned off: the index goes away
    off = copy.deepcopy(changed) | {"index": False}
    c.post("/api/ontology/publish", json={"type": off, "modified": c.get("/api/ontology/types/Customer").json()["modified"]})
    assert alias not in fake.aliases or not fake.indexes.get(fake.aliases.get(alias, ""), None)
    assert c.get("/api/ontology/objects/search", params={"q": "noa"}).json()["groups"][0]["engine"] == "lake"


def test_rebuild_and_routes_without_opensearch(setup, tmp_path: Path):
    c, app, fake, table = setup
    c.post("/api/ontology/publish", json={"type": CUSTOMER})
    _wait(app)
    # by default only the table's new Delta versions; full=true: from scratch
    assert c.post("/api/ontology/index/Customer/rebuild").json()["kind"] == "update"
    job = _wait(app)
    assert job.state == "done" and job.kind == "update"
    assert c.post("/api/ontology/index/Customer/rebuild", params={"full": True}).json()["kind"] == "full"
    job = _wait(app)
    assert job.state == "done" and job.kind == "full" and job.done == 2
    off = copy.deepcopy(CUSTOMER) | {"api_name": "Other", "index": False}
    c.post("/api/ontology/publish", json={"type": off})
    assert c.post("/api/ontology/index/Other/rebuild").status_code == 409
    app.state.indexer.backend_factory = lambda s: None
    assert c.get("/api/ontology/index").json()["configured"] is False
    assert c.post("/api/ontology/index/Customer/rebuild").status_code == 409
    assert c.get("/api/ontology/objects/search", params={"q": "dana"}).json()["groups"][0]["engine"] == "lake"


def test_the_watcher_respects_cancel_and_waits_after_a_failure(setup):
    c, app, fake, table = setup
    from prooflix.search_index import Job

    key = search_index.state_key(app.state.workspace.root, "Customer")
    c.post("/api/ontology/publish", json={"type": CUSTOMER})
    _wait(app)
    fake.state.clear()  # as if the index were never built
    app.state.indexer.jobs[key] = Job(type="Customer", kind="full", state="cancelled")
    app.state.indexer.tick(app)
    assert app.state.indexer.jobs[key].state == "cancelled"  # not restarted
    app.state.indexer.jobs[key] = Job(type="Customer", kind="full", state="failed", finished=search_index._now())
    app.state.indexer.tick(app)
    assert app.state.indexer.jobs[key].state == "failed"  # not retried yet
    assert c.post("/api/ontology/index/Customer/rebuild").status_code == 200  # a person can always rebuild
    assert _wait(app).state == "done"


def test_rebuild_every_indexed_type(setup):
    c, app, fake, table = setup
    c.post("/api/ontology/publish", json={"type": CUSTOMER})
    _wait(app)
    off = copy.deepcopy(CUSTOMER) | {"api_name": "Other", "index": False}
    c.post("/api/ontology/publish", json={"type": off})
    # by default only the tables' new Delta versions: nothing changed, so the index is kept as it is
    assert c.post("/api/ontology/index/rebuild").json() == {"queued": ["Customer"], "full": False}  # only Fast search
    job = _wait(app)
    assert job.kind == "update" and job.state == "done" and job.total is None
    built = fake.alias_targets(search_index.alias_name(Path(app.state.workspace.root), "Customer"))
    # from scratch: a new index, swapped in
    assert c.post("/api/ontology/index/rebuild", params={"full": True}).json() == {"queued": ["Customer"], "full": True}
    job = _wait(app)
    assert job.kind == "full" and job.state == "done" and job.done == 2
    assert fake.alias_targets(search_index.alias_name(Path(app.state.workspace.root), "Customer")) != built


def test_a_build_that_loses_documents_fails(setup):
    c, app, fake, table = setup
    real_bulk = fake.bulk

    def lossy(index, ops):  # as if the index were deleted and created again halfway
        real_bulk(index, ops[1:])

    fake.bulk = lossy
    c.post("/api/ontology/publish", json={"type": CUSTOMER})
    job = _wait(app)
    assert job.state == "failed" and "holds 1 of the 2" in job.error
    alias = search_index.alias_name(app.state.workspace.root, "Customer")
    assert alias not in fake.aliases  # never swapped in


def test_leftover_indexes_are_removed_once(setup):
    c, app, fake, table = setup
    c.post("/api/ontology/publish", json={"type": CUSTOMER})
    _wait(app)
    alias = search_index.alias_name(app.state.workspace.root, "Customer")
    fake.indexes[alias + "-1"] = {"x": {}}  # a build cut off by a stop
    app.state.indexer.tick(app)
    assert alias + "-1" not in fake.indexes and fake.aliases[alias] in fake.indexes  # the live one stays



def test_a_step_rebuilds_fast_search(setup):
    c, app, fake, _ = setup
    assert c.post("/api/ontology/publish", json={"type": CUSTOMER}).status_code == 200
    _wait(app)
    catalog = c.get("/api/pipelines/-/step-catalog").json()
    assert catalog["can_search"] is True
    assert catalog["search_types"] == [{"api_name": "Customer", "table": "tenant1.silver.customers"}]

    step = {"kind": "search", "key": "rebuild_search", "types": ["Customer"], "full": True}
    source = "name: Nightly\ntasks:\n  - key: hello\n    type: shell\n    command: echo hi\n"
    assert c.put("/api/pipelines/nightly", json={"source": source}).status_code == 201
    bad = c.post("/api/pipelines/nightly/steps", json={"step": {**step, "types": ["Nope"]}})
    assert bad.status_code == 422 and "no published type with Fast search on: Nope" in bad.text
    r = c.post("/api/pipelines/nightly/steps", json={"step": step})
    assert r.status_code == 201, r.text
    saved = c.get("/api/pipelines/nightly/ingest-steps").json()["other_steps"]
    assert [(s["kind"], s["types"]) for s in saved] == [("search", ["Customer"])]
    assert "prooflix.tasks.fast_search:rebuild" in c.get("/api/pipelines/nightly").json()["source"]

    run = c.post("/api/pipelines/nightly/runs", json={}).json()
    for _ in range(300):
        got = c.get(f"/api/runs/{run['id']}").json()
        if got["status"] not in ("QUEUED", "RUNNING", "PENDING"):
            break
        time.sleep(0.02)
    assert got["status"] == "SUCCEEDED", got
    task = got["tasks"]["rebuild_search"]
    assert task["output"] == {"objects": 2, "types": {"Customer": 2}}
    assert c.get("/api/ontology/index").json()["types"]["Customer"]["job"]["kind"] == "full"

    # all the types with Fast search on when the step names none
    r = c.put("/api/pipelines/nightly/steps/rebuild_search", json={"step": {"kind": "search", "key": "all_search"}})
    assert r.status_code == 200, r.text
    # by default the step only applies new table changes: nothing changed, so nothing is rebuilt
    run = c.post("/api/pipelines/nightly/runs", json={}).json()
    for _ in range(300):
        got = c.get(f"/api/runs/{run['id']}").json()
        if got["status"] not in ("QUEUED", "RUNNING", "PENDING"):
            break
        time.sleep(0.02)
    assert got["status"] == "SUCCEEDED", got
    assert got["tasks"]["all_search"]["output"] == {"objects": 0, "types": {"Customer": 0}}
    assert c.get("/api/ontology/index").json()["types"]["Customer"]["job"]["kind"] == "update"


def test_a_step_fails_when_no_type_has_fast_search(setup):
    c, _, _, _ = setup  # nothing published
    source = "name: Nightly\ntasks:\n  - key: hello\n    type: shell\n    command: echo hi\n"
    assert c.put("/api/pipelines/nightly", json={"source": source}).status_code == 201
    r = c.post("/api/pipelines/nightly/steps", json={"step": {"kind": "search", "key": "rebuild_search"}})
    assert r.status_code == 201, r.text
    run = c.post("/api/pipelines/nightly/runs", json={}).json()
    for _ in range(300):
        got = c.get(f"/api/runs/{run['id']}").json()
        if got["status"] not in ("QUEUED", "RUNNING", "PENDING"):
            break
        time.sleep(0.02)
    assert got["status"] == "FAILED", got
    task = got["tasks"]["rebuild_search"]
    assert task["status"] == "FAILED" and "No published type has Fast search on" in task["error"]


def test_fast_search_with_created_and_deleted_objects(tmp_path: Path, setup):
    _, app, fake, table = setup
    app.state.settings = replace(app.state.settings, database_url=f"sqlite:///{tmp_path / 'db.sqlite'}")
    c = setup[0]
    anyone = {"allowed": ["role:user"], "require_reason": False}
    t = {**CUSTOMER, "actions": [
        {"api_name": "add", "kind": "create", **anyone,
         "parameters": [{"property": "customer_id"}, {"property": "full_name"}]},
        {"api_name": "remove", "kind": "delete", **anyone}]}
    assert c.post("/api/ontology/publish", json={"type": t}).status_code == 200
    _wait(app)

    def find(q="", **params):
        g = c.get("/api/ontology/objects/search", params={"type": "Customer", "q": q, **params}).json()["groups"][0]
        assert g["engine"] == "index" and not g["note"]  # never the lake
        return [o["pk"] for o in g["objects"]], g["total"], g["more"]

    def add(key, name):
        return c.post("/api/ontology/objects/Customer/create", json={
            "action": "add", "values": {"customer_id": key, "full_name": name}}).status_code

    assert add("8", "Noa Cohen") == add("9", "Gil Adar") == 201
    assert find() == (["9", "8", "1", "2"], 4, False)  # created ones first, by title
    assert find("coh") == (["8", "1"], 2, False)
    assert [find(limit=1, offset=i) for i in range(4)] == [
        (["9"], 4, True), (["8"], 4, True), (["1"], 4, True), (["2"], 4, False)]
    assert [find(limit=3, offset=i)[0] for i in (0, 1, 3)] == [["9", "8", "1"], ["8", "1", "2"], ["2"]]
    assert [x["pk"] for x in c.get("/api/ontology/objects/suggest", params={"q": "coh"}).json()] == ["8", "1"]

    for key in ("1", "9"):
        assert c.post(f"/api/ontology/objects/Customer/{key}/actions/remove", json={}).status_code == 200
    assert find() == (["8", "2"], 2, False) and find("coh") == (["8"], 1, False)
    assert find(limit=1, offset=1) == (["2"], 2, False)
    assert [x["pk"] for x in c.get("/api/ontology/objects/suggest", params={"q": "coh"}).json()] == ["8"]
    assert c.post("/api/ontology/objects/Customer/1/restore", json={}).status_code == 200
    assert find("coh")[0] == ["8", "1"]

    # the created object's row arrives and is indexed: found once, as the table has it
    alias = search_index.alias_name(app.state.workspace.root, "Customer")
    fake.bulk(alias, [("index", "8", {PK: "8", TITLE: "Noa Cohen", "customer_id": 8, "full_name": "Noa Cohen"})])
    assert find("coh") == (["1", "8"], 2, False) and find()[1] == 3
