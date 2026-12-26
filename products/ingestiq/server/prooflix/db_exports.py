"""Database exports: gold tables copied out to a database (the Exports tab).

An export names a saved connection (``connections.py``: PostgreSQL, MySQL, SQL Server, Oracle or
ClickHouse), the gold tables to copy and where each goes. Like an ingestion job it is stored as an
ordinary pipeline, ``pipelines/<export id>.yaml``, with one Python task calling the platform task
``prooflix.tasks.db_export:run``, so it runs, is scheduled and shows its runs like every other
pipeline::

    # Managed by the Exports tab ...
    name: Balances to the reporting database
    schedule:
      cron: "0 6 * * *"
    tasks:
      - key: export
        type: python
        entrypoint: prooflix.tasks.db_export:run
        parameters:
          connection: reporting
          tables:
            - source: tenant1.gold.balances
              schema: public
              table: balances
            - source: tenant1.gold.customers
              schema: public
              table: customers
              mode: merge
              keys: [customer_id]

Each run makes the table in the database hold what the gold table holds now (``mode: overwrite``, the
default), or merges the gold rows into it by their key columns (``mode: merge``): rows with the same key
are updated, new ones added, and rows only the database has stay.
"""

from __future__ import annotations

from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from .connections import EXPORT_FAMILIES, KINDS, Connection
from .ingestion import JobSchedule
from .pipelines.models import PythonTask
from .pipelines.schedule_yaml import set_schedule
from .pipelines.workspace import PipelineDefinition

ENTRYPOINT = "prooflix.tasks.db_export:run"
SOURCE_PATTERN = r"^[A-Za-z0-9_]+\.gold\.[A-Za-z0-9_]+$"
SCHEMA_PATTERN = r"^[A-Za-z_][A-Za-z0-9_$#]{0,62}$"
TABLE_PATTERN = r"^[A-Za-z_][A-Za-z0-9_$#]{0,47}$"  # leaves room for the staging suffix (PostgreSQL: 63 in all)
HEADER = (
    "# Managed by the Exports tab: copies gold tables out to a database.\n"
    "# Configure it there: saving the export rewrites this file.\n"
)


class ExportTable(BaseModel):
    source: str = Field(pattern=SOURCE_PATTERN, description="<catalog>.gold.<table>")
    schema_: str = Field(alias="schema", pattern=SCHEMA_PATTERN,
                         description="the schema in the database (MySQL, ClickHouse: the database)")
    table: str = Field(pattern=TABLE_PATTERN, description="the table in the database")
    mode: Literal["overwrite", "merge"] = "overwrite"
    keys: list[str] = Field(default=[], description="merge: the columns that identify a row")

    model_config = {"populate_by_name": True}

    @model_validator(mode="after")
    def _keys(self) -> "ExportTable":
        if self.mode == "overwrite":
            self.keys = []
        elif not self.keys or not all(k.strip() for k in self.keys):
            raise ValueError(f"{self.source}: a merge needs the key columns that identify a row")
        elif len({k.lower() for k in self.keys}) < len(self.keys):
            raise ValueError(f"{self.source}: a key column is there twice")
        return self


class ExportSpec(BaseModel):
    name: str | None = None
    connection: str = Field(min_length=1)
    tables: list[ExportTable] = Field(min_length=1)
    schedule: JobSchedule | None = None  # None: runs only when started

    @field_validator("tables")
    @classmethod
    def _unique(cls, tables: list[ExportTable]) -> list[ExportTable]:
        seen = set()
        for t in tables:
            key = target_key(t.schema_, t.table)
            if key in seen:
                raise ValueError(f"two tables are exported to {t.schema_}.{t.table}")
            seen.add(key)
        return tables


def target_key(schema: str, table: str) -> tuple[str, str]:
    """Two spellings of one table count as one: most of the databases ignore case."""
    return schema.lower(), table.lower()


def can_export(conn: Connection) -> bool:
    return KINDS[conn.kind].family in EXPORT_FAMILIES


def default_schema(conn: Connection) -> str:
    """Where a table goes when nothing else is chosen."""
    return {"postgresql": "public", "sqlserver": "dbo", "oracle": conn.user.upper()}.get(conn.kind, conn.database)


def render(export_id: str, spec: ExportSpec) -> str:
    n = len(spec.tables)
    body = {
        "name": spec.name or export_id,
        "description": f"Copies {n} gold table{'s' if n != 1 else ''} to the {spec.connection} database (Exports tab).",
        "tasks": [{
            "key": "export",
            "type": "python",
            "entrypoint": ENTRYPOINT,
            "parameters": {"connection": spec.connection,
                           "tables": [t.model_dump(by_alias=True, exclude_defaults=True) for t in spec.tables]},
        }],
    }
    text = HEADER + yaml.safe_dump(body, sort_keys=False, default_flow_style=None, width=120, allow_unicode=True)
    s = spec.schedule
    return set_schedule(text, (s.cron.strip(), s.timezone.strip() or "UTC", s.enabled)) if s else text


def export_of(definition: PipelineDefinition) -> dict | None:
    """The export a pipeline holds, or None when it isn't one."""
    spec = definition.spec
    if spec is None or len(spec.tasks) != 1:
        return None
    task = spec.tasks[0]
    if not isinstance(task, PythonTask) or task.entrypoint != ENTRYPOINT:
        return None
    tables = task.parameters.get("tables")
    return {
        "id": definition.id,
        "name": spec.name or definition.id,
        "connection": str(task.parameters.get("connection") or ""),
        "tables": [t for t in tables if isinstance(t, dict) and {"source", "schema", "table"} <= t.keys()]
        if isinstance(tables, list) else [],
        "schedule": spec.schedule.model_dump() if spec.schedule else None,
    }
