"""``/api/ontology/lineage``: the workspace's lineage graph (InsightIQ → Lineage, with the Object Model's access)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status

from .. import lineage
from ..ontology_store import StoreError
from . import functions as functions_api, ontology as objects_api
from .deps import CatalogPaths, get_catalog_paths
from .sql import hidden_schemas

router = APIRouter(prefix="/api/ontology", tags=["lineage"])


@router.get("/lineage")
def get_lineage(request: Request, paths: CatalogPaths = Depends(get_catalog_paths),
                engine=Depends(objects_api._engine)) -> dict:
    """Sources, pipelines, tables, object types and what is built on them, with how each arrow is known. Only
    the types, guards, sets and apps the user may see are in it; ``hidden`` counts the others, so a change
    isn't taken for harmless because its users can't be seen."""
    hidden_tables = set(hidden_schemas(paths))
    tables = {n: t for n, t in engine.tables.items() if t["schema"] not in hidden_tables}
    visible = objects_api._visible(request)
    hidden = len(objects_api._published(objects_api._root(request))) - len(visible)
    guards: list[dict] = []
    sets: list[dict] = []
    apps: list[dict] = []
    store, ws, me = objects_api._store(request), objects_api._workspace(request), objects_api._user(request)
    if store is not None:
        try:
            every = store.list_automations(ws), store.list_sets(ws, None), store.list_apps(ws, None)
        except StoreError as e:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None
        admin = me is None or me.role == "admin"
        guards, sets, apps = ([x for x in found if admin or x["owner"] == me.username or x.get("shared")]
                              for found in every)
        hidden += sum(map(len, every)) - len(guards) - len(sets) - len(apps)
    pipelines = request.app.state.workspace.load_all()
    functions = [f for m in functions_api.published(request).values() for f in m["functions"]]
    return {**lineage.build(tables, pipelines, visible, guards, sets, apps, functions), "hidden": hidden}
