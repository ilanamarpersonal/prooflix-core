"""A small client for the Kubernetes API (the Monitoring product, and the workers of distributed runs).

Prooflix reads node and pod usage from the metrics API (``metrics.k8s.io``, served by
metrics-server) and node capacity and pod limits from the core API. Only the standard library
is used (principle 21): plain HTTPS requests with the credentials found, in this order:

1. **In the cluster**: the pod's service account (``KUBERNETES_SERVICE_HOST`` and the token and
   CA under ``/var/run/secrets/kubernetes.io/serviceaccount``). The token is read on every
   request, since Kubernetes rotates it.
2. **The local kubeconfig**: ``KUBECONFIG`` (the first file) or ``~/.kube/config``, its current
   context. Supported: a bearer token, client certificates (files or ``-data``), the cluster's CA
   (file or ``-data``) and ``insecure-skip-tls-verify``. ``exec`` and ``auth-provider`` plugins
   (EKS, GKE, AKS sign-in helpers) are not run: the server never executes a program named in a
   file, so those contexts report what to do instead.

Monitoring only reads. ``create`` and ``delete`` are for the worker Jobs of ``kube_jobs.py``, in the compute
namespace, with the rights the Helm chart gives.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import ssl
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

SA_DIR = Path("/var/run/secrets/kubernetes.io/serviceaccount")
TIMEOUT = 10  # seconds per request
MAX_BODY = 64 * 1024 * 1024  # a pod list of a large cluster stays well below this


class NotConfigured(RuntimeError):
    """No in-cluster credentials and no usable kubeconfig: the message says what to do."""


class KubeError(RuntimeError):
    """The API refused or failed; the message is safe to show (no tokens). ``code``: the HTTP status, if any."""

    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


# ------------------------------------------------------------ quantities
_CPU = re.compile(r"^([0-9.]+(?:[eE][-+]?[0-9]+)?)(n|u|m)?$")
_MEM = re.compile(r"^([0-9.]+(?:[eE][-+]?[0-9]+)?)(Ki|Mi|Gi|Ti|Pi|Ei|k|K|M|G|T|P|E)?$")
_CPU_SCALE = {None: 1.0, "m": 1e-3, "u": 1e-6, "n": 1e-9}
_MEM_SCALE = {
    None: 1, "k": 10**3, "K": 10**3, "M": 10**6, "G": 10**9, "T": 10**12, "P": 10**15, "E": 10**18,
    "Ki": 2**10, "Mi": 2**20, "Gi": 2**30, "Ti": 2**40, "Pi": 2**50, "Ei": 2**60,
}


def parse_cpu(q: str | int | float) -> float:
    """A Kubernetes CPU quantity in cores: ``"250m"`` -> 0.25, ``"123456789n"`` -> 0.123."""
    m = _CPU.match(str(q).strip())
    if not m:
        raise ValueError(f"Not a CPU quantity: {q!r}")
    return float(m.group(1)) * _CPU_SCALE[m.group(2)]


def parse_memory(q: str | int | float) -> int:
    """A Kubernetes memory quantity in bytes: ``"128Mi"`` -> 134217728, ``"1G"`` -> 10**9."""
    m = _MEM.match(str(q).strip())
    if not m:
        raise ValueError(f"Not a memory quantity: {q!r}")
    return int(float(m.group(1)) * _MEM_SCALE[m.group(2)])


# ------------------------------------------------------------ the client
@dataclass
class KubeClient:
    server: str  # https://host:port
    source: str  # "in-cluster" or "kubeconfig"
    context: str = ""  # the kubeconfig context, for the status line
    ssl_context: ssl.SSLContext | None = None
    token: str | None = None
    token_file: Path | None = None  # in the cluster: read on every request (it rotates)
    _opener: urllib.request.OpenerDirector | None = field(default=None, repr=False)

    def _bearer(self) -> str | None:
        if self.token_file is not None:
            try:
                return self.token_file.read_text().strip()
            except OSError as e:
                raise KubeError(f"Can't read the service account token: {e.strerror}") from None
        return self.token

    def get(self, path: str) -> dict:
        """GET a JSON document of the API (``path`` starts with ``/``)."""
        return self._request("GET", path)

    def text(self, path: str) -> str:
        """GET plain text, such as a pod's log."""
        return self._request("GET", path, raw=True)

    def create(self, path: str, body: dict) -> dict:
        return self._request("POST", path, body)

    def delete(self, path: str) -> None:
        """Delete an object and what belongs to it; nothing happens when it is gone already."""
        try:
            self._request("DELETE", path, {"apiVersion": "v1", "kind": "DeleteOptions", "propagationPolicy": "Background"})
        except KubeError as e:
            if e.code != 404:
                raise

    def _request(self, method: str, path: str, body: dict | None = None, raw: bool = False) -> Any:
        headers = {"Accept": "*/*" if raw else "application/json", "User-Agent": "prooflix"}
        bearer = self._bearer()
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.server.rstrip("/") + path, headers=headers, method=method,
                                     data=json.dumps(body).encode() if body is not None else None)
        if self._opener is None:
            # no proxies from the environment: the API server is reached directly
            handlers = [urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=self.ssl_context)]
            self._opener = urllib.request.build_opener(*handlers)
        try:
            with self._opener.open(req, timeout=TIMEOUT) as res:
                data = res.read(MAX_BODY)
                return data.decode(errors="replace") if raw else json.loads(data)
        except urllib.error.HTTPError as e:
            if e.code == 404 and "metrics.k8s.io" in path:
                raise KubeError("The metrics API isn't available: install metrics-server in the cluster") from None
            if method != "GET":
                raise KubeError(f"HTTP {e.code} from the Kubernetes API for {method} {path.split('?')[0]}: {_reason(e)}",
                                e.code) from None
            if e.code in (401, 403):
                raise KubeError(
                    f"The cluster refused Prooflix (HTTP {e.code}) for {path.split('?')[0]}: "
                    "give its service account or kubeconfig user read access to nodes, pods and metrics"
                ) from None
            if e.code == 503 and "metrics.k8s.io" in path:
                raise KubeError("metrics-server isn't ready yet (HTTP 503); it needs a minute after it starts") from None
            raise KubeError(f"HTTP {e.code} {e.reason} from the Kubernetes API for {path.split('?')[0]}", e.code) from None
        except urllib.error.URLError as e:
            raise KubeError(f"Can't reach the Kubernetes API at {self.server}: {e.reason}") from None
        except (OSError, ValueError) as e:
            raise KubeError(f"The Kubernetes API at {self.server} failed: {e}") from None

    def describe(self) -> dict:
        return {"source": self.source, "server": self.server, "context": self.context}


def _reason(e: urllib.error.HTTPError) -> str:
    """What the API says about a refused change, e.g. an exceeded quota."""
    try:
        return str(json.loads(e.read(65536)).get("message") or e.reason)[:500]
    except (OSError, ValueError, AttributeError):
        return str(e.reason)


def from_environment(environ: dict | None = None, sa_dir: Path = SA_DIR) -> KubeClient:
    """The client for this server: in-cluster first, then the kubeconfig. Raises NotConfigured."""
    env = os.environ if environ is None else environ
    host, port = env.get("KUBERNETES_SERVICE_HOST"), env.get("KUBERNETES_SERVICE_PORT", "443")
    if host and (sa_dir / "token").is_file():
        ctx = ssl.create_default_context(cafile=str(sa_dir / "ca.crt")) if (sa_dir / "ca.crt").is_file() else None
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"  # IPv6
        return KubeClient(f"https://{host}:{port}", "in-cluster", ssl_context=ctx, token_file=sa_dir / "token")
    paths = [p for p in env.get("KUBECONFIG", "").split(os.pathsep) if p]
    path = Path(paths[0]).expanduser() if paths else Path(env.get("HOME", "~")).expanduser() / ".kube" / "config"
    if not path.is_file():
        raise NotConfigured(
            "No Kubernetes credentials: run the server in the cluster (the Helm chart sets up a read-only "
            "service account) or give it a kubeconfig (KUBECONFIG or ~/.kube/config)"
        )
    return from_kubeconfig(path)


def _pick(items: list, name: str) -> dict:
    for item in items or []:
        if isinstance(item, dict) and item.get("name") == name:
            return item
    raise NotConfigured(f"The kubeconfig has no entry named {name!r}")


def from_kubeconfig(path: Path, context: str | None = None) -> KubeClient:
    try:
        cfg = yaml.safe_load(path.read_text()) or {}
    except (OSError, yaml.YAMLError) as e:
        raise NotConfigured(f"The kubeconfig {path} can't be read: {e}") from None
    if not isinstance(cfg, dict):
        raise NotConfigured(f"The kubeconfig {path} isn't valid")
    name = context or cfg.get("current-context")
    if not name:
        raise NotConfigured(f"The kubeconfig {path} has no current context: run kubectl config use-context")
    ctx = _pick(cfg.get("contexts"), name).get("context") or {}
    cluster = _pick(cfg.get("clusters"), ctx.get("cluster", "")).get("cluster") or {}
    user = _pick(cfg.get("users"), ctx.get("user", "")).get("user") or {} if ctx.get("user") else {}
    server = cluster.get("server")
    if not server or not str(server).startswith(("https://", "http://")):
        raise NotConfigured(f"The context {name!r} has no API server address")
    if user.get("exec") or user.get("auth-provider"):
        raise NotConfigured(
            f"The context {name!r} signs in through a plugin (exec or auth-provider), which Prooflix doesn't run: "
            "use a kubeconfig with a token or client certificate, or run Prooflix in the cluster"
        )
    base = path.parent

    def material(key: str) -> bytes | None:
        """A certificate or key given inline (``<key>-data``, base64) or as a file."""
        if cluster_or_user := (cluster if key == "certificate-authority" else user):
            if cluster_or_user.get(f"{key}-data"):
                try:
                    return base64.b64decode("".join(str(cluster_or_user[f"{key}-data"]).split()), validate=True)
                except ValueError:
                    raise NotConfigured(f"{key}-data in the context {name!r} isn't base64") from None
            if cluster_or_user.get(key):
                try:
                    return (base / cluster_or_user[key]).expanduser().read_bytes()
                except OSError as e:
                    raise NotConfigured(f"{key} of the context {name!r} can't be read: {e.strerror}") from None
        return None

    ssl_ctx = None
    if str(server).startswith("https://"):
        ssl_ctx = ssl.create_default_context()
        if cluster.get("insecure-skip-tls-verify"):
            ssl_ctx.check_hostname = False
            ssl_ctx.verify_mode = ssl.CERT_NONE
        elif (ca := material("certificate-authority")) is not None:
            try:
                ssl_ctx.load_verify_locations(cadata=ca.decode(errors="replace"))
            except (ssl.SSLError, ValueError) as e:
                raise NotConfigured(f"The certificate authority of the context {name!r} can't be used: {e}") from None
        cert, key = material("client-certificate"), material("client-key")
        if cert and key:
            # load_cert_chain reads files: a private folder that is removed straight away
            tmp = tempfile.mkdtemp(prefix="prooflix-kube-")
            try:
                os.chmod(tmp, 0o700)
                for fname, data in (("cert.pem", cert), ("key.pem", key)):
                    fd = os.open(os.path.join(tmp, fname), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(fd, "wb") as f:
                        f.write(data)
                ssl_ctx.load_cert_chain(os.path.join(tmp, "cert.pem"), os.path.join(tmp, "key.pem"))
            except ssl.SSLError as e:
                raise NotConfigured(f"The client certificate of the context {name!r} can't be used: {e}") from None
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
    token = user.get("token")
    if not token and user.get("tokenFile"):
        try:
            token = (base / user["tokenFile"]).expanduser().read_text().strip()
        except OSError as e:
            raise NotConfigured(f"tokenFile of the context {name!r} can't be read: {e.strerror}") from None
    return KubeClient(str(server), "kubeconfig", context=name, ssl_context=ssl_ctx, token=token)
