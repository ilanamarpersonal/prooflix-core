"""Runtime settings, read from environment variables."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .compute import check as check_compute

# products/ingestiq/server/prooflix/config.py -> the product root (products/ingestiq,
# or /app in the image) is two levels above the package.
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WORKSPACES = REPO_ROOT / "workspaces"
DEFAULT_CLIENT_DIST = REPO_ROOT / "client" / "dist"
# The enterprise portal (sign-in and the product tiles), a sibling product: products/portal.
DEFAULT_PORTAL_DIST = REPO_ROOT.parent / "portal" / "client" / "dist"
# InsightIQ (data insights), a sibling product served by this server: products/insightiq.
DEFAULT_INSIGHTIQ_DIST = REPO_ROOT.parent / "insightiq" / "client" / "dist"
# Settings & Management (System and Users), a sibling product served by this server: products/settings.
DEFAULT_SETTINGS_DIST = REPO_ROOT.parent / "settings" / "client" / "dist"
# Monitoring (Kubernetes CPU and memory), a sibling product served by this server: products/monitoring.
DEFAULT_MONITORING_DIST = REPO_ROOT.parent / "monitoring" / "client" / "dist"
PARAMETERS_FILE = "parameters.json"  # in PROOFLIX_HOME: values edited in the System tab


def load_saved_parameters(home: Path | None) -> dict[str, str]:
    """Parameter values edited in the web client ({"PROOFLIX_MAX_DEPTH": "4", ...})."""
    if home is None:
        return {}
    try:
        data = json.loads((home / PARAMETERS_FILE).read_text())
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(data, dict) else {}


def save_parameters(home: Path, values: dict[str, str]) -> None:
    home.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=home, prefix=f".{PARAMETERS_FILE}.")
    with os.fdopen(fd, "w") as f:
        json.dump(dict(sorted(values.items())), f, indent=2)
    os.replace(tmp, home / PARAMETERS_FILE)


@dataclass(frozen=True)
class Settings:
    """Server settings.

    Environment variables:
      PROOFLIX_WORKSPACES  folder of workspaces: each sub-folder with ``pipelines/``
                           is a workspace (default <repo>/workspaces)
      PROOFLIX_WORKSPACE   default workspace (default: the first one in PROOFLIX_WORKSPACES)
      PROOFLIX_MAX_DEPTH   maximum sub-pipeline nesting depth (default 10)
      PROOFLIX_CORS        comma-separated allowed browser origins
      PROOFLIX_CATALOG     folder holding catalog schemas that are not part of a
                           project (default: a "catalog" folder next to the workspaces folder)
      PROOFLIX_SCHEDULER   "0" turns off running pipelines on their schedules (default on)
      PROOFLIX_MCP         "on" serves the MCP server over the Object API at /mcp, for AI apps
                           outside Prooflix with personal tokens (default off)
      PROOFLIX_AUTH        "0" turns off users and the login page (default on): with it on,
                           every API call needs a signed-in user and users see only
                           their tabs (see auth.py). Environment variable only
      PROOFLIX_HOME        folder for server-wide state: the list of workspaces and
                           which one is active (default ~/.prooflix)
      PROOFLIX_SOURCE_DATA default source data folder (the raw files pipelines read)
                           for every workspace: its source/ links there
      PROOFLIX_EXTERNAL_FOLDERS  data loaded from a folder must be read from, and written to, folders
                           outside the project tree (default: on, off in Kubernetes, where the
                           folders are volumes). Environment variable only
      PROOFLIX_START_DATE  where data processing starts when the system is initialized:
                           a pipeline with no checkpoint yet processes data from this
                           date on (ISO 8601 date or time, UTC; default: all data).
                           Pipelines read it as ctx.start_date, ${system.start_date}
                           or the PROOFLIX_START_DATE variable of shell tasks
      PROOFLIX_DATABASE_URL      PostgreSQL for InsightIQ's object model (versions of
                                 published types, actions' edits, the audit log), e.g.
                                 postgresql://localhost:5432/prooflix; unset: actions and
                                 the audit log are off (sqlite:///path is for tests)
      PROOFLIX_DATABASE_USER     its user
      PROOFLIX_DATABASE_PASSWORD its password
      PROOFLIX_SEARCH_URL        OpenSearch for the object model's fast search, e.g.
                                 http://localhost:9200; unset: search reads the lake
      PROOFLIX_SEARCH_USER       its user (when its security is on)
      PROOFLIX_SEARCH_PASSWORD   its password
      PROOFLIX_PROMETHEUS_URL      Prometheus Monitoring reads Kubernetes CPU and memory from (with
                                   kube-state-metrics, cAdvisor and node-exporter), e.g.
                                   http://prometheus.monitoring:9090; unset: metrics-server
      PROOFLIX_PROMETHEUS_USER     its user, for basic sign-in
      PROOFLIX_PROMETHEUS_PASSWORD its password
      PROOFLIX_PROMETHEUS_TOKEN    a bearer token instead of a user and password
      PROOFLIX_COMPUTE           where Python tasks run: "local", in this server (default), or
                                 "kubernetes", each run in a worker pod with its own Spark
                                 (compute.py). It and the next three: environment variables only
      PROOFLIX_COMPUTE_NAMESPACE the namespace workers are created in
      PROOFLIX_COMPUTE_IMAGE     the image of workers and Spark executors (prooflix-spark)
      PROOFLIX_COMPUTE_CONFIG    a JSON file with the compute profiles and the workers' volumes
      PROOFLIX_MAX_WORKERS       runs with a worker at the same time (default 1: raise it once
                                 the shared folder passed "prooflix storage-check")
      PROOFLIX_DATA_LAKE   default data lake folder (what pipelines build: bronze,
                           gold, checkpoints) for every workspace: its data/ links there
                           (default for both: the workspace's own folder; a workspace
                           can choose its own, see linked_folders.py)

    A value edited in the System tab is saved to ``PROOFLIX_HOME/parameters.json``
    and wins over the environment variable from the next start on.

    ``workspace`` is the default workspace; ``None`` means the first one in
    ``workspaces_root``. The one the server uses is the active workspace chosen
    in the web client, when it still exists (see ``workspaces.py``).
    """

    workspace: Path | None = None
    workspaces_root: Path | None = None  # None: no folder of workspaces (tests)
    max_depth: int = 10
    scheduler: bool = True  # run pipelines on their cron schedules
    mcp: bool = False  # the MCP server over the Object API (PROOFLIX_MCP; off until an admin turns it on)
    auth: bool = False  # users and sign-in (PROOFLIX_AUTH; on unless set to 0 for the server)
    cors_origins: tuple[str, ...] = field(
        default=("http://localhost:5173", "http://127.0.0.1:5173")
    )
    client_dist: Path = DEFAULT_CLIENT_DIST  # IngestIQ's client, served under /ingestiq/
    portal_dist: Path = DEFAULT_PORTAL_DIST  # the portal's client, served at /
    insightiq_dist: Path = DEFAULT_INSIGHTIQ_DIST  # InsightIQ's client, served under /insightiq/
    settings_dist: Path = DEFAULT_SETTINGS_DIST  # Settings & Management's client, under /settings/
    monitoring_dist: Path = DEFAULT_MONITORING_DIST  # Monitoring's client, under /monitoring/
    catalog: Path | None = None  # None: <workspace>/../catalog
    home: Path | None = None  # None: the workspace list is kept in memory only
    source_data: Path | None = None  # None: each workspace's own source/ folder
    data_lake: Path | None = None  # None: each workspace's own data/ folder
    external_folders: bool = False  # loads from a folder stay out of the project tree (on for a local server)
    start_date: str | None = None  # ISO 8601 time (UTC); None: process all data
    database_url: str | None = None  # PostgreSQL of the object model; None: actions and audit are off
    database_user: str = ""
    database_password: str = ""
    search_url: str | None = None  # OpenSearch of the object model's fast search; None: search reads the lake
    search_user: str = ""
    search_password: str = ""
    prometheus_url: str | None = None  # Monitoring's Prometheus; None: metrics-server
    prometheus_user: str = ""
    prometheus_password: str = ""
    prometheus_token: str = ""
    compute: str = "local"  # "kubernetes": python tasks run in worker pods
    compute_namespace: str | None = None
    compute_image: str | None = None
    compute_config: Path | None = None
    max_workers: int = 1
    # the values from PROOFLIX_HOME/parameters.json this server started with
    saved_parameters: dict[str, str] = field(default_factory=dict, compare=False)

    @property
    def folder_defaults(self) -> dict:
        """Server defaults for the linked folders (see linked_folders.py)."""
        return {"source_data": self.source_data, "data_lake": self.data_lake}

    @property
    def project_folders(self) -> tuple[Path, ...]:
        """The folders holding workspaces: no data loaded from a folder in them (``external_folders``)."""
        copies = self.home / "workspaces" if self.home is not None else None
        return tuple(p for p in (self.workspace, self.workspaces_root, copies) if p is not None)

    @property
    def workspaces_file(self) -> Path | None:
        return self.home / "workspaces.json" if self.home is not None else None

    @property
    def catalog_dir(self) -> Path:
        if self.catalog is not None:
            return self.catalog
        if self.workspaces_root is not None:
            return self.workspaces_root.parent / "catalog"
        return self._workspace.parent / "catalog"

    @property
    def _workspace(self) -> Path:
        if self.workspace is None:
            raise RuntimeError("No workspace chosen yet (see WorkspaceRegistry)")
        return self.workspace

    @property
    def pipelines_dir(self) -> Path:
        return self._workspace / "pipelines"

    @property
    def state_dir(self) -> Path:
        return self._workspace / ".prooflix"

    @property
    def runs_dir(self) -> Path:
        return self.state_dir / "runs"

    @classmethod
    def from_env(cls) -> "Settings":
        home = Path(os.environ.get("PROOFLIX_HOME") or "~/.prooflix").expanduser().resolve()
        saved = load_saved_parameters(home)
        # a value saved in the System tab wins over the environment variable
        env = {**os.environ, **saved}
        kwargs: dict = {
            "home": home,
            "saved_parameters": saved,
            "workspaces_root": Path(env.get("PROOFLIX_WORKSPACES") or DEFAULT_WORKSPACES)
            .expanduser()
            .resolve(),
        }
        if ws := env.get("PROOFLIX_WORKSPACE"):
            kwargs["workspace"] = Path(ws).expanduser().resolve()
        if catalog := env.get("PROOFLIX_CATALOG"):
            kwargs["catalog"] = Path(catalog).expanduser().resolve()
        # read from the environment only: the System tab can't turn sign-in off
        kwargs["auth"] = parse_flag(os.environ.get("PROOFLIX_AUTH", "1"))
        if (sched := env.get("PROOFLIX_SCHEDULER")) is not None:
            kwargs["scheduler"] = parse_flag(sched)
        if (mcp := env.get("PROOFLIX_MCP")) is not None:
            kwargs["mcp"] = parse_flag(mcp)
        if depth := env.get("PROOFLIX_MAX_DEPTH"):
            kwargs["max_depth"] = int(depth)
        if source := env.get("PROOFLIX_SOURCE_DATA"):
            kwargs["source_data"] = Path(source).expanduser().resolve()
        if lake := env.get("PROOFLIX_DATA_LAKE"):
            kwargs["data_lake"] = Path(lake).expanduser().resolve()
        # a local server's rule for its own disk; in Kubernetes the folders are volumes
        kwargs["external_folders"] = parse_flag(
            os.environ.get("PROOFLIX_EXTERNAL_FOLDERS") or ("0" if os.environ.get("KUBERNETES_SERVICE_HOST") else "1"))
        if db := env.get("PROOFLIX_DATABASE_URL"):
            kwargs["database_url"] = db.strip()
        if db_user := env.get("PROOFLIX_DATABASE_USER"):
            kwargs["database_user"] = db_user
        if db_password := env.get("PROOFLIX_DATABASE_PASSWORD"):
            kwargs["database_password"] = db_password
        if search := env.get("PROOFLIX_SEARCH_URL"):
            kwargs["search_url"] = search.strip().rstrip("/")
        if search_user := env.get("PROOFLIX_SEARCH_USER"):
            kwargs["search_user"] = search_user
        if search_password := env.get("PROOFLIX_SEARCH_PASSWORD"):
            kwargs["search_password"] = search_password
        if prom := env.get("PROOFLIX_PROMETHEUS_URL"):
            kwargs["prometheus_url"] = prom.strip().rstrip("/")
        for key in ("user", "password", "token"):
            if value := env.get(f"PROOFLIX_PROMETHEUS_{key.upper()}"):
                kwargs[f"prometheus_{key}"] = value
        # where code runs is the deployment's choice: read from the environment only
        kwargs["compute"] = (os.environ.get("PROOFLIX_COMPUTE") or "local").strip().lower()
        kwargs["compute_namespace"] = os.environ.get("PROOFLIX_COMPUTE_NAMESPACE") or None
        kwargs["compute_image"] = os.environ.get("PROOFLIX_COMPUTE_IMAGE") or None
        if compute_config := os.environ.get("PROOFLIX_COMPUTE_CONFIG"):
            kwargs["compute_config"] = Path(compute_config)
        if workers := env.get("PROOFLIX_MAX_WORKERS"):
            kwargs["max_workers"] = parse_workers(workers)
        check_compute(kwargs["compute"], kwargs["compute_namespace"], kwargs["compute_image"],
                      kwargs.get("compute_config"), kwargs.get("data_lake"))
        if start := env.get("PROOFLIX_START_DATE"):
            kwargs["start_date"] = parse_start_date(start)
        if cors := env.get("PROOFLIX_CORS"):
            kwargs["cors_origins"] = tuple(o.strip() for o in cors.split(",") if o.strip())
        return cls(**kwargs)


def parse_start_date(value: str) -> str:
    """An ISO 8601 date ("2026-01-01") or time, as a UTC time ("2026-01-01T00:00:00+00:00")."""
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("must be a date like 2026-01-01 or a time like 2026-01-01T08:00:00") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def parse_workers(value: str) -> int:
    try:
        n = int(value)
    except ValueError:
        raise ValueError("must be a whole number") from None
    if not 1 <= n <= 1000:
        raise ValueError("must be between 1 and 1000")
    return n


def parse_flag(value: str) -> bool:
    return value.strip().lower() not in ("0", "false", "no", "off")
