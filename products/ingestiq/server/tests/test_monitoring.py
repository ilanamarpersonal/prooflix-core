"""Monitoring: Kubernetes quantities and credentials, the sources, stored history, limits and alerts, the API."""

from __future__ import annotations

import base64
import io
import json
import stat
import urllib.error
import urllib.parse
import time
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from prooflix import kube
from prooflix.alerts import _title
from prooflix.config import Settings
from prooflix.main import create_app
from prooflix.monitoring import Monitor, MonitoringFileError, MonitoringStore, check_limit
from prooflix.monitoring_history import ROLLUP, MemoryHistory, SqlHistory
from prooflix.monitoring_sources import PrometheusSource, SourceError, read_cluster
from prooflix.ontology_store import OntologyStore

GOOD = "Secret123"
GI = 2**30


# ------------------------------------------------------------ a fake cluster
class FakeCluster:
    """Answers the four GETs the monitor makes; usage can be changed between polls."""

    def __init__(self):
        self.node_cpu, self.node_mem = "500m", "2Gi"
        self.web_mem = "300Mi"
        self.fail: Exception | None = None

    def describe(self) -> dict:
        return {"source": "kubeconfig", "server": "https://k8s.test:6443", "context": "test"}

    def get(self, path: str) -> dict:
        if self.fail is not None:
            raise self.fail
        if path == "/apis/metrics.k8s.io/v1beta1/nodes":
            return {"items": [{"metadata": {"name": "node-a"}, "usage": {"cpu": self.node_cpu, "memory": self.node_mem}}]}
        if path == "/apis/metrics.k8s.io/v1beta1/pods":
            return {"items": [
                {"metadata": {"namespace": "shop", "name": "web-1"},
                 "containers": [{"usage": {"cpu": "100m", "memory": self.web_mem}},
                                {"usage": {"cpu": "50000000n", "memory": "100Mi"}}]},
                {"metadata": {"namespace": "shop", "name": "worker-1"},
                 "containers": [{"usage": {"cpu": "1", "memory": "1Gi"}}]},
            ]}
        if path == "/api/v1/nodes":
            return {"items": [{"metadata": {"name": "node-a"}, "status": {"allocatable": {"cpu": "4", "memory": "8Gi"}}}]}
        if path.startswith("/api/v1/pods"):
            return {"items": [
                {"metadata": {"namespace": "shop", "name": "web-1"}, "spec": {"nodeName": "node-a", "containers": [
                    {"resources": {"limits": {"cpu": "500m", "memory": "512Mi"}}},
                    {"resources": {"limits": {"cpu": "500m", "memory": "512Mi"}, "requests": {"cpu": "1"}},
                     "env": [{"name": "PASSWORD", "value": "hunter2"}]},
                ]}},
                {"metadata": {"namespace": "shop", "name": "worker-1"}, "spec": {"nodeName": "node-a", "containers": [
                    {"resources": {"limits": {"memory": "2Gi"}}},  # no CPU limit
                ]}},
            ]}
        raise AssertionError(path)


class Clock:
    def __init__(self):
        self.now = 1_700_000_000.0

    def __call__(self) -> float:
        return self.now

    def tick(self, seconds: float = 30) -> None:
        self.now += seconds


def limit(**kw) -> dict:
    return check_limit({"name": "High", "resource": "memory", "scope": "node", "threshold": 50, **kw}, set())


# ------------------------------------------------------------ quantities and credentials
@pytest.mark.parametrize(("q", "cores"), [("250m", 0.25), ("2", 2.0), ("123456789n", 0.123456789), ("10u", 1e-5),
                                          (1, 1.0), ("1.5", 1.5)])
def test_cpu_quantities(q, cores):
    assert kube.parse_cpu(q) == pytest.approx(cores)


@pytest.mark.parametrize(("q", "size"), [("128Mi", 128 * 2**20), ("1Gi", GI), ("1G", 10**9), ("500k", 500_000),
                                         ("129e6", 129_000_000), ("1024", 1024)])
def test_memory_quantities(q, size):
    assert kube.parse_memory(q) == size


def test_bad_quantities():
    for parse, q in ((kube.parse_cpu, "1Gi"), (kube.parse_memory, "12m"), (kube.parse_cpu, ""), (kube.parse_memory, "x")):
        with pytest.raises(ValueError):
            parse(q)


def _kubeconfig(tmp_path: Path, user: dict, cluster: dict | None = None) -> Path:
    path = tmp_path / "config"
    path.write_text(yaml.safe_dump({
        "current-context": "dev",
        "contexts": [{"name": "dev", "context": {"cluster": "c", "user": "u"}}],
        "clusters": [{"name": "c", "cluster": cluster or {"server": "https://k8s.test:6443",
                                                           "insecure-skip-tls-verify": True}}],
        "users": [{"name": "u", "user": user}],
    }))
    return path


def test_kubeconfig_with_a_token(tmp_path: Path):
    client = kube.from_environment({"KUBECONFIG": str(_kubeconfig(tmp_path, {"token": "abc"}))})
    assert (client.source, client.context, client.server, client.token) == ("kubeconfig", "dev", "https://k8s.test:6443", "abc")
    assert "abc" not in str(client.describe())


def test_kubeconfig_problems_say_what_to_do(tmp_path: Path):
    with pytest.raises(kube.NotConfigured, match="No Kubernetes credentials"):
        kube.from_environment({"KUBECONFIG": str(tmp_path / "missing")})
    with pytest.raises(kube.NotConfigured, match="plugin"):
        kube.from_kubeconfig(_kubeconfig(tmp_path, {"exec": {"command": "aws"}}))
    with pytest.raises(kube.NotConfigured, match="base64"):
        kube.from_kubeconfig(_kubeconfig(tmp_path, {}, {"server": "https://x", "certificate-authority-data": "@@"}))
    bad = tmp_path / "bad"
    bad.write_text("current-context: nowhere\ncontexts: []\n")
    with pytest.raises(kube.NotConfigured, match="nowhere"):
        kube.from_kubeconfig(bad)


def test_client_certificate_data_is_loaded_and_not_left_on_disk(tmp_path: Path, monkeypatch):
    loaded = []
    monkeypatch.setattr(kube.ssl.SSLContext, "load_cert_chain",
                        lambda self, cert, key: loaded.append((Path(cert).read_bytes(), Path(key))))
    data = {"client-certificate-data": base64.b64encode(b"CERT").decode(),
            "client-key-data": base64.b64encode(b"KEY").decode()}
    kube.from_kubeconfig(_kubeconfig(tmp_path, data))
    assert loaded[0][0] == b"CERT" and not loaded[0][1].exists()


def test_in_cluster_service_account(tmp_path: Path):
    (tmp_path / "token").write_text("t1\n")
    client = kube.from_environment({"KUBERNETES_SERVICE_HOST": "10.0.0.1", "KUBERNETES_SERVICE_PORT": "443"},
                                   sa_dir=tmp_path)
    assert (client.source, client.server, client._bearer()) == ("in-cluster", "https://10.0.0.1:443", "t1")
    (tmp_path / "token").write_text("t2")  # rotated: read on every request
    assert client._bearer() == "t2"


# ------------------------------------------------------------ reading the cluster
def test_read_cluster_sums_containers_and_keeps_no_pod_spec():
    snap = read_cluster(FakeCluster(), 0)
    assert snap["nodes"] == [{"name": "node-a", "cpu": 0.5, "memory": 2 * GI, "cpu_capacity": 4.0, "memory_capacity": 8 * GI}]
    web, worker = snap["pods"]
    assert web["cpu"] == pytest.approx(0.15) and web["memory"] == 400 * 2**20
    assert (web["cpu_limit"], web["memory_limit"]) == (1.0, GI)
    assert (worker["cpu_limit"], worker["memory_limit"]) == (None, 2 * GI)
    assert snap["namespaces"][0]["pods"] == 2 and snap["namespaces"][0]["memory_capacity"] == 8 * GI
    assert "hunter2" not in str(snap) and "env" not in str(snap)


def test_limit_validation():
    assert limit(scope="pod", namespace="shop", target="web-*")["namespace"] == "shop"
    assert limit(namespace="shop")["namespace"] == "*"  # only pods have a namespace pattern
    assert limit()["sustained_minutes"] == 2
    assert limit(sustained_polls=3)["sustained_minutes"] == 2  # saved before minutes: 3 x 30 s, rounded up
    for bad in ({"threshold": 0}, {"threshold": 2000}, {"resource": "disk"}, {"scope": "cluster"}, {"target": "a b"},
                {"name": ""}, {"sustained_minutes": -1}, {"sustained_minutes": 61}, {"cooldown_seconds": -1},
                {"severity": "panic"}, {"threshold": "x"}):
        with pytest.raises(ValueError):
            limit(**bad)
    with pytest.raises(ValueError, match="Unknown channel"):
        check_limit({"name": "x", "threshold": 1, "channels": ["nope"]}, {"ops"})


# ------------------------------------------------------------ sampling and alerts
def _monitor(tmp_path: Path, cluster: FakeCluster, clock: Clock, **kw) -> tuple[Monitor, list]:
    m = Monitor(MonitoringStore(tmp_path), client_factory=lambda: cluster, clock=clock, **kw)
    return m, []


def test_a_sustained_crossing_alerts_once_then_resolves(tmp_path: Path):
    cluster, clock = FakeCluster(), Clock()
    m, sent = _monitor(tmp_path, cluster, clock)
    m.store.save_limit(None, {"name": "Node memory", "resource": "memory", "scope": "node", "threshold": 50,
                              "sustained_minutes": 1, "cooldown_seconds": 600}, set())
    notify = lambda ev, ch, note: sent.append((ev, ch, note))  # noqa: E731
    assert m.poll(notify)["state"] == "ok" and not sent  # 25%: below
    cluster.node_mem = "5Gi"  # 62.5%
    m.poll(notify)
    clock.tick()
    m.poll(notify)
    assert not sent and m.active()  # above for 30 s of the minute: a spike so far
    cluster.node_mem = "1Gi"
    clock.tick()
    m.poll(notify)
    assert not sent and not m.active()  # it was a spike: no alert, nothing to resolve
    cluster.node_mem = "5Gi"
    for _ in range(3):
        clock.tick()
        m.poll(notify)
    assert len(sent) == 1
    ev, channels, note = sent[0]
    assert ev["source"] == "monitoring" and ev["state"] == "firing" and channels == [] and note is None
    assert ev["line"] == "Memory of node node-a is 62.5% (limit 50%, above it for 1 min)"
    clock.tick()
    m.poll(notify)
    assert len(sent) == 1  # still above: no second alert
    cluster.node_mem = "1Gi"
    clock.tick()
    m.poll(notify)
    assert len(sent) == 1 and not m.active()  # back below: nothing recorded or sent
    # a sustained crossing within the cooldown is counted, then alerts once the cooldown is over
    cluster.node_mem = "5Gi"
    for _ in range(4):
        clock.tick()
        m.poll(notify)
    assert len(sent) == 1
    clock.tick(600)
    m.poll(notify)
    assert len(sent) == 2 and sent[1][0]["suppressed"] == 1


def test_pods_namespaces_and_absolute_limits(tmp_path: Path):
    cluster, clock = FakeCluster(), Clock()
    m, sent = _monitor(tmp_path, cluster, clock)
    notify = lambda ev, ch, note: sent.append(ev)  # noqa: E731
    for lim in (
        {"name": "web", "scope": "pod", "namespace": "shop", "target": "web-*", "threshold": 70, "channels": []},
        {"name": "cpu pods", "resource": "cpu", "scope": "pod", "threshold": 1},  # worker has no CPU limit: skipped
        {"name": "shop cpu", "resource": "cpu", "scope": "namespace", "target": "shop", "kind": "absolute",
         "threshold": 1.1},
        {"name": "off", "scope": "node", "threshold": 1, "enabled": False},
    ):
        m.store.save_limit(None, {"sustained_minutes": 0, **lim}, set())
    cluster.web_mem = "700Mi"  # (700 + 100) / 1024 = 78%
    m.poll(notify)
    assert sorted(e["rule"] for e in sent) == ["cpu pods", "shop cpu", "web"]
    cpu_pods = next(e for e in sent if e["rule"] == "cpu pods")
    assert cpu_pods["fields"]["target"] == "shop/web-1"  # 15% of 1 core; worker-1 has no CPU limit
    shop = next(e for e in sent if e["rule"] == "shop cpu")
    assert shop["fields"]["value"] == "1.15 CPU cores" and shop["fields"]["limit"] == "1.10 CPU cores"


def test_not_configured_and_errors(tmp_path: Path):
    def nothing():
        raise kube.NotConfigured("No Kubernetes credentials")

    m = Monitor(MonitoringStore(tmp_path), client_factory=nothing)
    s = m.poll()
    assert s["state"] == "not_configured" and "credentials" in s["message"] and m.current()["snapshot"] is None
    cluster = FakeCluster()
    m.metrics_server.client_factory = lambda: cluster
    s = m.poll()
    assert s["state"] == "ok" and s["source"] == "metrics-server (kubeconfig)"
    cluster.fail = kube.KubeError("The metrics API isn't available: install metrics-server in the cluster")
    s = m.poll()
    assert s["state"] == "error" and "metrics-server" in s["message"] and s["last_success"]
    assert m.current()["snapshot"] is not None  # the last good data stays, with the error shown


def test_limits_file_is_private_and_fails_closed(tmp_path: Path):
    store = MonitoringStore(tmp_path)
    store.save_limit(None, {"name": "x", "threshold": 80}, set())
    assert stat.S_IMODE((tmp_path / "monitoring.json").stat().st_mode) == 0o600
    (tmp_path / "monitoring.json").write_text("{broken")
    with pytest.raises(MonitoringFileError):
        store.limits()
    with pytest.raises(MonitoringFileError):
        store.save_limit(None, {"name": "y", "threshold": 80}, set())
    assert (tmp_path / "monitoring.json").read_text() == "{broken"  # never written over


# ------------------------------------------------------------ stored history
def test_memory_history_keeps_an_hour_and_gone_pods_drop_out():
    h = MemoryHistory(interval=30)
    t = 1_700_000_000.0
    for i in range(200):  # 100 minutes
        h.write(t + i * 30, {"cluster": (1.0, 10.0), **({"pod/a/b": (0.5, 5.0)} if i < 10 else {})})
    end = t + 199 * 30
    got = h.read(["cluster", "pod/a/b"], [], end - 3600, end)
    assert len(got["cluster"]) == 120 and "pod/a/b" not in got  # gone for more than the hour
    assert h.status() == {"store": "memory", "keep_seconds": 3600, "error": None}


def _sql(tmp_path: Path) -> SqlHistory:
    return SqlHistory(OntologyStore(f"sqlite:///{tmp_path / 'db.sqlite'}"))


def test_database_history_rolls_up_and_keeps_its_retention(tmp_path: Path):
    h = _sql(tmp_path)
    start = 1_700_000_000 // ROLLUP * ROLLUP
    for i in range(20):  # 10 minutes of samples, memory rising
        h.write(start + i * 30, {"cluster": (1.0, float(i)), "node/a": (0.5, 1.0)})
    h.maintain(start + 600)
    raw = h.read(["cluster"], [], start, start + 600)["cluster"]
    assert len(raw) == 20 and raw[0] == (float(start), 1.0, 0.0)
    with h.db.cursor() as cur:
        cur.execute("SELECT ts, cpu, memory, memory_max FROM prooflix_monitoring_sample "
                    "WHERE res = 300 AND series = 'cluster' ORDER BY ts")
        assert cur.fetchall() == [(start, 1.0, 4.5, 9.0), (start + 300, 1.0, 14.5, 19.0)]
    h.maintain(start + 650)  # nothing new finished: no duplicate rollups
    with h.db.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM prooflix_monitoring_sample WHERE res = 300")
        assert cur.fetchall()[0][0] == 4
    # the 7-day range reads the rollups; prefixes pick a kind
    week = h.read([], ["node/"], start + 600 - 7 * 86400, start + 600)
    assert list(week) == ["node/a"] and week["node/a"][0][2] == 1.0
    # a day later the raw samples are gone, the rollups stay; a week later those go too
    h.maintain(start + 86400 + 600)
    assert h.read(["cluster"], [], start, start + 600) == {}
    assert h.read(["cluster"], [], start, start + 2 * 86400)["cluster"][0][1] == 1.0  # from the rollups
    h.maintain(start + 8 * 86400)
    with h.db.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM prooflix_monitoring_sample")
        assert cur.fetchall()[0][0] == 0


def test_monitor_stores_samples_in_the_database_and_falls_back_to_memory(tmp_path: Path):
    cluster, clock = FakeCluster(), Clock()
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'db.sqlite'}")
    m, _ = _monitor(tmp_path, cluster, clock, settings=lambda: settings)
    for _ in range(3):
        m.poll()
        clock.tick()
    assert m.history_status()["store"] == "sqlite" and m.ranges() == ["1h", "6h", "24h", "7d"]
    assert len(m.history("1h", keys=["pod/shop/web-1"])["pod/shop/web-1"]) == 3
    assert len(m.history("6h", keys=["pod/shop/web-1"])["pod/shop/web-1"]) == 2  # 90-second buckets
    assert len(m.sql().read(["cluster"], [], clock.now - 3600, clock.now)["cluster"]) == 3
    # without a database: an hour in memory
    m.settings = lambda: Settings()
    assert m.history_status()["store"] == "memory" and m.ranges() == ["1h"]
    assert len(m.history("1h", prefixes=["namespace/"])["namespace/shop"]) == 3


# ------------------------------------------------------------ Prometheus
class FakePrometheus:
    """Answers /api/v1/query and /api/v1/query_range like Prometheus with kube-state-metrics."""

    def __init__(self, node_exporter: bool = True):
        self.node_exporter = node_exporter
        self.queries: list[str] = []
        self.headers: dict = {}
        self.error: Exception | None = None

    def vector(self, q: str) -> list:
        if q.startswith("sum by (node, resource)"):
            return [({"node": "n1", "resource": "cpu"}, 4), ({"node": "n1", "resource": "memory"}, 8 * GI)]
        if "node_cpu_seconds_total" in q:
            return [({"nodename": "n1"}, 1.0)] if self.node_exporter else []
        if "node_memory" in q:
            return [({"nodename": "n1"}, 4 * GI)] if self.node_exporter else []
        if "container_cpu_usage_seconds_total" in q and q.startswith("sum by (namespace)"):
            return [({"namespace": "shop"}, 0.75)]
        if "container_cpu_usage_seconds_total" in q:
            return [({"namespace": "shop", "pod": "web"}, 0.25), ({"namespace": "shop", "pod": "job"}, 0.5)]
        if "container_memory_working_set_bytes" in q and q.startswith("sum by (namespace)"):
            return [({"namespace": "shop"}, GI + 256 * 2**20)]
        if "container_memory_working_set_bytes" in q:
            return [({"namespace": "shop", "pod": "web"}, 256 * 2**20), ({"namespace": "shop", "pod": "job"}, GI)]
        if "kube_pod_container_info" in q:
            return [({"namespace": "shop", "pod": "web"}, 2), ({"namespace": "shop", "pod": "job"}, 1)]
        if q.startswith("count by (namespace, pod, resource)"):  # containers with a limit
            return [({"namespace": "shop", "pod": "web", "resource": "memory"}, 2),
                    ({"namespace": "shop", "pod": "web", "resource": "cpu"}, 1)]
        if q.startswith("sum by (namespace, pod, resource)"):
            return [({"namespace": "shop", "pod": "web", "resource": "memory"}, 512 * 2**20),
                    ({"namespace": "shop", "pod": "web", "resource": "cpu"}, 1)]
        if "kube_pod_info" in q:
            return [({"namespace": "shop", "pod": "web", "node": "n1"}, 1), ({"namespace": "shop", "pod": "job", "node": "n1"}, 1)]
        raise AssertionError(q)

    def __call__(self, req, timeout=None):
        if self.error is not None:
            raise self.error
        self.headers = dict(req.headers)
        url = urllib.parse.urlparse(req.full_url)
        params = dict(urllib.parse.parse_qsl(url.query))
        self.queries.append(params["query"])
        if url.path == "/api/v1/query":
            result = [{"metric": m, "value": [float(params["time"]), str(v)]} for m, v in self.vector(params["query"])]
            data = {"resultType": "vector", "result": result}
        else:
            start, step = float(params["start"]), int(params["step"])
            result = [{"metric": m, "values": [[start + i * step, str(v)] for i in range(3)]}
                      for m, v in self.vector(params["query"])]
            data = {"resultType": "matrix", "result": result}
        return io.BytesIO(json.dumps({"status": "success", "data": data}).encode())


def test_prometheus_snapshot_limits_and_sign_in():
    fake = FakePrometheus()
    snap = PrometheusSource("http://prom:9090", user="u", password="p", opener=fake).read(1_700_000_000)
    assert fake.headers["Authorization"] == "Basic " + base64.b64encode(b"u:p").decode()
    assert snap["nodes"] == [{"name": "n1", "cpu": 1.0, "memory": 4 * GI, "cpu_capacity": 4, "memory_capacity": 8 * GI}]
    web, job = sorted(snap["pods"], key=lambda p: p["name"], reverse=True)
    # web: both containers have a memory limit, only one a CPU limit; job: none
    assert (web["memory_limit"], web["cpu_limit"], web["node"]) == (512 * 2**20, None, "n1")
    assert (job["memory_limit"], job["cpu_limit"]) == (None, None)
    assert snap["namespaces"][0]["pods"] == 2 and snap["cluster"]["cpu"] == 1.0
    PrometheusSource("http://prom:9090", token="t0k", opener=fake).read(0)
    assert fake.headers["Authorization"] == "Bearer t0k"


def test_prometheus_without_node_exporter_sums_pods_per_node():
    snap = PrometheusSource("http://prom:9090", opener=FakePrometheus(node_exporter=False)).read(0)
    assert snap["nodes"][0]["cpu"] == 0.75 and snap["nodes"][0]["memory"] == GI + 256 * 2**20


def test_prometheus_errors_are_clear_and_hide_secrets():
    fake = FakePrometheus()
    src = PrometheusSource("http://prom:9090", password="hunter2", user="u", opener=fake)
    fake.error = urllib.error.HTTPError("http://prom:9090", 401, "Unauthorized", {}, io.BytesIO(b""))
    with pytest.raises(SourceError, match="PROOFLIX_PROMETHEUS_USER") as e:
        src.read(0)
    assert "hunter2" not in str(e.value)
    fake.error = urllib.error.URLError("Connection refused")
    with pytest.raises(SourceError, match="Can't reach Prometheus"):
        src.read(0)
    fake.error = None
    fake.vector = lambda q: []
    with pytest.raises(SourceError, match="kube-state-metrics"):
        src.read(0)


def test_prometheus_history_for_charts_and_label_escaping(tmp_path: Path):
    fake = FakePrometheus()
    clock = Clock()
    settings = Settings(prometheus_url="http://prom:9090")
    m = Monitor(MonitoringStore(tmp_path), settings=lambda: settings, clock=clock)
    m.source_override = PrometheusSource("http://prom:9090", opener=fake)
    assert m.poll()["source"] == "prometheus"
    assert m.ranges() == ["1h", "6h", "24h", "7d"]  # Prometheus keeps the history
    series = m.history("24h", keys=["cluster"], prefixes=["node/", "namespace/"])
    assert len(series["cluster"]) == 3 and series["node/n1"][0]["memory"] == 4 * GI
    assert series["namespace/shop"][0]["cpu"] == 0.75
    m.history("1h", keys=['pod/sh"op/w\\eb'])
    assert 'namespace="sh\\"op",pod="w\\\\eb"' in fake.queries[-1]
    # Prometheus down: the stored samples answer instead
    fake.error = urllib.error.URLError("down")
    assert len(m.history("1h", keys=["cluster"])["cluster"]) == 1


# ------------------------------------------------------------ the API
@pytest.fixture
def client(tmp_path: Path):
    ws = tmp_path / "ws"
    (ws / "pipelines").mkdir(parents=True)
    settings = Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "catalog")
    with TestClient(create_app(settings)) as c:
        cluster = FakeCluster()
        c.app.state.monitor.metrics_server.client_factory = lambda: cluster
        c.cluster = cluster
        yield c


def test_api_usage_limits_and_alerts(client, monkeypatch):
    c = client
    assert c.get("/api/monitoring/status").json()["state"] == "starting"
    sent = []
    monkeypatch.setattr(c.app.state.alerts, "sender", lambda ch, ev: sent.append((ch["name"], ev)))
    c.put("/api/notifications/channels/ops", json={"kind": "webhook", "name": "Ops", "config": {"url": "https://example.com/h"}})
    channels = c.get("/api/monitoring/channels").json()
    assert channels == [{"id": "ops", "name": "Ops", "kind": "webhook"}]  # never the URL
    body = {"name": "Node memory", "resource": "memory", "scope": "node", "threshold": 20, "sustained_minutes": 0,
            "channels": ["ops"]}
    r = c.post("/api/monitoring/limits", json=body)
    assert r.status_code == 201
    lid = r.json()["id"]
    assert c.post("/api/monitoring/limits", json={**body, "channels": ["nope"]}).status_code == 422
    assert c.post("/api/monitoring/limits", json={**body, "threshold": -1}).status_code == 422
    assert c.put("/api/monitoring/limits/nope", json=body).status_code == 404
    assert c.post("/api/monitoring/poll").json()["state"] == "ok"
    usage = c.get("/api/monitoring/usage").json()
    assert usage["snapshot"]["nodes"][0]["name"] == "node-a" and usage["interval_seconds"] == 30
    assert usage["history"]["store"] == "memory" and usage["ranges"] == ["1h"] and usage["range"] == "1h"
    assert len(usage["series"]["cluster"]) == 1 and "shop" in usage["series"]["namespaces"]
    assert c.get("/api/monitoring/usage", params={"range": "7d"}).status_code == 422  # an hour in memory
    assert c.get("/api/monitoring/usage", params={"range": "2y"}).status_code == 422
    assert len(c.get("/api/monitoring/history", params={"key": "pod/shop/web-1"}).json()["points"]) == 1
    assert c.get("/api/monitoring/history", params={"key": "../etc"}).status_code == 422
    limits = c.get("/api/monitoring/limits").json()
    assert limits[0]["active"][0]["target"] == "node-a" and limits[0]["active"][0]["firing"]
    alerts = c.get("/api/monitoring/alerts").json()
    assert alerts[0]["rule"] == "Node memory" and alerts[0]["deliveries"]["ops"]["kind"] == "webhook"
    # the Alerts tab shows it too, and the channel got it
    assert c.get("/api/alerts/history").json()[0]["source"] == "monitoring"
    for _ in range(50):
        if sent:
            break
        time.sleep(0.05)
    assert sent[0][0] == "Ops" and _title(sent[0][1]) == "[WARNING] Prooflix Kubernetes alert: Node memory"
    # dismissing marks it seen and keeps it, once; other kinds of alert can't be dismissed here
    aid = alerts[0]["id"]
    assert c.post("/api/monitoring/alerts/dismiss", json={"ids": [aid]}).json() == {"dismissed": 1}
    assert c.post("/api/monitoring/alerts/dismiss", json={"ids": [aid]}).json() == {"dismissed": 0}
    gone = c.get("/api/monitoring/alerts").json()[0]
    assert gone["id"] == aid and gone["dismissed"]["at"] and gone["dismissed"]["by"] is None  # users are off
    c.app.state.alert_store.add_history({"id": "other", "source": "pipelines", "line": "x"})
    assert c.post("/api/monitoring/alerts/dismiss", json={"ids": ["other"]}).status_code == 404
    assert c.post("/api/monitoring/alerts/dismiss", json={"ids": None}).json() == {"dismissed": 0}
    assert "dismissed" not in c.get("/api/alerts/history").json()[0]  # the pipelines alert is untouched
    assert c.put(f"/api/monitoring/limits/{lid}", json={**body, "enabled": False}).json()["enabled"] is False
    assert c.delete(f"/api/monitoring/limits/{lid}").status_code == 204
    assert c.delete(f"/api/monitoring/limits/{lid}").status_code == 404


def test_prometheus_settings_in_the_system_tab(client):
    rows = {p["name"]: p for p in client.get("/api/system/parameters").json()}
    assert rows["PROOFLIX_PROMETHEUS_URL"]["default"] == "not set: metrics-server"
    assert rows["PROOFLIX_PROMETHEUS_PASSWORD"]["kind"] == "secret" and rows["PROOFLIX_PROMETHEUS_TOKEN"]["kind"] == "secret"
    r = client.put("/api/system/parameters/PROOFLIX_PROMETHEUS_URL", json={"value": "prom:9090"})
    assert r.status_code == 422


def test_monitoring_follows_the_tab(tmp_path: Path):
    ws = tmp_path / "ws"
    (ws / "pipelines").mkdir(parents=True)
    settings = Settings(workspace=ws, home=tmp_path / "home", scheduler=False, catalog=tmp_path / "c", auth=True)
    with TestClient(create_app(settings)) as c:
        assert c.get("/api/monitoring/status").status_code == 401
        c.post("/api/auth/setup", json={"username": "boss", "password": GOOD})
        c.post("/api/users", json={"username": "viewer", "password": GOOD, "tabs": ["alerts"]})
        c.post("/api/users", json={"username": "ops", "password": GOOD, "tabs": ["monitoring"]})
        c.post("/api/auth/logout")
        c.post("/api/auth/login", json={"username": "viewer", "password": GOOD})
        assert c.get("/api/monitoring/usage").status_code == 403
        assert c.post("/api/monitoring/limits", json={"name": "x", "threshold": 80}).status_code == 403
        c.post("/api/auth/logout")
        me = c.post("/api/auth/login", json={"username": "ops", "password": GOOD}).json()["user"]
        assert me["visible_products"] == ["monitoring"]
        assert c.post("/api/monitoring/limits", json={"name": "x", "threshold": 80}).status_code == 201
        assert c.get("/api/alerts/channels").status_code == 403  # channel settings stay the Alerts tab's
        assert c.get("/api/system/parameters").status_code == 403  # Prometheus settings stay the System tab's


def test_monitoring_under_its_path(tmp_path: Path):
    dist = tmp_path / "monitoring-dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>monitoring</html>")
    ws = tmp_path / "ws"
    (ws / "pipelines").mkdir(parents=True)
    settings = Settings(workspace=ws, scheduler=False, catalog=tmp_path / "c", monitoring_dist=dist,
                        client_dist=tmp_path / "none", portal_dist=tmp_path / "none")
    with TestClient(create_app(settings)) as c:
        assert "monitoring" in c.get("/monitoring/pods").text
        r = c.get("/monitoring", follow_redirects=False)
        assert r.status_code == 308 and r.headers["location"] == "/monitoring/"
