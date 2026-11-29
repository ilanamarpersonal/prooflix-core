"""Where Monitoring reads CPU and memory: one small interface, two sources.

- **metrics-server** (the default): the Kubernetes metrics API through ``kube.py``. It keeps only
  the latest sample (it is built for autoscaling), so Prooflix samples it on its own schedule and
  keeps the history itself (``monitoring_history.py``).
- **Prometheus** (``PROOFLIX_PROMETHEUS_URL``): when the cluster has Prometheus with
  kube-state-metrics, cAdvisor (the kubelet's container metrics) and node-exporter. It keeps its
  own history, so charts read it from there (``range``); its current values are sampled like
  metrics-server's for the limits. Sign-in: none, basic (``_USER`` / ``_PASSWORD``) or a bearer
  token (``_TOKEN``).

A source's ``read`` returns a snapshot: ``cluster``, ``nodes``, ``namespaces`` and ``pods`` with
usage (CPU in cores, memory in bytes), node allocatable capacity and pod limits (``None`` when a
container of the pod has none). Errors are ``kube.NotConfigured`` or ``SourceError`` with a message
that is safe to show (never a password or token).
"""

from __future__ import annotations

import base64
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Protocol

from . import kube

TIMEOUT = 15  # seconds per Prometheus query
MAX_BODY = 64 * 1024 * 1024


class SourceError(kube.KubeError):
    """The source failed or refused; the message is safe to show."""


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


class MetricsSource(Protocol):
    kind: str  # "metrics-server" or "prometheus"

    def describe(self) -> dict: ...  # {"source", "server", "context"}

    def read(self, now: float) -> dict: ...  # a snapshot

    # Prometheus only (``has_history``): series of a kind, name -> [(ts, cpu, memory)]
    has_history: bool


# ------------------------------------------------------------ the snapshot
def build_snapshot(now: float, nodes: list[dict], pods: list[dict]) -> dict:
    """Namespaces and the cluster totals from nodes and pods, sorted."""
    namespaces: dict[str, dict] = {}
    for p in pods:
        agg = namespaces.setdefault(p["namespace"], {"name": p["namespace"], "cpu": 0.0, "memory": 0, "pods": 0})
        agg["cpu"] += p["cpu"]
        agg["memory"] += p["memory"]
        agg["pods"] += 1
    cpu_cap = sum(n["cpu_capacity"] or 0 for n in nodes) or None
    mem_cap = sum(n["memory_capacity"] or 0 for n in nodes) or None
    cluster = {"cpu": sum(n["cpu"] for n in nodes), "memory": sum(n["memory"] for n in nodes),
               "cpu_capacity": cpu_cap, "memory_capacity": mem_cap}
    for ns in namespaces.values():
        ns["cpu_capacity"], ns["memory_capacity"] = cpu_cap, mem_cap
    return {
        "at": _iso(now),
        "cluster": cluster,
        "nodes": sorted(nodes, key=lambda n: n["name"]),
        "namespaces": sorted(namespaces.values(), key=lambda n: n["name"]),
        "pods": sorted(pods, key=lambda p: (p["namespace"], p["name"])),
    }


# ------------------------------------------------------------ metrics-server
def read_cluster(client: kube.KubeClient, now: float) -> dict:
    """One snapshot from the metrics API and the core API. Raises kube.KubeError."""
    node_metrics = client.get("/apis/metrics.k8s.io/v1beta1/nodes").get("items") or []
    pod_metrics = client.get("/apis/metrics.k8s.io/v1beta1/pods").get("items") or []
    node_specs = client.get("/api/v1/nodes").get("items") or []
    # only the fields Prooflix needs; pod specs (env values included) are never kept or returned
    pod_specs = client.get("/api/v1/pods?fieldSelector=status.phase%3DRunning").get("items") or []

    capacity = {}
    for n in node_specs:
        alloc = (n.get("status") or {}).get("allocatable") or {}
        try:
            capacity[n["metadata"]["name"]] = (kube.parse_cpu(alloc.get("cpu", "0")),
                                               kube.parse_memory(alloc.get("memory", "0")))
        except (KeyError, ValueError):
            continue
    nodes = []
    for m in node_metrics:
        try:
            name, usage = m["metadata"]["name"], m.get("usage") or {}
            cpu, mem = kube.parse_cpu(usage.get("cpu", "0")), kube.parse_memory(usage.get("memory", "0"))
        except (KeyError, ValueError):
            continue
        cap = capacity.get(name, (0.0, 0))
        nodes.append({"name": name, "cpu": cpu, "memory": mem, "cpu_capacity": cap[0] or None,
                      "memory_capacity": cap[1] or None})

    specs = {}
    for p in pod_specs:
        meta, spec = p.get("metadata") or {}, p.get("spec") or {}
        cpu_limit, mem_limit = 0.0, 0
        for c in spec.get("containers") or []:
            limits = (c.get("resources") or {}).get("limits") or {}
            try:
                cpu_limit = None if cpu_limit is None or "cpu" not in limits else cpu_limit + kube.parse_cpu(limits["cpu"])
                mem_limit = (None if mem_limit is None or "memory" not in limits
                             else mem_limit + kube.parse_memory(limits["memory"]))
            except ValueError:
                cpu_limit = mem_limit = None
        specs[(meta.get("namespace"), meta.get("name"))] = (spec.get("nodeName"), cpu_limit or None, mem_limit or None)
    pods = []
    for m in pod_metrics:
        meta = m.get("metadata") or {}
        ns, name = meta.get("namespace"), meta.get("name")
        if not ns or not name:
            continue
        cpu = mem = 0
        try:
            for c in m.get("containers") or []:
                cpu += kube.parse_cpu((c.get("usage") or {}).get("cpu", "0"))
                mem += kube.parse_memory((c.get("usage") or {}).get("memory", "0"))
        except ValueError:
            continue
        node, cpu_limit, mem_limit = specs.get((ns, name), (None, None, None))
        pods.append({"namespace": ns, "name": name, "node": node, "cpu": cpu, "memory": mem,
                     "cpu_limit": cpu_limit, "memory_limit": mem_limit})
    return build_snapshot(now, nodes, pods)


class MetricsServerSource:
    """The Kubernetes metrics API, with in-cluster credentials or the local kubeconfig."""

    kind = "metrics-server"
    has_history = False

    def __init__(self, client_factory=kube.from_environment):
        self.client_factory = client_factory
        self._client: kube.KubeClient | None = None

    def describe(self) -> dict:
        info = self._client.describe() if self._client is not None else {"source": None, "server": None, "context": None}
        return {**info, "source": info["source"] and f"metrics-server ({info['source']})"}

    def read(self, now: float) -> dict:
        try:
            if self._client is None:
                self._client = self.client_factory()
            return read_cluster(self._client, now)
        except kube.NotConfigured:
            self._client = None
            raise
        except kube.KubeError:
            self._client = None  # built again next time: the kubeconfig may have changed
            raise


# ------------------------------------------------------------ Prometheus
_IDLE = 'mode!~"idle|iowait|steal"'
NODE_CPU = f"sum by (nodename) (rate(node_cpu_seconds_total{{{_IDLE}}}[5m]) * on (instance) group_left (nodename) node_uname_info)"
NODE_MEM = ("sum by (nodename) ((node_memory_MemTotal_bytes - node_memory_MemAvailable_bytes)"
            " * on (instance) group_left (nodename) node_uname_info)")
CAPACITY = 'sum by (node, resource) (kube_node_status_allocatable{resource=~"cpu|memory"})'
CONTAINERS = "count by (namespace, pod) (kube_pod_container_info)"
LIMITED = 'count by (namespace, pod, resource) (kube_pod_container_resource_limits{resource=~"cpu|memory"})'
LIMITS = 'sum by (namespace, pod, resource) (kube_pod_container_resource_limits{resource=~"cpu|memory"})'
POD_NODE = "max by (namespace, pod, node) (kube_pod_info)"


def _label(value: str) -> str:
    """A PromQL string literal."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def pod_cpu(selector: str = "", by: str = "namespace, pod") -> str:
    return f'sum by ({by}) (rate(container_cpu_usage_seconds_total{{container!="",container!="POD"{selector}}}[5m]))'


def pod_memory(selector: str = "", by: str = "namespace, pod") -> str:
    return f'sum by ({by}) (container_memory_working_set_bytes{{container!="",container!="POD"{selector}}})'


class PrometheusSource:
    """Prometheus with kube-state-metrics, cAdvisor and node-exporter."""

    kind = "prometheus"
    has_history = True

    def __init__(self, url: str, user: str = "", password: str = "", token: str = "", opener=None):
        self.url = url.rstrip("/")
        self._headers = {"Accept": "application/json", "User-Agent": "prooflix-monitoring"}
        if token:
            self._headers["Authorization"] = f"Bearer {token}"
        elif user:
            self._headers["Authorization"] = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
        self._open = opener or urllib.request.urlopen

    def describe(self) -> dict:
        return {"source": "prometheus", "server": self.url, "context": None}

    def _api(self, path: str, params: dict) -> dict:
        req = urllib.request.Request(f"{self.url}{path}?{urllib.parse.urlencode(params)}", headers=self._headers)
        try:
            with self._open(req, timeout=TIMEOUT) as res:
                body = json.loads(res.read(MAX_BODY))
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise SourceError(f"Prometheus refused Prooflix (HTTP {e.code}): check PROOFLIX_PROMETHEUS_USER and "
                                  "_PASSWORD, or _TOKEN, in the System tab") from None
            try:
                detail = json.loads(e.read(65536)).get("error") or e.reason
            except (OSError, ValueError):
                detail = e.reason
            raise SourceError(f"Prometheus answered HTTP {e.code}: {str(detail)[:300]}") from None
        except urllib.error.URLError as e:
            raise SourceError(f"Can't reach Prometheus at {self.url}: {e.reason}") from None
        except (OSError, ValueError) as e:
            raise SourceError(f"Prometheus at {self.url} failed: {e}") from None
        if body.get("status") != "success":
            raise SourceError(f"Prometheus answered: {str(body.get('error') or body)[:300]}")
        return body.get("data") or {}

    def vector(self, query: str, now: float) -> list[tuple[dict, float]]:
        data = self._api("/api/v1/query", {"query": query, "time": f"{now:.3f}"})
        out = []
        for item in data.get("result") or []:
            try:
                out.append((item.get("metric") or {}, float(item["value"][1])))
            except (KeyError, IndexError, TypeError, ValueError):
                continue
        return out

    def matrix(self, query: str, start: float, end: float, step: int) -> list[tuple[dict, list[tuple[float, float]]]]:
        data = self._api("/api/v1/query_range", {"query": query, "start": f"{start:.0f}", "end": f"{end:.0f}",
                                                 "step": str(step)})
        out = []
        for item in data.get("result") or []:
            points = []
            for ts, v in item.get("values") or []:
                try:
                    points.append((float(ts), float(v)))
                except (TypeError, ValueError):
                    continue
            out.append((item.get("metric") or {}, points))
        return out

    def read(self, now: float) -> dict:
        q = lambda query: self.vector(query, now)  # noqa: E731
        capacity: dict[str, dict] = {}
        for m, v in q(CAPACITY):
            capacity.setdefault(m.get("node", ""), {})[m.get("resource")] = v
        node_cpu = {m.get("nodename", ""): v for m, v in q(NODE_CPU)}
        node_mem = {m.get("nodename", ""): v for m, v in q(NODE_MEM)}
        pod_cpu_v = {(m.get("namespace"), m.get("pod")): v for m, v in q(pod_cpu())}
        pod_mem_v = {(m.get("namespace"), m.get("pod")): v for m, v in q(pod_memory())}
        if not (capacity or node_cpu or pod_cpu_v or pod_mem_v):
            raise SourceError("Prometheus has no Kubernetes metrics: it needs kube-state-metrics, the kubelet's cAdvisor "
                              "metrics and node-exporter")
        containers = {(m.get("namespace"), m.get("pod")): v for m, v in q(CONTAINERS)}
        limited = {(m.get("namespace"), m.get("pod"), m.get("resource")): v for m, v in q(LIMITED)}
        limits = {(m.get("namespace"), m.get("pod"), m.get("resource")): v for m, v in q(LIMITS)}
        pod_node = {(m.get("namespace"), m.get("pod")): m.get("node") for m, _v in q(POD_NODE)}

        def limit(key: tuple, resource: str) -> float | None:
            # a pod has a limit only when every one of its containers has one
            n = containers.get(key)
            if not n or limited.get((*key, resource)) != n:
                return None
            return limits.get((*key, resource)) or None

        pods = []
        for key in sorted(set(pod_cpu_v) | set(pod_mem_v)):
            ns, name = key
            if not ns or not name:
                continue
            pods.append({"namespace": ns, "name": name, "node": pod_node.get(key), "cpu": pod_cpu_v.get(key, 0.0),
                         "memory": int(pod_mem_v.get(key, 0)), "cpu_limit": limit(key, "cpu"),
                         "memory_limit": (int(m) if (m := limit(key, "memory")) else None)})
        names = set(capacity) | set(node_cpu) | set(node_mem)
        names.discard("")
        if not node_cpu and not node_mem:  # no node-exporter: a node's usage is the sum of its pods'
            for p in pods:
                if p["node"]:
                    node_cpu[p["node"]] = node_cpu.get(p["node"], 0.0) + p["cpu"]
                    node_mem[p["node"]] = node_mem.get(p["node"], 0) + p["memory"]
        nodes = [{"name": n, "cpu": node_cpu.get(n, 0.0), "memory": int(node_mem.get(n, 0)),
                  "cpu_capacity": capacity.get(n, {}).get("cpu") or None,
                  "memory_capacity": int(capacity.get(n, {}).get("memory") or 0) or None} for n in sorted(names)]
        return build_snapshot(now, nodes, pods)

    def range(self, kind: str, start: float, end: float, step: int, name: str = "") -> dict[str, list]:
        """Series of a kind from Prometheus's own history: key -> [(ts, cpu, memory)].

        ``kind``: ``cluster``, ``node`` (every node), ``namespace`` (every namespace) or ``pod`` (``name`` is
        ``<namespace>/<pod>``)."""
        if kind == "cluster":
            queries = {"cluster": (f"sum({NODE_CPU})", f"sum({NODE_MEM})")}
            label = None
        elif kind == "node":
            queries, label = {"": (NODE_CPU, NODE_MEM)}, "nodename"
        elif kind == "namespace":
            queries, label = {"": (pod_cpu(by="namespace"), pod_memory(by="namespace"))}, "namespace"
        elif kind == "pod":
            ns, _, pod = name.partition("/")
            sel = f",namespace={_label(ns)},pod={_label(pod)}"
            queries, label = {f"pod/{name}": (pod_cpu(sel), pod_memory(sel))}, None
        else:
            raise ValueError(kind)
        series: dict[str, dict[float, list]] = {}
        for fixed, (cpu_q, mem_q) in queries.items():
            for i, query in enumerate((cpu_q, mem_q)):
                for metric, points in self.matrix(query, start, end, step):
                    key = fixed or f"{kind}/{metric.get(label, '')}"
                    if key.endswith("/"):
                        continue
                    by_ts = series.setdefault(key, {})
                    for ts, v in points:
                        by_ts.setdefault(ts, [ts, 0.0, 0.0])[1 + i] = v
        return {k: [tuple(p) for _ts, p in sorted(v.items())] for k, v in series.items()}


# ------------------------------------------------------------ choosing one
_cache: dict[tuple, PrometheusSource] = {}
_cache_lock = threading.Lock()


def prometheus_for(settings) -> PrometheusSource | None:
    """The Prometheus source of these settings (PROOFLIX_PROMETHEUS_URL), or None."""
    url = getattr(settings, "prometheus_url", None)
    if not url:
        return None
    key = (url, settings.prometheus_user, settings.prometheus_password, settings.prometheus_token)
    with _cache_lock:
        if key not in _cache:
            _cache.clear()  # one at a time: an edited URL or password replaces the old one
            _cache[key] = PrometheusSource(*key)
        return _cache[key]
