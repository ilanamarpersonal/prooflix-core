"""Starts and removes the worker pods of distributed runs: one Kubernetes Job per worker (see ``run_workers.py``)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from . import kube
from .compute import ComputeConfig, ComputeError, Profile, worker_job

TAIL_LINES = 30
BROKEN = ("ErrImagePull", "ImagePullBackOff", "InvalidImageName", "CreateContainerConfigError", "CreateContainerError")


@dataclass(frozen=True)
class WorkerState:
    phase: str  # "missing" (no pod), "pending", "running" or "ended"
    message: str = ""  # why it waits or ended, in words
    broken: bool = False  # it can't start until somebody changes the setup
    out_of_memory: bool = False


class KubeLauncher:
    def __init__(self, cfg: ComputeConfig, namespace: str, image: str, client: kube.KubeClient | None = None):
        self.cfg, self.namespace, self.image = cfg, namespace, image
        self._client = client

    @property
    def client(self) -> kube.KubeClient:
        if self._client is None:
            if os.environ.get("KUBERNETES_SERVICE_HOST"):
                self._client = kube.from_environment()
            elif self.cfg.kube_context:  # never "the current context": that may be any cluster
                file = Path(os.environ.get("KUBECONFIG", "").split(os.pathsep)[0] or "~/.kube/config").expanduser()
                self._client = kube.from_kubeconfig(file, self.cfg.kube_context)
            else:
                raise ComputeError("The server isn't in a cluster: name the kubeconfig context to use (kube_context)")
        return self._client

    def _jobs(self, name: str = "") -> str:
        return f"/apis/batch/v1/namespaces/{quote(self.namespace)}/jobs" + (f"/{quote(name)}" if name else "")

    def _pods(self, **labels: str) -> list[dict]:
        wanted = ",".join(f"prooflix.io/{k}={v}" for k, v in {**labels, "role": "worker"}.items())
        path = f"/api/v1/namespaces/{quote(self.namespace)}/pods?labelSelector={quote(wanted)}"
        return self.client.get(path).get("items") or []

    # ---------------------------------------------------- called from threads
    def start(self, name: str, run_id: str, profile: Profile, boot_token: str) -> None:
        self.client.create(self._jobs(), worker_job(self.cfg, name=name, run_id=run_id, profile=profile,
                                                    image=self.image, boot_token=boot_token))

    def state(self, name: str) -> WorkerState:
        pods = self._pods(worker=name)
        if not pods:
            return WorkerState("missing", f"Kubernetes hasn't created the worker's pod (check the quota of the "
                                          f"namespace {self.namespace})")
        return pod_state(pods[0])

    def last_words(self, name: str) -> list[str]:
        """The end of a stopped worker's own output, which goes away with its pod."""
        pods = self._pods(worker=name)
        if not pods:
            return []
        pod = quote(pods[0]["metadata"]["name"])
        path = f"/api/v1/namespaces/{quote(self.namespace)}/pods/{pod}/log?tailLines={TAIL_LINES}&limitBytes=20000"
        return self.client.text(path).splitlines()

    def delete(self, name: str) -> None:
        self.client.delete(self._jobs(name))

    def gone(self, name: str) -> bool:
        """No pod of this worker is left, not even one that is still stopping: it can't write any more."""
        return not self._pods(worker=name)

    def leftovers(self) -> list[str]:
        """Workers of this installation that an earlier server process started."""
        found = self.client.get(f"{self._jobs()}?labelSelector={quote('prooflix.io/instance=' + self.cfg.instance)}")
        return [j["metadata"]["name"] for j in found.get("items") or []]


def pod_state(pod: dict) -> WorkerState:
    status = pod.get("status") or {}
    container = next(iter(status.get("containerStatuses") or []), {})
    state = container.get("state") or {}
    ended = state.get("terminated")
    if ended or status.get("phase") in ("Failed", "Succeeded"):
        ended = ended or {}
        oom = ended.get("reason") == "OOMKilled"
        why = status.get("message") or status.get("reason") or ended.get("reason") or "it ended"
        code = f" (exit code {ended['exitCode']})" if "exitCode" in ended else ""
        return WorkerState("ended", "it ran out of memory" if oom else f"{why}{code}", out_of_memory=oom)
    if status.get("phase") == "Running" and "running" in state:
        return WorkerState("running")
    waiting = state.get("waiting") or {}
    if waiting.get("reason") in BROKEN:
        return WorkerState("pending", f"{waiting['reason']}: {waiting.get('message', '')}".rstrip(": "), broken=True)
    for c in status.get("conditions") or []:
        if c.get("type") == "PodScheduled" and c.get("status") == "False":
            return WorkerState("pending", f"no machine has room yet: {c.get('message', '')}".rstrip(": "))
    return WorkerState("pending", "the pod is starting")
