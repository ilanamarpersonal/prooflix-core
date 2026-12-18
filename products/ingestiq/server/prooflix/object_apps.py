"""Apps: pages built without code on the object model (InsightIQ's Studio tab, like Palantir's Workshop).

An app is a grid of widgets, saved as JSON in the object model's database (private or shared, like an
object set)::

    {"widgets": [
        {"id": "city", "kind": "filter", "title": "City", "layout": {"x": 0, "y": 0, "w": 3, "h": 2},
         "type": "Customer", "property": "city", "control": "select", "targets": ["accounts"]},
        {"id": "accounts", "kind": "table", "title": "Big accounts", "layout": {"x": 0, "y": 2, "w": 12, "h": 8},
         "set": {"type": "Customer", "steps": [{"link": "accounts"}]}, "columns": ["balance", "status"],
         "sort": "balance", "desc": true, "page_size": 25}]}

A **table** shows an object set's last step, with buttons for the actions it offers (on a row, or to create an
object) and a row's object beside it when ``details`` is on; a **number** one value over it (one of its type's metrics, a
count, or a sum, average, minimum or maximum of a property); a **chart** that value per group (a property's values, or a date's
day, week, month, quarter or year) as bars, a line, an area or a pie; a **filter** narrows the widgets it
targets (a value from a list, a text search, or a number range on one property of a type in their chain);
**text** is a heading or a note. The definition holds no data and no code: the widgets run through the object API with the
viewer's own access (row rules, masking, links, who may run an action), so sharing an app shares only its layout.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from .object_sets import BUCKETS, MAX_GROUPS, METRICS, ObjectSet
from .ontology import FIELD_NAME, TYPE_NAME

MAX_WIDGETS = 40
MAX_COLUMNS = 12
MAX_ACTIONS = 8
WIDGET_ID = r"^[a-z][a-z0-9_-]{0,31}$"
COLUMN = r"^(fn:)?[a-z][A-Za-z0-9_]{0,63}$"  # a property, or fn:<a read function>
# a property of the last step's type, or Type.property of a type an earlier step reached it from
GROUP_BY = r"^([A-Z][A-Za-z0-9]{0,63}\.)?[a-z][A-Za-z0-9_]{0,63}$"
CHART_KINDS = ("bar", "horizontal_bar", "line", "area", "pie", "donut")


class Layout(BaseModel):
    """The widget's place on a 12-column grid (rows of 40 px)."""

    x: int = Field(0, ge=0, le=11)
    y: int = Field(0, ge=0, le=1000)
    w: int = Field(6, ge=1, le=12)
    h: int = Field(4, ge=1, le=40)

    @model_validator(mode="after")
    def _fits(self):
        if self.x + self.w > 12:
            raise ValueError("a widget must fit in the 12 columns (x + w ≤ 12)")
        return self


class _Widget(BaseModel):
    id: str = Field(pattern=WIDGET_ID)
    title: str = Field("", max_length=120)
    layout: Layout = Layout()


class TableWidget(_Widget):
    kind: Literal["table"]
    set: ObjectSet
    # properties of the last step's type, and read functions on it as fn:<name> (computed for the page shown)
    columns: list[Annotated[str, Field(pattern=COLUMN)]] = Field(default=[], max_length=MAX_COLUMNS)
    # a property of the last step, the title (empty), or fn:<name> of a scheduled function (its stored values)
    sort: str = Field("", pattern=r"^(|(fn:)?[a-z][A-Za-z0-9_]{0,63})$")
    desc: bool = False
    page_size: int = Field(25, ge=5, le=100)
    # buttons: actions of the last step's type, and action functions on it as fn:<name>. They say which are offered:
    # who may run one is the action's own rule, checked when it runs
    actions: list[Annotated[str, Field(pattern=COLUMN)]] = Field(default=[], max_length=MAX_ACTIONS)
    details: bool = False  # a row opens its object: properties, linked objects, history

    @model_validator(mode="after")
    def _once(self):
        if len(set(self.actions)) != len(self.actions):
            raise ValueError("an action has one button")
        return self


class FilterWidget(_Widget):
    kind: Literal["filter"]
    type: str = Field(pattern=TYPE_NAME)
    property: str = Field(pattern=FIELD_NAME)
    control: Literal["select", "search", "range"] = "select"
    targets: list[Annotated[str, Field(pattern=WIDGET_ID)]] = Field(default=[], max_length=MAX_WIDGETS)


class _Measure(BaseModel):
    """What a number or a chart measures over its set's last step: one of its type's metrics (``measure``), else
    count, or a property's sum, avg, min, max."""

    set: ObjectSet
    measure: str = Field("", pattern=r"^(|[a-z][A-Za-z0-9_]{0,63})$")  # a metric of the last step's type
    metric: Literal[METRICS] = "count"  # type: ignore[valid-type]
    property: str = Field("", pattern=r"^(|[a-z][A-Za-z0-9_]{0,63})$")

    @model_validator(mode="after")
    def _needs_property(self):
        if not self.measure and self.metric != "count" and not self.property:
            raise ValueError(f"{self.metric} needs a property to {self.metric}")
        return self


class MetricWidget(_Widget, _Measure):
    kind: Literal["metric"]


class ChartWidget(_Widget, _Measure):
    kind: Literal["chart"]
    chart: Literal[CHART_KINDS] = "bar"  # type: ignore[valid-type]
    group_by: str = Field(pattern=GROUP_BY)
    bucket: Literal[BUCKETS] = "none"  # type: ignore[valid-type]
    limit: int = Field(10, ge=1, le=MAX_GROUPS)  # the top groups by value (time buckets: in time order)


class TextWidget(_Widget):
    kind: Literal["text"]
    text: str = Field("", max_length=4000)


Widget = Annotated[TableWidget | MetricWidget | ChartWidget | FilterWidget | TextWidget, Field(discriminator="kind")]
# the widgets that run an object set, so a filter can narrow them
MEASURED = ("table", "metric", "chart")


class AppDef(BaseModel):
    widgets: list[Widget] = Field(default=[], max_length=MAX_WIDGETS)

    @model_validator(mode="after")
    def _references(self):
        ids = [w.id for w in self.widgets]
        dup = sorted({i for i in ids if ids.count(i) > 1})
        if dup:
            raise ValueError(f"widget ids must be unique: {', '.join(dup)}")
        measured = {w.id for w in self.widgets if w.kind in MEASURED}
        for w in self.widgets:
            if w.kind == "filter":
                bad = [t for t in w.targets if t not in measured]
                if bad:
                    raise ValueError(f"filter {w.id} targets {', '.join(bad)}, which isn't a table, number or chart "
                                     "of this app")
        return self
