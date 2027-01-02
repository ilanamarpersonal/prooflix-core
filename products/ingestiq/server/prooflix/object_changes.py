"""What actions did to objects, laid over the tables in every read.

An action never writes the lake (principle 3): its changes are rows in the object model's database
(``ontology_store.py``). This module turns a type's rows into a ``Changes`` (values set, objects created
or deleted, pairs linked or unlinked through a link table) and lays them over the type's **object view**,
so filters, sorting, numbers, charts, links, exports, functions and guards all see the objects as they
are now, not as the last pipeline left them.

``attach`` gives each type its changes for one request; ``ontology.object_view`` and ``via_sql`` then
name this attachment's tables in their SQL (``prooflix_objects_<id>_e``: edits, ``_c``: created objects,
``_d``: deleted keys, ``_l<n>``/``_u<n>``: pairs linked and unlinked), and ``provide`` registers them in
the DuckDB connection that runs it. The values stay out of the SQL text, which people can read.

- A created object is the action's values until a row with its key is in the table: then the row is used
  (the edits still lie over it).
- A deleted object is hidden, whatever its table says, until it is restored. Its key isn't reused.
- The fast-search index holds the table's rows only (see ``search`` in ``api/ontology.py``).
"""

from __future__ import annotations

import re
import threading
import uuid
import weakref
from dataclasses import dataclass, field

import pyarrow as pa

from .ontology_store import StoreError

MARKER = "$object"  # the edit that says an object was created, deleted or restored (no property starts with $)
LINK = "$link:"  # $link:<link>: {"to": key, "linked": bool}
MAX_HIDDEN = 10_000  # objects deleted by actions that a fast search leaves out; past it the tables are searched
MAX_CREATED = 20_000  # objects of one type made by actions: more belong in a table
NAME = re.compile(r"prooflix_objects_[0-9a-f]{32}")


def _text(v) -> str | None:
    return None if v is None else "true" if v is True else "false" if v is False else str(v)


@dataclass
class Changes:
    """The changes of one type's objects, from its edit rows (oldest first)."""

    edits: dict[str, dict] = field(default_factory=dict)  # {key: {property: value}}, created objects' too
    created: set[str] = field(default_factory=set)
    deleted: dict[str, dict] = field(default_factory=dict)  # {key: {by, at}}
    links: dict[str, dict[tuple[str, str], bool]] = field(default_factory=dict)  # {link: {(from, to): linked}}
    _tables: dict = field(default_factory=dict, repr=False)

    @classmethod
    def of(cls, rows) -> "Changes":
        """``rows``: (key, property, value, by, at), oldest first."""
        c = cls()
        for pk, prop, value, by, at in rows:
            if prop == MARKER:
                if value == "created":
                    c.created.add(pk)
                if value == "deleted":
                    c.deleted[pk] = {"by": by, "at": at}
                else:
                    c.deleted.pop(pk, None)
            elif prop.startswith(LINK):
                c.links.setdefault(prop[len(LINK):], {})[(pk, str(value["to"]))] = bool(value["linked"])
            else:
                c.edits.setdefault(pk, {})[prop] = value
        return c

    def edited(self, props: list[str]) -> list[str]:
        """Which of these properties an action set, on an object of the table."""
        hit = {p for k, e in self.edits.items() if k not in self.created for p in e}
        return [p for p in props if p in hit]

    def table(self, kind: str, props: tuple[str, ...] = (), link: str = "") -> pa.Table:
        """One of its tables as Arrow, every value as text (kept: the same changes serve many requests)."""
        key = (kind, props, link)
        if key not in self._tables:
            self._tables[key] = self._build(kind, props, link)
        return self._tables[key]

    def _build(self, kind: str, props: tuple[str, ...], link: str) -> pa.Table:
        if kind == "d":
            return pa.table({"__pk": pa.array(list(self.deleted), pa.string())})
        if kind in "lu":
            pairs = [p for p, linked in self.links[link].items() if linked == (kind == "l")]
            return pa.table({"f": pa.array([a for a, _ in pairs], pa.string()),
                             "t": pa.array([b for _, b in pairs], pa.string())})
        keys = [k for k in self.edits if (k in self.created) == (kind == "c")]
        cols = {"__pk": pa.array(keys, pa.string())}
        for j, p in enumerate(props):
            cols[f"v{j}"] = pa.array([_text(self.edits[k].get(p)) for k in keys], pa.string())
            if kind == "e":
                cols[f"s{j}"] = pa.array([p in self.edits[k] for k in keys], pa.bool_())
        return pa.table(cols)


class Attached:
    """A type's changes as one request's SQL names them."""

    def __init__(self, t, changes: Changes):
        self.type, self.changes = t, changes
        self.name = "prooflix_objects_" + uuid.uuid4().hex
        self.props = tuple(changes.edited([p.api_name for p in t.properties if p.api_name != t.primary_key]))
        self.links = [k.api_name for k in t.links if k.storage != "property" and k.api_name in changes.links]

    def view(self, base: str) -> str:
        """The object view with the changes laid over it."""
        from .ontology import q

        c, pk = self.changes, f"CAST(v.{q(self.type.primary_key)} AS VARCHAR)"
        sql = base
        if self.props:
            replace = ", ".join(f"CASE WHEN e.s{j} THEN e.v{j} ELSE v.{q(p)} END AS {q(p)}"
                                for j, p in enumerate(self.props))
            sql = (f"SELECT v.* REPLACE ({replace}) FROM ({sql}) AS v LEFT JOIN {self.name}_e AS e "
                   f"ON {pk} = e.__pk")
        if c.deleted:
            sql = f"SELECT * FROM ({sql}) AS v WHERE {pk} NOT IN (SELECT __pk FROM {self.name}_d)"
        if c.created - set(c.deleted):
            gone = f"c.__pk NOT IN (SELECT __pk FROM {self.name}_d) AND " if c.deleted else ""
            cols = ", ".join(f"c.{q(p.api_name)}" for p in self.type.properties)
            sql = (f"SELECT * FROM ({sql}) AS t UNION ALL SELECT {cols} FROM {self.name}_c AS c WHERE {gone}"
                   f"NOT EXISTS (SELECT 1 FROM ({base}) AS v WHERE {pk} = c.__pk)")
        return sql

    def created_sql(self) -> str | None:
        """The objects actions created (and didn't delete), as a SELECT; also those whose row has come since."""
        from .ontology import q

        c = self.changes
        if not c.created - set(c.deleted):
            return None
        gone = f" WHERE __pk NOT IN (SELECT __pk FROM {self.name}_d)" if c.deleted else ""
        return f"SELECT {', '.join(q(p.api_name) for p in self.type.properties)} FROM {self.name}_c{gone}"

    def via(self, link: str, table: str, here: str, there: str, forward: bool) -> str:
        """A link table's pairs with those actions linked added, and those they unlinked removed."""
        from .ontology import q

        n = self.links.index(link)
        a, b = (("f", "t") if forward else ("t", "f"))  # the pairs are kept from the link's own type
        h, r = f"CAST(x.{q(here)} AS VARCHAR)", f"CAST(x.{q(there)} AS VARCHAR)"
        return (f"(SELECT {h} AS {q(here)}, {r} AS {q(there)} FROM {table} AS x WHERE NOT EXISTS (SELECT 1 FROM "
                f"{self.name}_u{n} AS u WHERE u.{a} = {h} AND u.{b} = {r}) "
                f"UNION SELECT {a}, {b} FROM {self.name}_l{n})")

    def provide(self, conn, types: dict[str, str]) -> None:
        """Register its tables in a connection, each value as its column's type (nothing when it doesn't fit).
        ``types``: the DuckDB types of the table's columns."""
        from .ontology import kind_of, q

        c = self.changes
        if c.deleted:
            conn.register(f"{self.name}_d", c.table("d"))
        for n, link in enumerate(self.links):
            conn.register(f"{self.name}_l{n}", c.table("l", link=link))
            conn.register(f"{self.name}_u{n}", c.table("u", link=link))
        if not self.props and not c.created:
            return
        kinds = {p.api_name: kind_of(p, types) or "VARCHAR" for p in self.type.properties}
        if self.props:
            conn.register(f"{self.name}_et", c.table("e", self.props))
            cols = ", ".join(f"TRY_CAST(v{j} AS {kinds[p]}) AS v{j}, s{j}" for j, p in enumerate(self.props))
            conn.execute(f"CREATE TEMP VIEW {self.name}_e AS SELECT __pk, {cols} FROM {self.name}_et")
        if c.created:
            props = tuple(p.api_name for p in self.type.properties)
            conn.register(f"{self.name}_ct", c.table("c", props))
            cols = ", ".join(f"TRY_CAST(v{j} AS {kinds[p]}) AS {q(p)}" for j, p in enumerate(props))
            conn.execute(f"CREATE TEMP VIEW {self.name}_c AS SELECT __pk, {cols} FROM {self.name}_ct")


# the attachments alive now, by the name their SQL uses (each is kept by its type, for as long as that is used)
_live: "weakref.WeakValueDictionary[str, Attached]" = weakref.WeakValueDictionary()
_cache: dict[tuple, tuple[int, Changes]] = {}  # (database, workspace, type) -> (its last edit, the changes)
_lock = threading.Lock()


def attach(types, store, workspace: str) -> str | None:
    """Give each type the changes actions made to its objects. A database that is down leaves them as their
    tables have them (the problem is returned)."""
    if store is None or not types:
        return None
    try:
        versions = store.edit_versions(workspace)
        for t in types:
            last = versions.get(t.api_name)
            if last is None:
                continue
            key = (store.url, workspace, t.api_name)
            kept = _cache.get(key)
            if kept is None or kept[0] != last:
                kept = (last, Changes.of(store.type_changes(workspace, t.api_name, last)))
                with _lock:
                    _cache[key] = kept
            t._changes = Attached(t, kept[1])
            _live[t._changes.name] = t._changes
    except StoreError as e:
        return str(e)
    return None


def provide(conn, sql: str, given: set[str], types) -> None:
    """Register what ``sql`` names of the attached changes, once per connection (``given``). ``types(table)``: the
    DuckDB types of a table's columns."""
    for name in set(NAME.findall(sql)) - given:
        a = _live.get(name)
        if a is not None:
            a.provide(conn, types(a.type.source.table))
            given.add(name)


def of(t) -> Changes:
    """The type's changes in this request (none: an empty one)."""
    return t._changes.changes if t._changes is not None else Changes()
