"""The object model's database (PostgreSQL): versions of published types, actions' edits, the audit log.

The definitions themselves stay YAML files in the workspace (``ontology.py``, principle 4); every
publish also records a numbered version here, with who published it. An **action** never writes
the lake (principle 3): its edits are rows here, laid over the objects when they are read
(``latest_edits``), so a pipeline can also read them. The **audit log** records publishing,
actions, and reads of sensitive properties.

Everything is keyed by the workspace's folder: each workspace has its own object model
(principle 5). ``PROOFLIX_DATABASE_URL`` is ``postgresql://host:port/db`` (user and password are
parameters of their own); ``sqlite:///path`` works too, for tests. Without it, actions and the
audit log are off and the rest of the object model works as before.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from urllib.parse import unquote, urlparse

SCHEMA_VERSION = 1
EDIT_LOCK = 7_066_301  # the advisory locks (PostgreSQL) held while edits are saved, one per workspace


class StoreError(Exception):
    """The database can't be reached or answered with an error."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class OntologyStore:
    def __init__(self, url: str, user: str = "", password: str = ""):
        self.url = url
        self.user = user
        self.password = password
        self.kind = "sqlite" if url.startswith("sqlite:") else "postgresql"
        self._ready = False
        self._lock = threading.Lock()

    # ------------------------------------------------------------ connection
    def _connect(self):
        if self.kind == "sqlite":
            return sqlite3.connect(urlparse(self.url).path, timeout=10)
        import pg8000.dbapi  # pure Python, already used for database connections

        u = urlparse(self.url)
        return pg8000.dbapi.connect(
            user=self.user or (unquote(u.username) if u.username else "postgres"),
            password=self.password or None,
            host=u.hostname or "localhost",
            port=u.port or 5432,
            database=u.path.lstrip("/") or "postgres",
            timeout=10,
        )

    @contextmanager
    def _cursor(self):
        try:
            conn = self._connect()
        except Exception as e:  # noqa: BLE001 - any driver or network error
            raise StoreError(f"the object model's database isn't reachable: {e}") from None
        try:
            cur = conn.cursor()
            yield cur
            conn.commit()
        except StoreError:
            conn.rollback()
            raise
        except Exception as e:  # noqa: BLE001
            conn.rollback()
            raise StoreError(f"the object model's database answered: {e}") from None
        finally:
            conn.close()

    def _sql(self, sql: str) -> str:
        """Queries are written with ? placeholders; PostgreSQL (pg8000) wants %s."""
        return sql if self.kind == "sqlite" else sql.replace("?", "%s")

    # for other stores that keep their tables in this database (monitoring_history.py)
    def cursor(self):
        return self._cursor()

    def sql(self, sql: str) -> str:
        return self._sql(sql)

    def _ensure(self) -> None:
        if self._ready:
            return
        with self._lock:
            if self._ready:
                return
            serial = "INTEGER PRIMARY KEY AUTOINCREMENT" if self.kind == "sqlite" else "BIGSERIAL PRIMARY KEY"
            with self._cursor() as cur:
                for stmt in (
                    "CREATE TABLE IF NOT EXISTS prooflix_schema (version INTEGER NOT NULL)",
                    "CREATE TABLE IF NOT EXISTS prooflix_type_version (workspace TEXT NOT NULL, "
                    "api_name TEXT NOT NULL, version INTEGER NOT NULL, definition TEXT NOT NULL, "
                    "published_by TEXT, published_at TEXT NOT NULL, PRIMARY KEY (workspace, api_name, version))",
                    f"CREATE TABLE IF NOT EXISTS prooflix_edit (id {serial}, workspace TEXT NOT NULL, "
                    "object_type TEXT NOT NULL, pk TEXT NOT NULL, property TEXT NOT NULL, value TEXT, "
                    "action TEXT NOT NULL, run TEXT NOT NULL, reason TEXT, username TEXT, at TEXT NOT NULL)",
                    "CREATE INDEX IF NOT EXISTS prooflix_edit_object ON prooflix_edit (workspace, object_type, pk)",
                    "CREATE INDEX IF NOT EXISTS prooflix_edit_last ON prooflix_edit (workspace, object_type, id)",
                    f"CREATE TABLE IF NOT EXISTS prooflix_audit (id {serial}, at TEXT NOT NULL, username TEXT, "
                    "workspace TEXT NOT NULL, event TEXT NOT NULL, object_type TEXT, pk TEXT, detail TEXT)",
                    "CREATE INDEX IF NOT EXISTS prooflix_audit_workspace ON prooflix_audit (workspace, id)",
                    f"CREATE TABLE IF NOT EXISTS prooflix_object_set (id {serial}, workspace TEXT NOT NULL, "
                    "name TEXT NOT NULL, description TEXT, owner TEXT, shared INTEGER NOT NULL, definition TEXT NOT NULL, "
                    "created TEXT NOT NULL, updated TEXT NOT NULL)",
                    f"CREATE TABLE IF NOT EXISTS prooflix_app (id {serial}, workspace TEXT NOT NULL, "
                    "name TEXT NOT NULL, description TEXT, owner TEXT, shared INTEGER NOT NULL, definition TEXT NOT NULL, "
                    "created TEXT NOT NULL, updated TEXT NOT NULL)",
                    "CREATE TABLE IF NOT EXISTS prooflix_proposal (id TEXT PRIMARY KEY, workspace TEXT NOT NULL, "
                    "username TEXT, object_type TEXT NOT NULL, pk TEXT NOT NULL, title TEXT, action TEXT NOT NULL, "
                    "label TEXT, value_json TEXT NOT NULL, reason TEXT, source TEXT NOT NULL, created TEXT NOT NULL, "
                    "state TEXT NOT NULL, decided_by TEXT, decided_at TEXT)",
                    "CREATE INDEX IF NOT EXISTS prooflix_proposal_user ON prooflix_proposal (workspace, username)",
                    "CREATE TABLE IF NOT EXISTS prooflix_function_version (workspace TEXT NOT NULL, module TEXT NOT NULL, "
                    "version INTEGER NOT NULL, code TEXT, sha TEXT, published_by TEXT, published_at TEXT NOT NULL, "
                    "PRIMARY KEY (workspace, module, version))",
                    # scheduled read functions' stored values (function_schedule.py), one per object
                    "CREATE TABLE IF NOT EXISTS prooflix_function_value (workspace TEXT NOT NULL, function TEXT NOT NULL, "
                    "object_type TEXT NOT NULL, pk TEXT NOT NULL, value TEXT, num DOUBLE PRECISION, "
                    "PRIMARY KEY (workspace, function, pk))",
                    f"CREATE TABLE IF NOT EXISTS prooflix_function_run (id {serial}, workspace TEXT NOT NULL, "
                    "function TEXT NOT NULL, module TEXT NOT NULL, object_type TEXT NOT NULL, started TEXT NOT NULL, "
                    "finished TEXT, state TEXT NOT NULL, objects INTEGER, errors INTEGER, detail TEXT, "
                    "started_by TEXT)",
                    "CREATE INDEX IF NOT EXISTS prooflix_function_run_fn ON prooflix_function_run (workspace, function, id)",
                    # automations (object_automations.py): their definitions, the objects last in each one's
                    # set (to see which enter it), and their checks
                    f"CREATE TABLE IF NOT EXISTS prooflix_automation (id {serial}, workspace TEXT NOT NULL, "
                    "name TEXT NOT NULL, description TEXT, owner TEXT, enabled INTEGER NOT NULL, definition TEXT NOT NULL, "
                    "created TEXT NOT NULL, updated TEXT NOT NULL)",
                    "CREATE TABLE IF NOT EXISTS prooflix_automation_member (workspace TEXT NOT NULL, "
                    "automation INTEGER NOT NULL, pk TEXT NOT NULL, PRIMARY KEY (workspace, automation, pk))",
                    # the watched values of those objects, for guards on changes (as a JSON list)
                    "CREATE TABLE IF NOT EXISTS prooflix_automation_mark (workspace TEXT NOT NULL, "
                    "automation INTEGER NOT NULL, pk TEXT NOT NULL, mark TEXT NOT NULL, "
                    "PRIMARY KEY (workspace, automation, pk))",
                    f"CREATE TABLE IF NOT EXISTS prooflix_automation_run (id {serial}, workspace TEXT NOT NULL, "
                    "automation INTEGER NOT NULL, started TEXT NOT NULL, finished TEXT, state TEXT NOT NULL, "
                    "members INTEGER, entered INTEGER, acted INTEGER, errors INTEGER, detail TEXT, objects TEXT, "
                    "started_by TEXT)",
                    "CREATE INDEX IF NOT EXISTS prooflix_automation_run_a ON prooflix_automation_run "
                    "(workspace, automation, id)",
                    # what guards did (the Activity screen): an action on an object, an object that entered, a digest
                    f"CREATE TABLE IF NOT EXISTS prooflix_automation_activity (id {serial}, workspace TEXT NOT NULL, "
                    "automation INTEGER NOT NULL, name TEXT NOT NULL, owner TEXT, run INTEGER, at TEXT NOT NULL, "
                    "kind TEXT NOT NULL, state TEXT NOT NULL, object_type TEXT, pk TEXT, title TEXT, detail TEXT)",
                    "CREATE INDEX IF NOT EXISTS prooflix_automation_activity_w ON prooflix_automation_activity "
                    "(workspace, id)",
                    "CREATE INDEX IF NOT EXISTS prooflix_automation_activity_a ON prooflix_automation_activity "
                    "(workspace, automation, id)",
                ):
                    cur.execute(stmt)
                cur.execute("SELECT version FROM prooflix_schema")
                if not cur.fetchall():
                    cur.execute(self._sql("INSERT INTO prooflix_schema (version) VALUES (?)"), (SCHEMA_VERSION,))
                self._import_activity(cur)
            self._ready = True

    def _import_activity(self, cur) -> None:
        """While no activity is recorded: what the audit log has of it, from before guards recorded their activity
        (no failures, nor the objects of guards that only notify: only how many entered)."""
        cur.execute("SELECT COUNT(*) FROM prooflix_automation_activity")
        if int(cur.fetchall()[0][0]):
            return
        cur.execute("SELECT id, name FROM prooflix_automation")
        names = {int(i): n for i, n in cur.fetchall()}
        cur.execute(self._sql("SELECT workspace, at, username, event, object_type, pk, detail FROM prooflix_audit "
                              "WHERE event IN ('action', 'function_action', 'automation_fired') AND detail LIKE ? "
                              "ORDER BY id"), ('%"automation": %',))
        for ws, at, owner, event, object_type, pk, detail in cur.fetchall():
            d = json.loads(detail or "{}")
            aid = d.get("automation")
            if not isinstance(aid, int):
                continue
            row = {"type": object_type, "key": pk, "state": "done"}
            if event == "action":
                row |= {"kind": "action", "detail": {"action": d.get("action"), "reason": d.get("reason"),
                                                     "values": d.get("values") or {}}}
            elif event == "function_action":
                row |= {"kind": "action", "detail": {"action": d.get("function"), "reason": d.get("reason"),
                                                     "change_count": d.get("edits")}}
            elif d.get("digest"):
                n = d.get("findings") or 0
                row |= {"kind": "digest", "detail": {"headline": f"{n} thing{'' if n == 1 else 's'} stood out"
                                                     if n else "A digest was sent", "findings": n}}
            elif d.get("acted") or d.get("errors"):
                continue  # its objects have their own rows
            else:
                row |= {"kind": "entered", "detail": {"count": d.get("entered") or 0, "notified": True}}
            self._insert_activity(cur, ws, aid, d.get("name") or names.get(aid) or f"Guard {aid}", owner, None, at,
                                  [row])

    def status(self) -> dict:
        try:
            self._ensure()
            with self._cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchall()
            return {"configured": True, "ok": True, "kind": self.kind, "error": None}
        except StoreError as e:
            return {"configured": True, "ok": False, "kind": self.kind, "error": str(e)}

    # ------------------------------------------------------------ versions
    def record_version(self, workspace: str, api_name: str, definition: dict, user: str | None) -> int:
        self._ensure()
        with self._cursor() as cur:
            cur.execute(
                self._sql("SELECT COALESCE(MAX(version), 0) FROM prooflix_type_version WHERE workspace = ? "
                          "AND api_name = ?"),
                (workspace, api_name),
            )
            version = int(cur.fetchall()[0][0]) + 1
            cur.execute(
                self._sql("INSERT INTO prooflix_type_version (workspace, api_name, version, definition, "
                          "published_by, published_at) VALUES (?, ?, ?, ?, ?, ?)"),
                (workspace, api_name, version, json.dumps(definition), user, _now()),
            )
        return version

    def versions(self, workspace: str, api_name: str) -> list[dict]:
        self._ensure()
        with self._cursor() as cur:
            cur.execute(
                self._sql("SELECT version, published_by, published_at FROM prooflix_type_version "
                          "WHERE workspace = ? AND api_name = ? ORDER BY version DESC"),
                (workspace, api_name),
            )
            return [{"version": v, "by": by, "at": at} for v, by, at in cur.fetchall()]

    def latest_versions(self, workspace: str) -> dict[str, int]:
        self._ensure()
        with self._cursor() as cur:
            cur.execute(
                self._sql("SELECT api_name, MAX(version) FROM prooflix_type_version WHERE workspace = ? "
                          "GROUP BY api_name"),
                (workspace,),
            )
            return {name: int(v) for name, v in cur.fetchall()}

    # ------------------------------------------------------------ edits
    def apply_edit(self, workspace: str, object_type: str, pk: str, action: str, values: dict,
                   reason: str, user: str | None) -> str:
        """One row per property the action sets, sharing one run id and time. Returns the time. A created, deleted
        or restored object and a linked pair are rows too, under names no property has (``object_changes.py``).

        One save at a time per workspace, until it is committed: PostgreSQL hands out ids before the commit, so a
        slower save could otherwise appear below a newest id someone read already (``edit_versions``), and never be
        seen. With SQLite only one connection writes at a time anyway."""
        self._ensure()
        at = _now()
        run = uuid.uuid4().hex
        with self._cursor() as cur:
            if self.kind == "postgresql":
                cur.execute(self._sql("SELECT pg_advisory_xact_lock(?, hashtext(CAST(? AS TEXT)))"),
                            (EDIT_LOCK, workspace))
            for prop, value in values.items():
                cur.execute(
                    self._sql("INSERT INTO prooflix_edit (workspace, object_type, pk, property, value, action, "
                              "run, reason, username, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"),
                    (workspace, object_type, pk, prop, json.dumps(value), action, run, reason, user, at),
                )
        return at

    def latest_edits(self, workspace: str, object_type: str, pks: list[str]) -> dict[str, dict[str, dict]]:
        """{pk: {property: {value, by, at, action}}}: the newest edit of each property of these objects."""
        if not pks:
            return {}
        self._ensure()
        out: dict[str, dict[str, dict]] = {}
        with self._cursor() as cur:
            for i in range(0, len(pks), 500):
                chunk = pks[i : i + 500]
                marks = ", ".join("?" for _ in chunk)
                cur.execute(
                    self._sql(f"SELECT pk, property, value, username, at, action, id FROM prooflix_edit "
                              f"WHERE workspace = ? AND object_type = ? AND pk IN ({marks}) ORDER BY id"),
                    (workspace, object_type, *chunk),
                )
                for pk, prop, value, by, at, action, _ in cur.fetchall():
                    if prop.startswith("$"):  # created, deleted, a pair linked: not a property
                        continue
                    out.setdefault(pk, {})[prop] = {"value": json.loads(value), "by": by, "at": at, "action": action}
        return out

    def edit_versions(self, workspace: str) -> dict[str, int]:
        """Each type's newest edit: its objects changed since when this number grew. Every edit up to it is there
        (see ``apply_edit``)."""
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql("SELECT object_type, MAX(id) FROM prooflix_edit WHERE workspace = ? "
                                  "GROUP BY object_type"), (workspace,))
            return {t: int(i) for t, i in cur.fetchall()}

    def type_changes(self, workspace: str, object_type: str, last: int) -> list[tuple]:
        """Every edit of a type's objects up to ``last``, oldest first: (key, property, value, by, at)."""
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql("SELECT pk, property, value, username, at FROM prooflix_edit WHERE workspace = ? "
                                  "AND object_type = ? AND id <= ? ORDER BY id"), (workspace, object_type, last))
            return [(pk, prop, json.loads(v), by, at) for pk, prop, v, by, at in cur.fetchall()]

    def history(self, workspace: str, object_type: str, pk: str) -> list[dict]:
        """Every action run on one object, newest first, with the values it set, what it did to the object itself
        (``event``: created, deleted, restored) and the pairs it linked or unlinked (``links``)."""
        self._ensure()
        with self._cursor() as cur:
            cur.execute(
                self._sql("SELECT property, value, action, reason, username, at, run FROM prooflix_edit "
                          "WHERE workspace = ? AND object_type = ? AND pk = ? ORDER BY id DESC"),
                (workspace, object_type, pk),
            )
            rows = cur.fetchall()
        runs: list[dict] = []
        for prop, value, action, reason, by, at, run in rows:
            if not runs or runs[-1]["run"] != run:
                runs.append({"run": run, "action": action, "reason": reason, "by": by, "at": at, "values": {},
                             "event": None, "links": []})
            if prop == "$object":
                runs[-1]["event"] = json.loads(value)
            elif prop.startswith("$link:"):
                runs[-1]["links"].append({"link": prop[6:], **json.loads(value)})
            else:
                runs[-1]["values"][prop] = json.loads(value)
        return runs

    # ------------------------------------------------------------ audit
    def audit(self, workspace: str, user: str | None, event: str, object_type: str | None = None,
              pk: str | None = None, detail: dict | None = None) -> None:
        self._ensure()
        with self._cursor() as cur:
            cur.execute(
                self._sql("INSERT INTO prooflix_audit (at, username, workspace, event, object_type, pk, detail) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?)"),
                (_now(), user, workspace, event, object_type, pk, json.dumps(detail or {})),
            )

    # ------------------------------------------------------------ object sets and apps
    # Both are saved the same way: a name, an owner, private or shared, and a JSON definition. ``table`` is one
    # of _SAVED (never from a request).
    _SAVED = {"set": ("prooflix_object_set", "set"), "app": ("prooflix_app", "app")}
    _SAVED_COLS = "id, name, description, owner, shared, definition, created, updated"

    def _saved_row(self, kind: str, row) -> dict:
        i, name, description, owner, shared, definition, created, updated = row
        return {"id": int(i), "name": name, "description": description or "", "owner": owner, "shared": bool(shared),
                self._SAVED[kind][1]: json.loads(definition), "created": created, "updated": updated}

    def _list_saved(self, kind: str, workspace: str, user: str | None) -> list[dict]:
        """The user's own and every shared one (all of them while users are off)."""
        table = self._SAVED[kind][0]
        self._ensure()
        with self._cursor() as cur:
            if user is None:
                cur.execute(self._sql(f"SELECT {self._SAVED_COLS} FROM {table} WHERE workspace = ? ORDER BY name"),
                            (workspace,))
            else:
                cur.execute(self._sql(f"SELECT {self._SAVED_COLS} FROM {table} WHERE workspace = ? "
                                      "AND (owner = ? OR shared = 1) ORDER BY name"), (workspace, user))
            return [self._saved_row(kind, r) for r in cur.fetchall()]

    def _get_saved(self, kind: str, workspace: str, item_id: int) -> dict | None:
        table = self._SAVED[kind][0]
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql(f"SELECT {self._SAVED_COLS} FROM {table} WHERE workspace = ? AND id = ?"),
                        (workspace, item_id))
            rows = cur.fetchall()
        return self._saved_row(kind, rows[0]) if rows else None

    def _save_saved(self, kind: str, workspace: str, item_id: int | None, name: str, description: str,
                    owner: str | None, shared: bool, definition: dict) -> int:
        table = self._SAVED[kind][0]
        self._ensure()
        now = _now()
        with self._cursor() as cur:
            if item_id is None:
                cur.execute(self._sql(f"INSERT INTO {table} (workspace, name, description, owner, shared, "
                                      "definition, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"),
                            (workspace, name, description, owner, int(shared), json.dumps(definition), now, now))
                cur.execute(self._sql(f"SELECT MAX(id) FROM {table} WHERE workspace = ? AND name = ?"),
                            (workspace, name))
                return int(cur.fetchall()[0][0])
            cur.execute(self._sql(f"UPDATE {table} SET name = ?, description = ?, shared = ?, "
                                  "definition = ?, updated = ? WHERE workspace = ? AND id = ?"),
                        (name, description, int(shared), json.dumps(definition), now, workspace, item_id))
            return item_id

    def _delete_saved(self, kind: str, workspace: str, item_id: int) -> None:
        table = self._SAVED[kind][0]
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql(f"DELETE FROM {table} WHERE workspace = ? AND id = ?"), (workspace, item_id))

    def list_sets(self, workspace: str, user: str | None) -> list[dict]:
        return self._list_saved("set", workspace, user)

    def get_set(self, workspace: str, set_id: int) -> dict | None:
        return self._get_saved("set", workspace, set_id)

    def save_set(self, workspace: str, set_id: int | None, name: str, description: str, owner: str | None,
                 shared: bool, definition: dict) -> int:
        return self._save_saved("set", workspace, set_id, name, description, owner, shared, definition)

    def delete_set(self, workspace: str, set_id: int) -> None:
        self._delete_saved("set", workspace, set_id)

    def list_apps(self, workspace: str, user: str | None) -> list[dict]:
        return self._list_saved("app", workspace, user)

    def get_app(self, workspace: str, app_id: int) -> dict | None:
        return self._get_saved("app", workspace, app_id)

    def save_app(self, workspace: str, app_id: int | None, name: str, description: str, owner: str | None,
                 shared: bool, definition: dict) -> int:
        return self._save_saved("app", workspace, app_id, name, description, owner, shared, definition)

    def delete_app(self, workspace: str, app_id: int) -> None:
        self._delete_saved("app", workspace, app_id)

    # ------------------------------------------------------------ proposals (actions AI apps propose)
    _PROPOSAL_COLS = ("id, username, object_type, pk, title, action, label, value_json, reason, source, created, "
                      "state, decided_by, decided_at")

    def _proposal_row(self, row) -> dict:
        i, user, t, pk, title, action, label, values, reason, source, created, state, by, at = row
        return {"id": i, "user": user, "type": t, "key": pk, "title": title, "action": action, "label": label or action,
                "values": json.loads(values), "reason": reason or "", "source": source, "created": created,
                "state": state, "decided_by": by, "decided_at": at}

    def add_proposal(self, workspace: str, user: str | None, proposal: dict, source: str) -> str:
        """Keep a proposed action until its user applies or dismisses it; returns its id."""
        self._ensure()
        pid = uuid.uuid4().hex
        with self._cursor() as cur:
            cur.execute(
                self._sql(f"INSERT INTO prooflix_proposal (workspace, {self._PROPOSAL_COLS}) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"),
                (workspace, pid, user, proposal["type"], proposal["key"], proposal.get("title"), proposal["action"],
                 proposal.get("label"), json.dumps(proposal.get("values", {})), proposal.get("reason", ""), source,
                 _now(), "pending", None, None),
            )
        return pid

    def list_proposals(self, workspace: str, user: str | None, since: str, limit: int = 200) -> list[dict]:
        """The user's proposals made since ``since`` (every user's while users are off), newest first."""
        self._ensure()
        where, args = ["workspace = ?", "created >= ?"], [workspace, since]
        if user is not None:
            where.append("username = ?")
            args.append(user)
        with self._cursor() as cur:
            cur.execute(self._sql(f"SELECT {self._PROPOSAL_COLS} FROM prooflix_proposal WHERE {' AND '.join(where)} "
                                  f"ORDER BY created DESC LIMIT {int(limit)}"), tuple(args))
            return [self._proposal_row(r) for r in cur.fetchall()]

    def get_proposal(self, workspace: str, pid: str) -> dict | None:
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql(f"SELECT {self._PROPOSAL_COLS} FROM prooflix_proposal WHERE workspace = ? AND id = ?"),
                        (workspace, pid))
            rows = cur.fetchall()
        return self._proposal_row(rows[0]) if rows else None

    def decide_proposal(self, workspace: str, pid: str, state: str, by: str | None) -> bool:
        """Mark a pending proposal applied or dismissed; False when it isn't pending any more."""
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql("UPDATE prooflix_proposal SET state = ?, decided_by = ?, decided_at = ? "
                                  "WHERE workspace = ? AND id = ? AND state = 'pending'"),
                        (state, by, _now(), workspace, pid))
            return cur.rowcount == 1

    def reopen_proposal(self, workspace: str, pid: str) -> None:
        """Back to pending (applying it failed after it was claimed)."""
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql("UPDATE prooflix_proposal SET state = 'pending', decided_by = NULL, decided_at = NULL "
                                  "WHERE workspace = ? AND id = ?"), (workspace, pid))

    # ------------------------------------------------------------ object functions (published code)
    def publish_function(self, workspace: str, module: str, code: str | None, digest: str | None,
                         user: str | None) -> int:
        """A new version of a function module's published code (None: unpublished); returns its number."""
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql("SELECT COALESCE(MAX(version), 0) FROM prooflix_function_version "
                                  "WHERE workspace = ? AND module = ?"), (workspace, module))
            version = int(cur.fetchall()[0][0]) + 1
            cur.execute(self._sql("INSERT INTO prooflix_function_version (workspace, module, version, code, sha, "
                                  "published_by, published_at) VALUES (?, ?, ?, ?, ?, ?, ?)"),
                        (workspace, module, version, code, digest, user, _now()))
        return version

    def published_functions(self, workspace: str) -> dict[str, dict]:
        """Each module's latest published code: {module: {version, code, sha, by, at}} (unpublished left out)."""
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql(
                "SELECT v.module, v.version, v.code, v.sha, v.published_by, v.published_at "
                "FROM prooflix_function_version v WHERE v.workspace = ? AND v.version = (SELECT MAX(version) "
                "FROM prooflix_function_version w WHERE w.workspace = v.workspace AND w.module = v.module)"),
                (workspace,))
            rows = cur.fetchall()
        return {m: {"version": int(v), "code": c, "sha": h, "by": by, "at": at}
                for m, v, c, h, by, at in rows if c is not None}

    # ------------------------------------------------------------ scheduled functions' values and runs
    def replace_function_values(self, workspace: str, function: str, object_type: str,
                                rows: list[tuple[str, str | None, float | None]]) -> None:
        """A run's values ([(pk, value as JSON, number or None)]) in place of the function's earlier ones."""
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql("DELETE FROM prooflix_function_value WHERE workspace = ? AND function = ?"),
                        (workspace, function))
            sql = self._sql("INSERT INTO prooflix_function_value (workspace, function, object_type, pk, value, num) "
                            "VALUES (?, ?, ?, ?, ?, ?)")
            for i in range(0, len(rows), 1000):
                cur.executemany(sql, [(workspace, function, object_type, pk, v, n) for pk, v, n in rows[i:i + 1000]])

    def function_values(self, workspace: str, function: str, pks: list[str]) -> dict[str, str | None]:
        """The stored values (as JSON) of these objects; objects without one are left out."""
        if not pks:
            return {}
        self._ensure()
        out: dict[str, str | None] = {}
        with self._cursor() as cur:
            for i in range(0, len(pks), 500):
                part = pks[i:i + 500]
                cur.execute(self._sql("SELECT pk, value FROM prooflix_function_value WHERE workspace = ? AND "
                                      f"function = ? AND pk IN ({', '.join('?' for _ in part)})"),
                            (workspace, function, *part))
                out.update({str(pk): v for pk, v in cur.fetchall()})
        return out

    def all_function_values(self, workspace: str, function: str, limit: int) -> list[tuple[str, str | None, float | None]]:
        """Every stored value of a function ([(pk, value as JSON, number)]), at most ``limit``."""
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql("SELECT pk, value, num FROM prooflix_function_value WHERE workspace = ? AND "
                                  f"function = ? LIMIT {int(limit)}"), (workspace, function))
            return [(str(pk), v, None if n is None else float(n)) for pk, v, n in cur.fetchall()]

    def drop_function_values(self, workspace: str, function: str) -> None:
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql("DELETE FROM prooflix_function_value WHERE workspace = ? AND function = ?"),
                        (workspace, function))

    def start_function_run(self, workspace: str, function: str, module: str, object_type: str,
                           by: str | None) -> int:
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql("INSERT INTO prooflix_function_run (workspace, function, module, object_type, "
                                  "started, state, started_by) VALUES (?, ?, ?, ?, ?, 'running', ?)"),
                        (workspace, function, module, object_type, _now(), by))
            cur.execute(self._sql("SELECT MAX(id) FROM prooflix_function_run WHERE workspace = ? AND function = ?"),
                        (workspace, function))
            return int(cur.fetchall()[0][0])

    def finish_function_run(self, run_id: int, state: str, objects: int, errors: int, detail: str = "") -> None:
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql("UPDATE prooflix_function_run SET finished = ?, state = ?, objects = ?, errors = ?, "
                                  "detail = ? WHERE id = ?"), (_now(), state, objects, errors, detail[:2000], run_id))

    def function_runs(self, workspace: str) -> dict[str, dict]:
        """Each scheduled function's latest run: {function: {started, finished, state, objects, errors, detail, by}}."""
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql(
                "SELECT r.function, r.started, r.finished, r.state, r.objects, r.errors, r.detail, r.started_by "
                "FROM prooflix_function_run r WHERE r.workspace = ? AND r.id = (SELECT MAX(id) FROM "
                "prooflix_function_run s WHERE s.workspace = r.workspace AND s.function = r.function)"), (workspace,))
            rows = cur.fetchall()
        return {f: {"started": s, "finished": e, "state": st, "objects": o, "errors": er, "detail": d or "", "by": by}
                for f, s, e, st, o, er, d, by in rows}

    # ------------------------------------------------------------ automations
    _AUTOMATION_COLS = "id, name, description, owner, enabled, definition, created, updated"

    @staticmethod
    def _automation_row(row) -> dict:
        i, name, description, owner, enabled, definition, created, updated = row
        return {"id": int(i), "name": name, "description": description or "", "owner": owner,
                "enabled": bool(enabled), "automation": json.loads(definition), "created": created,
                "updated": updated}

    def list_automations(self, workspace: str, owner: str | None = None) -> list[dict]:
        """Every automation of the workspace (``owner``: only theirs)."""
        self._ensure()
        with self._cursor() as cur:
            if owner is None:
                cur.execute(self._sql(f"SELECT {self._AUTOMATION_COLS} FROM prooflix_automation WHERE workspace = ? "
                                      "ORDER BY name, id"), (workspace,))
            else:
                cur.execute(self._sql(f"SELECT {self._AUTOMATION_COLS} FROM prooflix_automation WHERE workspace = ? "
                                      "AND owner = ? ORDER BY name, id"), (workspace, owner))
            return [self._automation_row(r) for r in cur.fetchall()]

    def get_automation(self, workspace: str, aid: int) -> dict | None:
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql(f"SELECT {self._AUTOMATION_COLS} FROM prooflix_automation WHERE workspace = ? "
                                  "AND id = ?"), (workspace, aid))
            rows = cur.fetchall()
        return self._automation_row(rows[0]) if rows else None

    def save_automation(self, workspace: str, aid: int | None, name: str, description: str, owner: str | None,
                        enabled: bool, definition: dict, reset: bool = False) -> int:
        """Create or change one. ``reset``: its trigger changed, so the objects last seen in its set are
        forgotten (the next check takes them as they are, without firing)."""
        self._ensure()
        now = _now()
        with self._cursor() as cur:
            if aid is None:
                cur.execute(self._sql("INSERT INTO prooflix_automation (workspace, name, description, owner, enabled, "
                                      "definition, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"),
                            (workspace, name, description, owner, int(enabled), json.dumps(definition), now, now))
                cur.execute(self._sql("SELECT MAX(id) FROM prooflix_automation WHERE workspace = ? AND name = ?"),
                            (workspace, name))
                return int(cur.fetchall()[0][0])
            cur.execute(self._sql("UPDATE prooflix_automation SET name = ?, description = ?, enabled = ?, "
                                  "definition = ?, updated = ? WHERE workspace = ? AND id = ?"),
                        (name, description, int(enabled), json.dumps(definition), now, workspace, aid))
            if reset:
                self._forget_members(cur, workspace, aid)
                cur.execute(self._sql("UPDATE prooflix_automation_run SET state = 'reset' WHERE workspace = ? "
                                      "AND automation = ? AND state IN ('baseline', 'done', 'partial')"),
                            (workspace, aid))
            return aid

    def delete_automation(self, workspace: str, aid: int) -> None:
        self._ensure()
        with self._cursor() as cur:
            self._forget_members(cur, workspace, aid)
            for table, col in (("prooflix_automation_run", "automation"), ("prooflix_automation", "id")):
                cur.execute(self._sql(f"DELETE FROM {table} WHERE workspace = ? AND {col} = ?"), (workspace, aid))

    def delete_automation_runs(self, workspace: str, aid: int, ids: list[int] | None) -> int:
        """Delete its checks (``ids``, or all with None), never one still running; how many went. With none of its
        finished checks left, its next check starts again (a baseline, a first digest), so its members go too."""
        self._ensure()
        with self._cursor() as cur:
            where, args = "workspace = ? AND automation = ? AND state <> 'running'", [workspace, aid]
            if ids is not None:
                if not ids:
                    return 0
                where += f" AND id IN ({', '.join('?' for _ in ids)})"
                args += [int(i) for i in ids]
            cur.execute(self._sql(f"DELETE FROM prooflix_automation_run WHERE {where}"), tuple(args))
            gone = cur.rowcount or 0
            cur.execute(self._sql("SELECT count(*) FROM prooflix_automation_run WHERE workspace = ? AND automation = ? "
                                  "AND state IN ('baseline', 'done', 'partial')"), (workspace, aid))
            if not int(cur.fetchall()[0][0]):
                self._forget_members(cur, workspace, aid)
            return gone

    def _forget_members(self, cur, workspace: str, aid: int) -> None:
        for table in ("prooflix_automation_member", "prooflix_automation_mark"):
            cur.execute(self._sql(f"DELETE FROM {table} WHERE workspace = ? AND automation = ?"), (workspace, aid))

    def automation_members(self, workspace: str, aid: int) -> dict[str, list] | None:
        """The objects in its set at its last check, each with its watched values; None before its first check
        (or after a reset)."""
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql("SELECT count(*) FROM prooflix_automation_run WHERE workspace = ? AND automation = ? "
                                  "AND state IN ('baseline', 'done', 'partial')"), (workspace, aid))
            if not int(cur.fetchall()[0][0]):
                return None
            cur.execute(self._sql("SELECT pk FROM prooflix_automation_member WHERE workspace = ? AND automation = ?"),
                        (workspace, aid))
            out: dict[str, list] = {r[0]: [] for r in cur.fetchall()}
            cur.execute(self._sql("SELECT pk, mark FROM prooflix_automation_mark WHERE workspace = ? "
                                  "AND automation = ?"), (workspace, aid))
            out.update({pk: json.loads(mark) for pk, mark in cur.fetchall()})
            return out

    def replace_automation_members(self, workspace: str, aid: int, members: dict[str, list]) -> None:
        self._ensure()
        with self._cursor() as cur:
            self._forget_members(cur, workspace, aid)
            sql = self._sql("INSERT INTO prooflix_automation_member (workspace, automation, pk) VALUES (?, ?, ?)")
            marks = self._sql("INSERT INTO prooflix_automation_mark (workspace, automation, pk, mark) "
                              "VALUES (?, ?, ?, ?)")
            rows = list(members.items())
            for i in range(0, len(rows), 1000):
                cur.executemany(sql, [(workspace, aid, pk) for pk, _ in rows[i:i + 1000]])
                if watched := [(workspace, aid, pk, json.dumps(v)) for pk, v in rows[i:i + 1000] if v]:
                    cur.executemany(marks, watched)

    def start_automation_run(self, workspace: str, aid: int, by: str | None) -> int:
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql("INSERT INTO prooflix_automation_run (workspace, automation, started, state, "
                                  "started_by) VALUES (?, ?, ?, 'running', ?)"), (workspace, aid, _now(), by))
            cur.execute(self._sql("SELECT MAX(id) FROM prooflix_automation_run WHERE workspace = ? AND automation = ?"),
                        (workspace, aid))
            return int(cur.fetchall()[0][0])

    def finish_automation_run(self, run_id: int, state: str, members: int | None, entered: int, acted: int,
                              errors: int, detail: str = "", objects: list | None = None,
                              digest: dict | None = None, threshold: dict | None = None) -> None:
        """``digest``: an insight digest's values and findings, and ``threshold``: a number's value and whether it
        is past its line, kept in the objects column (the next check compares with it)."""
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql("UPDATE prooflix_automation_run SET finished = ?, state = ?, members = ?, "
                                  "entered = ?, acted = ?, errors = ?, detail = ?, objects = ? WHERE id = ?"),
                        (_now(), state, members, entered, acted, errors, detail[:2000],
                         json.dumps({"digest": digest} if digest is not None else
                                    {"threshold": threshold} if threshold is not None else objects or [], default=str),
                         run_id))

    _RUN_COLS = "r.id, r.automation, r.started, r.finished, r.state, r.members, r.entered, r.acted, r.errors, " \
                "r.detail, r.objects, r.started_by"

    @staticmethod
    def _run_row(row) -> dict:
        i, aid, started, finished, state, members, entered, acted, errors, detail, objects, by = row
        kept = json.loads(objects) if objects else []
        digest = kept.get("digest") if isinstance(kept, dict) else None  # an insight digest's check
        return {"id": int(i), "automation": int(aid), "started": started, "finished": finished, "state": state,
                "members": members, "entered": entered or 0, "acted": acted or 0, "errors": errors or 0,
                "detail": detail or "", "objects": kept if isinstance(kept, list) else [], "by": by,
                "digest": digest, "threshold": kept.get("threshold") if isinstance(kept, dict) else None}

    def automation_runs(self, workspace: str, aid: int | None = None, limit: int = 20, offset: int = 0) -> list[dict]:
        """Checks, newest first: one automation's ``limit`` after the newest ``offset``, or (no ``aid``) each
        one's latest."""
        self._ensure()
        with self._cursor() as cur:
            if aid is None:
                cur.execute(self._sql(
                    f"SELECT {self._RUN_COLS} FROM prooflix_automation_run r WHERE r.workspace = ? AND r.id = "
                    "(SELECT MAX(id) FROM prooflix_automation_run s WHERE s.workspace = r.workspace "
                    "AND s.automation = r.automation)"), (workspace,))
            else:
                cur.execute(self._sql(f"SELECT {self._RUN_COLS} FROM prooflix_automation_run r WHERE r.workspace = ? "
                                      f"AND r.automation = ? ORDER BY r.id DESC LIMIT {int(limit)} "
                                      f"OFFSET {int(offset)}"), (workspace, aid))
            return [self._run_row(r) for r in cur.fetchall()]

    def count_automation_runs(self, workspace: str, aid: int) -> int:
        """How many checks one automation has had."""
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql("SELECT COUNT(*) FROM prooflix_automation_run "
                                  "WHERE workspace = ? AND automation = ?"), (workspace, aid))
            return int(cur.fetchone()[0])

    def _insert_activity(self, cur, workspace: str, aid: int, name: str, owner: str | None, run: int | None, at: str,
                         rows: list[dict]) -> None:
        cur.executemany(
            self._sql("INSERT INTO prooflix_automation_activity (workspace, automation, name, owner, run, at, kind, "
                      "state, object_type, pk, title, detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"),
            [(workspace, aid, name, owner, run, at, r["kind"], r["state"], r.get("type"), r.get("key"),
              None if r.get("title") is None else str(r["title"]), json.dumps(r.get("detail") or {}, default=str))
             for r in rows])

    def record_activity(self, workspace: str, aid: int, name: str, owner: str | None, run: int,
                        rows: list[dict]) -> None:
        """What one check of an automation did: rows of {kind: action, entered or digest; state: done or failed;
        type, key, title, detail}. They stay when its checks, or the automation itself, are deleted."""
        if not rows:
            return
        self._ensure()
        with self._cursor() as cur:
            self._insert_activity(cur, workspace, aid, name, owner, run, _now(), rows)

    def automation_activity(self, workspace: str, owner: str | None = None, *, aid: int | None = None,
                            kind: str | None = None, state: str | None = None, object_type: str | None = None,
                            since: str | None = None, until: str | None = None, deleted: bool = True,
                            limit: int = 25, offset: int = 0) -> tuple[list[dict], int]:
        """What automations did, newest first (``owner``: only theirs), a page at a time, and how many there are;
        without ``deleted``, only of the automations that still exist.
        ``since`` and ``until`` (not included) are times as ``_now`` writes them."""
        self._ensure()
        where, args = ["workspace = ?"], [workspace]
        for test, value in (("owner = ?", owner), ("automation = ?", aid), ("kind = ?", kind), ("state = ?", state),
                            ("object_type = ?", object_type), ("at >= ?", since), ("at < ?", until)):
            if value is not None:
                where.append(test)
                args.append(value)
        if not deleted:
            where.append("automation IN (SELECT id FROM prooflix_automation WHERE workspace = ?)")
            args.append(workspace)
        tests = " AND ".join(where)
        with self._cursor() as cur:
            cur.execute(self._sql(f"SELECT COUNT(*) FROM prooflix_automation_activity WHERE {tests}"), tuple(args))
            total = int(cur.fetchall()[0][0])
            cur.execute(self._sql("SELECT id, automation, name, at, kind, state, object_type, pk, title, detail "
                                  f"FROM prooflix_automation_activity WHERE {tests} ORDER BY id DESC "
                                  f"LIMIT {int(limit)} OFFSET {int(offset)}"), tuple(args))
            return [{"id": int(i), "automation": int(a), "name": n, "at": at, "kind": k, "state": st, "type": t,
                     "key": pk, "title": title, "detail": json.loads(d or "{}")}
                    for i, a, n, at, k, st, t, pk, title, d in cur.fetchall()], total

    def acted_totals(self, workspace: str) -> dict[int, int]:
        """How many times each automation's action was applied to an object (an object acted on twice counts twice)."""
        self._ensure()
        with self._cursor() as cur:
            cur.execute(self._sql("SELECT automation, COUNT(*) FROM prooflix_automation_activity WHERE workspace = ? "
                                  "AND kind = 'action' AND state = 'done' GROUP BY automation"), (workspace,))
            return {int(a): int(n) for a, n in cur.fetchall()}

    def activity_filters(self, workspace: str, owner: str | None = None) -> tuple[dict[int, str], list[str]]:
        """What there is to filter the activity by: its automations (id: a name it had) and object types."""
        self._ensure()
        where, args = ("workspace = ? AND owner = ?", (workspace, owner)) if owner is not None \
            else ("workspace = ?", (workspace,))
        with self._cursor() as cur:
            cur.execute(self._sql(f"SELECT automation, MAX(name) FROM prooflix_automation_activity WHERE {where} "
                                  "GROUP BY automation"), args)
            names = {int(a): n for a, n in cur.fetchall()}
            cur.execute(self._sql(f"SELECT DISTINCT object_type FROM prooflix_automation_activity WHERE {where} "
                                  "AND object_type IS NOT NULL ORDER BY object_type"), args)
            return names, [r[0] for r in cur.fetchall()]

    def audit_log(self, workspace: str, limit: int = 200, event: str | None = None,
                  object_type: str | None = None, user: str | None = None) -> list[dict]:
        self._ensure()
        where, args = ["workspace = ?"], [workspace]
        for col, value in (("event", event), ("object_type", object_type), ("username", user)):
            if value:
                where.append(f"{col} = ?")
                args.append(value)
        with self._cursor() as cur:
            cur.execute(
                self._sql(f"SELECT id, at, username, event, object_type, pk, detail FROM prooflix_audit "
                          f"WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT {int(limit)}"),
                tuple(args),
            )
            return [{"id": i, "at": at, "user": u, "event": e, "type": t, "pk": pk, "detail": json.loads(d or "{}")}
                    for i, at, u, e, t, pk, d in cur.fetchall()]


_stores: dict[tuple[str, str, str], OntologyStore] = {}
_stores_lock = threading.Lock()


def store_for(settings) -> OntologyStore | None:
    """The store of these settings (one per database, so its tables are created once), or None."""
    if not settings.database_url:
        return None
    key = (settings.database_url, settings.database_user, settings.database_password)
    with _stores_lock:
        if key not in _stores:
            _stores[key] = OntologyStore(*key)
        return _stores[key]
