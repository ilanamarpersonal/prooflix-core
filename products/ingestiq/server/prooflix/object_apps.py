"""Apps: pages built without code on the object model (InsightIQ's Studio tab, like Palantir's Workshop).

An app is a grid of widgets, saved as JSON in the object model's database (private or shared, like an
object set)::

    {"widgets": [
        {"id": "city", "kind": "filter", "title": "City", "layout": {"x": 0, "y": 0, "w": 3, "h": 2},
         "type": "Customer", "property": "city", "control": "select", "targets": ["accounts"]},
        {"id": "accounts", "kind": "table", "title": "Big accounts", "layout": {"x": 0, "y": 2, "w": 12, "h": 8},
         "set": {"type": "Customer", "steps": [{"link": "accounts"}]}, "columns": ["balance", "status"],
         "sort": "balance", "desc": true, "page_size": 25}]}

A **table** shows an object set's last step; a **filter** narrows the tables it targets (a value from a
list, a text search, or a number range on one property of a type in their chain); **text** is a heading
or a note. The definition holds no data and no code: the widgets run through the object API with the
viewer's own access (row rules, masking, links), so sharing an app shares only its layout.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from .object_sets import ObjectSet
from .ontology import FIELD_NAME, TYPE_NAME

MAX_WIDGETS = 40
MAX_COLUMNS = 12
WIDGET_ID = r"^[a-z][a-z0-9_-]{0,31}$"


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
    columns: list[Annotated[str, Field(pattern=FIELD_NAME)]] = Field(default=[], max_length=MAX_COLUMNS)
    sort: str = Field("", pattern=r"^(|[a-z][A-Za-z0-9_]{0,63})$")  # a property of the last step, or the title
    desc: bool = False
    page_size: int = Field(25, ge=5, le=100)


class FilterWidget(_Widget):
    kind: Literal["filter"]
    type: str = Field(pattern=TYPE_NAME)
    property: str = Field(pattern=FIELD_NAME)
    control: Literal["select", "search", "range"] = "select"
    targets: list[Annotated[str, Field(pattern=WIDGET_ID)]] = Field(default=[], max_length=MAX_WIDGETS)


class TextWidget(_Widget):
    kind: Literal["text"]
    text: str = Field("", max_length=4000)


Widget = Annotated[TableWidget | FilterWidget | TextWidget, Field(discriminator="kind")]


class AppDef(BaseModel):
    widgets: list[Widget] = Field(default=[], max_length=MAX_WIDGETS)

    @model_validator(mode="after")
    def _references(self):
        ids = [w.id for w in self.widgets]
        dup = sorted({i for i in ids if ids.count(i) > 1})
        if dup:
            raise ValueError(f"widget ids must be unique: {', '.join(dup)}")
        tables = {w.id for w in self.widgets if w.kind == "table"}
        for w in self.widgets:
            if w.kind == "filter":
                bad = [t for t in w.targets if t not in tables]
                if bad:
                    raise ValueError(f"filter {w.id} targets {', '.join(bad)}, which isn't a table of this app")
        return self
