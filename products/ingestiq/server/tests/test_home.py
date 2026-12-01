"""The portal home page's live figures: per product, only for products the user can open."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from prooflix.config import Settings
from prooflix.main import create_app
from prooflix.runs import Run, RunStatus

GOOD = "Secret123"


def test_home_figures_follow_the_users_tabs(tmp_path: Path):
    ws = tmp_path / "ws"
    (ws / "pipelines").mkdir(parents=True)
    settings = Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "c", auth=True)
    with TestClient(create_app(settings)) as c:
        c.post("/api/auth/setup", json={"username": "boss", "password": GOOD})
        now = datetime.now(timezone.utc)
        store = c.app.state.store
        store.save(Run(pipeline="orders", status=RunStatus.SUCCEEDED, ended_at=now))
        store.save(Run(pipeline="orders", status=RunStatus.FAILED, ended_at=now))
        store.save(Run(pipeline="old", status=RunStatus.FAILED, created_at=now - timedelta(days=3)))
        c.app.state.alert_store.add_history({"id": "a1", "source": "monitoring", "state": "firing", "line": "x"})
        c.app.state.alert_store.add_history({"id": "a2", "source": "monitoring", "state": "firing", "line": "y",
                                             "dismissed": {"by": "boss", "at": "now"}})

        home = c.get("/api/home").json()  # an admin: every product
        runs = home["products"]["ingestiq"]
        assert runs["runs"] == 2 and runs["failed"] == 1 and runs["last_finished"]  # the 3-day-old one isn't recent
        assert home["products"]["insightiq"] == {"types": 0, "searchable": None}  # no OpenSearch here
        assert home["products"]["monitoring"]["alerts"] == 1  # the dismissed one doesn't count
        assert [a["tone"] for a in home["attention"]] == ["danger", "warning"]
        assert home["attention"][0]["href"] == "/ingestiq/pipelines"

        for name, tabs in (("watcher", ["monitoring"]), ("nobody", [])):
            c.post("/api/users", json={"username": name, "password": GOOD, "tabs": tabs})
        c.post("/api/auth/logout")
        c.post("/api/auth/login", json={"username": "watcher", "password": GOOD})
        home = c.get("/api/home").json()
        assert list(home["products"]) == ["monitoring"]  # nothing about runs or objects
        assert [a["href"] for a in home["attention"]] == ["/monitoring/kubernetes/alerts"]
        c.post("/api/auth/logout")
        c.post("/api/auth/login", json={"username": "nobody", "password": GOOD})
        assert c.get("/api/home").status_code == 403  # no tab at all
        c.post("/api/auth/logout")
        assert c.get("/api/home").status_code == 401
