"""Object sets: questions built step by step, saved and shared (InsightIQ's Object sets tab).

A set starts from a type with filters, then follows links ("search around"), each step with filters
of its own::

    {"type": "Customer", "filters": [{"property": "city", "op": "eq", "value": "Haifa"}],
     "steps": [{"link": "accounts"},
               {"link": "transactions", "filters": [{"property": "amount", "op": "gt", "value": 10000}]}]}

``compile`` turns it into one SELECT per step over the object views (so row rules, casts and link
tables all apply) and the API counts each step and pages through the last. A set runs with the
viewer's own access: a type they don't see can't be a step, and they can't filter on sensitive
properties they don't see. Filters see objects as actions left them (``object_changes.py``).
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from . import ontology
from .ontology import FIELD_NAME, TYPE_NAME, Filter, Metric, ObjectType, lit, object_view, q

MAX_STEPS = 4
OPS = ("eq", "ne", "contains", "gt", "gte", "lt", "lte", "in", "is_null", "not_null")


class Step(BaseModel):
    link: str = Field(pattern=FIELD_NAME)
    filters: list[Filter] = Field(default=[], max_length=10)


class ObjectSet(BaseModel):
    type: str = Field(pattern=TYPE_NAME)
    filters: list[Filter] = Field(default=[], max_length=10)
    steps: list[Step] = Field(default=[], max_length=MAX_STEPS)


class SetError(ValueError):
    """The set names something the viewer can't use (a type, link or property)."""


def _value_sql(v) -> str:
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return repr(v)
    return lit(str(v))  # DuckDB casts a text value to the column's type (numbers, dates)


def _where(t: ObjectType, filters: list[Filter], alias: str, user, sensitive_ok: bool | None = None) -> list[str]:
    out = []
    names = {p.api_name: p for p in t.properties}
    for f in filters:
        p = names.get(f.property)
        if p is None:
            raise SetError(f"{t.api_name} has no property {f.property}")
        if p.sensitive and not (ontology.can_see_sensitive(user, t) if sensitive_ok is None else sensitive_ok):
            raise SetError(f"{t.api_name}.{f.property} is sensitive: you can't filter on it")
        col = f"{alias}.{q(f.property)}"
        if f.op == "is_null":
            out.append(f"{col} IS NULL")
        elif f.op == "not_null":
            out.append(f"{col} IS NOT NULL")
        elif f.value is None or f.value == "":
            raise SetError(f"{t.api_name}.{f.property}: give a value")
        elif f.op == "contains":
            pattern = "%" + str(f.value).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            out.append(f"CAST({col} AS VARCHAR) ILIKE {lit(pattern)} ESCAPE '\\'")
        elif f.op == "in":
            values = f.value if isinstance(f.value, list) else [x.strip() for x in str(f.value).split(",") if x.strip()]
            out.append(f"CAST({col} AS VARCHAR) IN ({', '.join(lit(str(x)) for x in values) or 'NULL'})")
        else:
            sign = {"eq": "=", "ne": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[f.op]
            out.append(f"{col} {sign} {_value_sql(f.value)}")
    return out


def compile(s: ObjectSet, visible: dict[str, ObjectType], user, sensitive_ok: bool | None = None,
            plain: bool = False) -> list[dict]:
    """[{type, link, sql}] for each step: the base type, then each link followed. SetError when the set
    names a type, link or property the viewer can't use. ``sensitive_ok=False``: no filters on sensitive
    properties whatever the user may see (AI Assist). ``plain``: over the tables alone, without what actions
    changed (SQL to show people, which names only tables). Each step keeps the types its SQL reads (``refs``)."""
    view = lambda x: object_view(x, plain)  # noqa: E731
    t = visible.get(s.type)
    if t is None:
        raise SetError(f"No object type {s.type}")
    where = _where(t, s.filters, "s0", user, sensitive_ok)
    sql = f"SELECT * FROM ({view(t)}) AS s0" + (f" WHERE {' AND '.join(where)}" if where else "")
    out = [{"type": t.api_name, "link": None, "sql": sql, "refs": [t]}]
    for i, step in enumerate(s.steps, start=1):
        k = next((x for x in ontology.links_of(t.api_name, visible) if x["name"] == step.link), None)
        if k is None or k["target"] not in visible:
            raise SetError(f"{t.api_name} has no link {step.link}")
        target = visible[k["target"]]
        alias = f"s{i}"
        here = f"SELECT CAST(p.{q(k['here'])} AS VARCHAR) FROM ({sql}) AS p"
        if k["via"]:
            via = k["via"]
            here = (f"SELECT CAST({q(via['there'])} AS VARCHAR) FROM "
                    f"{ontology.table_sql(via['table']) if plain else ontology.via_sql(via)} "
                    f"WHERE CAST({q(via['here'])} AS VARCHAR) IN ({here})")
        conds = [f"CAST({alias}.{q(k['there'])} AS VARCHAR) IN ({here})"] + _where(target, step.filters, alias, user,
                                                                                    sensitive_ok)
        sql = f"SELECT * FROM ({view(target)}) AS {alias} WHERE {' AND '.join(conds)}"
        out.append({"type": target.api_name, "link": step.link, "sql": sql, "k": k, "refs": [*out[-1]["refs"], target]})
        t = target
    return out


def page_sql(stage: dict, t: ObjectType, limit: int, offset: int, sort: str = "", desc: bool = False,
             sensitive_ok: bool = False) -> str:
    """A page of a step's objects, by title (or by ``sort``, a property of its type that isn't sensitive)."""
    order = f"{q(t.title)} NULLS LAST"
    if sort:
        p = next((x for x in t.properties if x.api_name == sort), None)
        if p is None:
            raise SetError(f"{t.api_name} has no property {sort} to sort by")
        if p.sensitive and not sensitive_ok:
            raise SetError(f"{t.api_name}.{sort} is sensitive: it can't sort")
        order = f"{q(sort)} {'DESC' if desc else 'ASC'} NULLS LAST, {order}"
    return (f"SELECT * FROM ({stage['sql']}) AS r ORDER BY {order}, {q(t.primary_key)} "
            f"LIMIT {int(limit)} OFFSET {int(offset)}")


def count_sql(stage: dict) -> str:
    return f"SELECT count(*) FROM ({stage['sql']}) AS r"


def link_tables(s: ObjectSet, visible: dict[str, ObjectType]) -> list[str]:
    """The link tables a set reads (they must exist before it can run)."""
    out, t = [], visible.get(s.type)
    for step in s.steps:
        if t is None:
            break
        k = next((x for x in ontology.links_of(t.api_name, visible) if x["name"] == step.link), None)
        if k is None:
            break
        if k["via"]:
            out.append(k["via"]["table"])
        t = visible.get(k["target"])
    return out


# ------------------------------------------------------------ aggregates (AI Assist's charts)
METRICS = ("count", "sum", "avg", "min", "max")
BUCKETS = ("none", "day", "week", "month", "quarter", "year")
MAX_GROUPS = 50
MAX_SPLITS = 8
EMPTY = "(empty)"


def _label(alias: str, prop: str, bucket: str) -> str:
    col = f"{alias}.{q(prop)}"
    if bucket == "none":
        return f"coalesce(CAST({col} AS VARCHAR), {lit(EMPTY)})"
    at = f"date_trunc({lit(bucket)}, TRY_CAST({col} AS TIMESTAMP))"
    fmt = {"day": "%Y-%m-%d", "week": "%Y-%m-%d", "month": "%Y-%m", "year": "%Y"}.get(bucket)
    text = (f"strftime({at}, '%Y') || ' Q' || CAST(quarter({at}) AS VARCHAR)" if bucket == "quarter"
            else f"strftime({at}, {lit(fmt)})")
    return f"coalesce({text}, {lit(EMPTY)})"


def _joined(stages: list[dict], back_to: int) -> str:
    """The last step's objects (``r{last}``), each joined to the objects it was reached from, back to step
    ``back_to`` (``r{i}`` for step i), so an earlier type's properties can group them."""
    last = len(stages) - 1
    sql = f"({stages[last]['sql']}) AS r{last}"
    for i in range(last, back_to, -1):
        k, child, parent = stages[i]["k"], f"r{i}", f"r{i - 1}"
        if k["via"]:
            v = f"v{i}"
            sql += (f" JOIN {ontology.via_sql(k['via'])} AS {v} "
                    f"ON CAST({v}.{q(k['via']['there'])} AS VARCHAR) = CAST({child}.{q(k['there'])} AS VARCHAR)"
                    f" JOIN ({stages[i - 1]['sql']}) AS {parent} "
                    f"ON CAST({parent}.{q(k['here'])} AS VARCHAR) = CAST({v}.{q(k['via']['here'])} AS VARCHAR)")
        else:
            sql += (f" JOIN ({stages[i - 1]['sql']}) AS {parent} "
                    f"ON CAST({parent}.{q(k['here'])} AS VARCHAR) = CAST({child}.{q(k['there'])} AS VARCHAR)")
    return sql


def measure_sql(t: ObjectType, m: Metric, alias: str) -> str:
    """A metric of ``t`` as one aggregate expression over ``alias``'s rows: its filters become a FILTER clause
    (``count(*) FILTER (WHERE status = 'frozen')``), a ratio divides its two metrics (no value over 0)."""
    if m.agg == "ratio":
        by = {x.api_name: x for x in t.metrics}
        num, den = by.get(m.numerator or ""), by.get(m.denominator or "")
        if num is None or den is None:
            raise SetError(f"{t.api_name}.{m.api_name}: its numerator and denominator must be metrics of {t.api_name}")
        return f"(CAST({measure_sql(t, num, alias)} AS DOUBLE) / NULLIF({measure_sql(t, den, alias)}, 0))"
    where = _where(t, m.filters, alias, None, sensitive_ok=False)
    col = f"{alias}.{q(m.property)}" if m.property else ""
    if m.property and m.property not in {p.api_name for p in t.properties}:
        raise SetError(f"{t.api_name} has no property {m.property} (metric {m.api_name})")
    if m.property and t.prop(m.property).sensitive:
        raise SetError(f"{t.api_name}.{m.property} is sensitive: a metric can't measure it")
    agg = ("count(*)" if m.agg == "count" else f"count(DISTINCT {col})" if m.agg == "count_distinct"
           else f"{m.agg}(TRY_CAST({col} AS DOUBLE))")
    return agg + (f" FILTER (WHERE {' AND '.join(where)})" if where else "")


def metric_of(t: ObjectType, name: str) -> Metric:
    m = next((x for x in t.metrics if x.api_name == name), None)
    if m is None:
        raise SetError(f"{t.api_name} has no metric {name}")
    return m


def aggregate_sql(stages: list[dict], stage_types: list[ObjectType], *, group_by: str, bucket: str, split_by: str,
                  metric: str, prop: str, order: str, limit: int, sensitive_ok: bool = False,
                  measure: str = "") -> str:
    """One row per group (and split): ``g``, ``s``, ``v`` and ``groups_total`` (the groups before the limit),
    over the last step's objects. ``group_by`` and ``split_by`` name a property of the last step's type, or
    ``Type.property`` of a type an earlier step reached them from (each object then joins its own: an account
    grouped by its customer's city). The top ``limit`` groups by value (time buckets: in time order), the top
    MAX_SPLITS splits. ``measure``: a metric of the last step's type (``Metric``) in place of ``metric`` and
    ``prop``. SetError when a property or metric doesn't exist or is sensitive."""
    last = len(stages) - 1

    def ref(name: str, role: str, own_only: bool = False) -> tuple[int, str] | None:
        if not name:
            return None
        at, prop_name = last, name
        if "." in name:
            tname, prop_name = name.split(".", 1)
            steps = [i for i, t in enumerate(stage_types) if t.api_name == tname]
            if not steps:
                raise SetError(f"{tname} isn't a step of this set ({role} {name}): start from it or follow a link to it")
            at = steps[-1]
            if own_only and at != last:
                raise SetError(f"{role} must be a property of {stage_types[last].api_name}, the objects measured")
        t = stage_types[at]
        p = next((x for x in t.properties if x.api_name == prop_name), None)
        if p is None:
            raise SetError(f"{t.api_name} has no property {prop_name} ({role})")
        if p.sensitive and not sensitive_ok:
            raise SetError(f"{t.api_name}.{prop_name} is sensitive: it can't be grouped or summed")
        return at, prop_name

    named = metric_of(stage_types[last], measure) if measure else None
    if named:
        metric, prop = "count", ""
    if metric not in METRICS:
        raise SetError(f"metric must be one of {', '.join(METRICS)}")
    if bucket not in BUCKETS:
        raise SetError(f"bucket must be one of {', '.join(BUCKETS)}")
    if metric != "count" and not prop:
        raise SetError(f"{metric} needs a property to {metric}")
    if bucket != "none" and not group_by:
        raise SetError("a bucket needs group_by (a date or timestamp property)")
    gr, sr, pr = ref(group_by, "group_by"), ref(split_by, "split_by"), ref(prop, "property", own_only=True)
    back_to = min([last] + [x[0] for x in (gr, sr) if x])
    g = _label(f"r{gr[0]}", gr[1], bucket) if gr else lit("All")
    s = _label(f"r{sr[0]}", sr[1], "none") if sr else "NULL"
    if named:
        v = measure_sql(stage_types[last], named, f"r{last}")
    else:
        v = "count(*)" if metric == "count" else f"{metric}(TRY_CAST(r{last}.{q(pr[1])} AS DOUBLE))"
    limit = max(1, min(int(limit or 20), MAX_GROUPS))
    if bucket != "none" or order == "label":
        by = "g"
    elif order == "value_asc":
        by = "v ASC NULLS LAST, g"
    else:
        by = "v DESC NULLS LAST, g"
    head = f"WITH a AS (SELECT {g} AS g, {s} AS s, {v} AS v FROM {_joined(stages, back_to)} GROUP BY 1, 2) "
    total = "(SELECT count(DISTINCT g) FROM a) AS groups_total"
    if not split_by:
        return f"{head}SELECT g, s, v, {total} FROM a ORDER BY {by} LIMIT {limit}"
    rank = "g" if by == "g" else ("sv ASC NULLS LAST, g" if order == "value_asc" else "sv DESC NULLS LAST, g")
    return (f"{head}, tg AS (SELECT g, row_number() OVER (ORDER BY {rank}) AS n "
            f"FROM (SELECT g, sum(v) AS sv FROM a GROUP BY g) ORDER BY n LIMIT {limit}), "
            f"ts AS (SELECT s FROM a GROUP BY s ORDER BY sum(v) DESC NULLS LAST, s LIMIT {MAX_SPLITS}) "
            f"SELECT a.g, a.s, a.v, {total} FROM a JOIN tg ON a.g = tg.g WHERE a.s IN (SELECT s FROM ts) "
            f"ORDER BY tg.n, a.s")
