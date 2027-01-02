"""Objects found by key: compared by the key's type, opening only the files that can hold it (from the Delta log),
with the same answers as reading the whole table; unchanged values of an action; saves one after another."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from prooflix import delta_log, object_changes, ontology
from prooflix.api.deps import CatalogPaths
from prooflix.api.ontology import _Engine
from prooflix.ontology_store import OntologyStore
from tests.test_object_sets import ACCOUNT, _login, client, ws  # noqa: F401  (fixtures)

TABLE = "tenant1.silver.payments"
PAYMENT = {
    "api_name": "Payment", "source": {"table": TABLE}, "primary_key": "payment_id", "title": "payment_id",
    "properties": [{"api_name": n, "column": n} for n in ("payment_id", "account_id", "code", "amount")],
}
LINK = {"here": "account_id", "there": "account_id", "via": None}


def _add(folder: Path, name: str, rows: dict, stats: bool = True) -> dict:
    table = pa.table(rows)
    pq.write_table(table, folder / name)
    said: dict = {"numRecords": table.num_rows}
    if stats:
        said["minValues"] = {c: min(v) for c, v in rows.items()}
        said["maxValues"] = {c: max(v) for c, v in rows.items()}
    return {"add": {"path": name, "size": 1, "dataChange": True, "stats": json.dumps(said)}}


def _commit(folder: Path, version: int, *actions: dict) -> None:
    log = folder / "_delta_log"
    log.mkdir(exist_ok=True)
    (log / f"{version:020d}.json").write_text("\n".join(json.dumps(a) for a in actions) + "\n")


def _rows(first: int, account: int) -> dict:
    ids = list(range(first, first + 10))
    return {"payment_id": ids, "account_id": [account] * 10, "code": [f"C{i:04d}" for i in ids],
            "amount": [float(i) for i in ids]}


@pytest.fixture
def lake(tmp_path: Path):
    """Payments in four files: 0-9, 100-109, 200-209, and 300-309 in a file the log has no bounds for."""
    root = tmp_path / "ws"
    (root / "pipelines").mkdir(parents=True)
    table = root / "data" / "tenant1" / "silver" / "payments"
    table.mkdir(parents=True)
    _commit(table, 0, {"metaData": {"id": "x", "configuration": {}}},
            *(_add(table, f"f{i}.parquet", _rows(i * 100, i), stats=i != 3) for i in range(4)))
    return CatalogPaths(root, tmp_path / "catalog"), table


@pytest.fixture
def engine(lake):
    e = _Engine(lake[0])
    yield e
    e.close()


def _opened(engine: _Engine, t, prop: str, value: str) -> list[str] | None:
    """The names of the files a lookup reads; None: the whole table."""
    source = engine.lookup(t, prop, [value]).source
    if source is None:
        return None
    sql = engine.conn.execute("SELECT sql FROM duckdb_views() WHERE view_name = ?", [source.strip('"')]).fetchone()[0]
    return sorted(re.findall(r"\w+\.parquet", sql))


def test_only_files_that_can_hold_the_key_are_opened(lake, engine):
    t = ontology.parse(PAYMENT)
    assert _opened(engine, t, "payment_id", "105") == ["f1.parquet", "f3.parquet"]  # f3: the log doesn't say
    assert _opened(engine, t, "code", "C0205") == ["f2.parquet", "f3.parquet"]
    assert _opened(engine, t, "account_id", "0") == ["f0.parquet", "f3.parquet"]
    assert _opened(engine, t, "amount", "105.0") is None  # bounds of numbers with decimals can be rounded
    # really not read: the lookup works without the others
    for name in ("f0.parquet", "f2.parquet"):
        (lake[1] / name).write_bytes(b"not parquet")
    assert engine.by_value(t, "payment_id", "105", 2)[1] == [[105, 1, "C0105", 105.0]]
    assert engine.linked(t, LINK, "1", count=True)[1] == [[10]]


def test_same_answers_as_the_whole_table(engine):
    t = ontology.parse(PAYMENT)
    for prop, values in {"payment_id": ["0", "109", "305", "50", "-1", "007", " 7", "7.0", "abc", "", "1e2", "٣",
                                        "99999999999999999999999999999999999999999999"],
                         "code": ["C0000", "C0309", "c0000", "", "zz", "it's"],
                         "account_id": ["2", "3", "9"], "amount": ["5.0", "5", "305.0", "x"]}.items():
        for value in values:
            whole = engine.query(f"SELECT * FROM ({ontology.object_view(t)}) AS v "
                                 f"WHERE CAST({prop} AS VARCHAR) = {ontology.lit(value)} ORDER BY payment_id")
            assert engine.by_value(t, prop, value, 100) == whole, (prop, value)


def test_a_new_version_is_seen_and_the_log_is_read_once(lake, monkeypatch):
    paths, table = lake
    t = ontology.parse(PAYMENT)
    reads = []
    real = delta_log.current_files
    monkeypatch.setattr(delta_log, "current_files", lambda folder: reads.append(folder) or real(folder))

    def find(key: str):
        e = _Engine(paths)
        try:
            return e.by_value(t, "payment_id", key, 2)[1]
        finally:
            e.close()

    assert find("405") == [] and len(find("105")) == 1 and len(reads) == 1
    # a new file with a new column; an old one removed
    _commit(table, 1, _add(table, "f4.parquet", {**_rows(400, 4), "note": ["n"] * 10}),
            {"remove": {"path": "f1.parquet", "dataChange": True}})
    assert find("405") == [[405, 4, "C0405", 405.0]] and find("105") == [] and len(reads) == 2
    # the older files don't have the new column: empty, not an error
    t = ontology.parse({**PAYMENT, "properties": [*PAYMENT["properties"], {"api_name": "note", "column": "note"}]})
    assert find("5") == [[5, 0, "C0005", 5.0, None]] and find("405")[0][-1] == "n"


def test_row_rules_and_actions_dont_lose_objects(lake, engine):
    """What makes an object match may be in a file whose bounds don't: then the whole table is read."""
    _, table = lake
    latest = ontology.parse({**PAYMENT, "source": {"table": TABLE, "rows": {"latest_by": "amount"}}})
    assert _opened(engine, latest, "payment_id", "5") and _opened(engine, latest, "account_id", "0") is None

    t = ontology.parse(PAYMENT)
    changes = object_changes.Changes.of([("205", "account_id", 0, "a", ""), ("7", "$object", "deleted", "a", "")])
    t._changes = object_changes.Attached(t, changes)
    object_changes._live[t._changes.name] = t._changes
    assert engine.by_value(t, "payment_id", "205", 2)[1] == [[205, 0, "C0205", 205.0]]  # edited
    assert engine.by_value(t, "payment_id", "7", 2)[1] == []  # deleted
    found = [r[0] for r in engine.linked(t, LINK, "0", 50)[1]]
    assert 205 in found and len(found) == 10  # moved here; 7 is gone

    made = ontology.parse(PAYMENT)
    changes = object_changes.Changes.of([("205", "$object", "created", "a", ""), ("205", "account_id", 0, "a", ""),
                                         ("900", "$object", "created", "a", ""), ("900", "payment_id", "900", "a", ""),
                                         ("900", "account_id", 0, "a", "")])
    made._changes = object_changes.Attached(made, changes)
    object_changes._live[made._changes.name] = made._changes
    assert engine.by_value(made, "payment_id", "900", 2)[1] == [[900, 0, None, None]]
    found = [r[0] for r in engine.linked(made, LINK, "0", 50)[1]]
    assert found.count(900) == 1 and 205 not in found  # 205 has a row in the table since: that is used


def test_a_property_read_as_another_type(engine):
    """"C0005" as a whole number is nothing, and a number read as text is found by its text."""
    t = ontology.parse({**PAYMENT, "properties": [
        {"api_name": "payment_id", "column": "payment_id", "type": "string"},
        {"api_name": "code", "column": "code", "type": "integer"}]})
    assert _opened(engine, t, "payment_id", "105") == ["f1.parquet", "f3.parquet"]
    assert engine.by_value(t, "payment_id", "105", 2)[1] == [["105", None]]
    assert _opened(engine, t, "code", "5") is None


def test_unchanged():
    same, other = [(None, None), (70.0, "70"), (1, True), ("a", "a"), (70.5, 70.5), (7, "07")], [
        (None, "None"), ("None", None), (0, False is None), (1, False), ("7", "07"), (70.0, "x"), (0, None),
        (9007199254740993, "9007199254740992"), (70.0, "nan")]
    assert all(ontology.unchanged(a, b) for a, b in same)
    assert [(a, b) for a, b in other if ontology.unchanged(a, b)] == [(0, False)]


def test_an_action_saves_only_what_it_changes(client):  # noqa: F811
    action = {"api_name": "correct", "parameters": [{"property": "status"}, {"property": "balance"}],
              "allowed": ["role:user"], "require_reason": False}
    modified = client.get("/api/ontology/types/Account").json()["modified"]
    r = client.post("/api/ontology/publish", json={"type": {**ACCOUNT, "actions": [action]}, "modified": modified})
    assert r.status_code == 200, r.text
    _login(client, "olga")
    url = "/api/ontology/objects/Account/A1"

    def act(**values):
        r = client.post(f"{url}/actions/correct", json={"values": values})
        assert r.status_code == 200, r.text
        return r.json()["object"]["properties"]

    def saved():
        return [r["values"] for r in client.get(f"{url}/history").json()["runs"]]

    assert act(status="frozen", balance="100")["status"] == "frozen"  # the form sends the balance it shows
    assert saved() == [{"status": "frozen"}]
    act(status="frozen", balance="100.0")
    assert saved() == [{"status": "frozen"}]  # nothing changed: audited, not saved
    act(status="active", balance="100")  # back to the table's value: a change of what is shown
    assert saved()[0] == {"status": "active"} and len(saved()) == 2


@pytest.mark.skipif(not os.environ.get("PROOFLIX_TEST_POSTGRES"), reason="PROOFLIX_TEST_POSTGRES: a test database's URL")
def test_no_edit_appears_below_the_newest_seen():
    """PostgreSQL gives ids before the commit. While edits are saved from many connections, one read up to the
    newest id must never gain another edit below it."""
    url, workspace = os.environ["PROOFLIX_TEST_POSTGRES"], f"test-{time.time_ns()}"
    OntologyStore(url).edit_versions(workspace)  # makes the tables
    stop = threading.Event()
    failed: list = []

    def save(n: int) -> None:
        store = OntologyStore(url)
        try:
            for i in range(12):
                # of different sizes, so that they take different times
                store.apply_edit(workspace, "T", f"{n}-{i}", "x", {f"p{j}": j for j in range(1 + (n * i) % 30)}, "", None)
        except Exception as e:  # noqa: BLE001 - told by the assert
            failed.append(e)

    threads = [threading.Thread(target=save, args=(n,)) for n in range(8)]
    seen: list[tuple[int, int]] = []

    def read() -> None:
        store = OntologyStore(url)
        while not stop.is_set():
            last = store.edit_versions(workspace).get("T", 0)
            seen.append((last, len(store.type_changes(workspace, "T", last))))

    reader = threading.Thread(target=read)
    reader.start()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    stop.set()
    reader.join()
    assert not failed and len(seen) > 10
    store = OntologyStore(url)
    late = [(last, n) for last, n in set(seen) if len(store.type_changes(workspace, "T", last)) != n]
    assert late == []
