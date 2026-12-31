"""Distributed compute: which compute profiles there are and how a run's worker is set up.

With ``PROOFLIX_COMPUTE=kubernetes`` the Python tasks of a run execute in a worker pod of their own
(``run_workers.py``) with its own Spark application, instead of a thread of the server. The Helm chart writes what
that needs (profiles, volumes, service accounts) to the JSON file ``PROOFLIX_COMPUTE_CONFIG``, read here.

Design: ``docs/distributed-compute-design.md``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .kube import parse_memory

MODES = ("local", "kubernetes")
LOG_STORE = "io.prooflix.delta.CreateOnceFileLogStore"  # products/ingestiq/spark/delta-storage
MIB = 1 << 20
WORK_DIR = "/work"  # the worker's and the executors' working folder, the same path in both
# (share, MiB): what a pod keeps outside Java's heap, whichever is more; less, and Kubernetes kills it for its memory
WORKER_REST = (0.30, 640)  # the worker's Python and the JVM's own
EXECUTOR_REST = (0.20, 640)  # Spark's own minimum, 384, was too little when writing Parquet
DRIVER_PORT, BLOCK_MANAGER_PORT = 7078, 7079  # fixed, for the network policies


class ComputeError(ValueError):
    """Distributed compute isn't set up; the message says what to set."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Size(_Model):
    cores: int = Field(ge=1, le=256)
    memory: str  # a Kubernetes quantity, e.g. 16Gi
    request_cores: str | None = None  # CPU to reserve, when it differs from the cores Spark uses (e.g. 500m)

    @field_validator("memory")
    @classmethod
    def _memory(cls, v: str) -> str:
        if parse_memory(v) < 1536 * MIB:  # Spark refuses a heap under 471 MiB
            raise ValueError("needs at least 1536Mi")
        return v

    @property
    def mib(self) -> int:
        return parse_memory(self.memory) // MIB

    def heap(self, rest: tuple[float, int]) -> int:
        """Java's heap in MiB."""
        return self.mib - max(round(self.mib * rest[0]), rest[1])


class Profile(_Model):
    driver: Size
    executor: Size | None = None  # None: Spark runs in the worker itself
    min_executors: int = Field(default=0, ge=0)
    max_executors: int = Field(default=0, ge=0, le=10_000)
    shuffle_partitions: int = Field(default=32, ge=1)

    @model_validator(mode="after")
    def _executors(self) -> "Profile":
        if (self.executor is None) != (self.max_executors == 0):
            raise ValueError("a profile with executors needs both 'executor' and 'max_executors'")
        if self.min_executors > self.max_executors:
            raise ValueError("min_executors is over max_executors")
        return self

    @property
    def total_mib(self) -> int:
        """All the memory a run with this profile can use: how profiles are compared."""
        return self.driver.mib + (self.executor.mib * self.max_executors if self.executor else 0)


class Volume(_Model):
    name: str
    claim: str  # a PersistentVolumeClaim of the compute namespace
    mount_path: str
    read_only: bool = False


class Placement(_Model):
    node_selector: dict[str, str] = Field(default_factory=dict)
    tolerations: list[dict[str, Any]] = Field(default_factory=list)
    priority_class: str = ""


class ComputeConfig(_Model):
    instance: str  # this installation, in the labels of what it creates
    server_url: str  # where workers reach this server
    profiles: dict[str, Profile] = Field(min_length=1)
    default_profile: str
    volumes: list[Volume] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)  # more variables for pipeline code (no secrets)
    spark_conf: dict[str, str] = Field(default_factory=dict)
    worker_service_account: str = "default"
    executor_service_account: str = "default"
    image_pull_policy: str = "IfNotPresent"
    image_pull_secrets: list[dict[str, str]] = Field(default_factory=list)
    pod_security_context: dict[str, Any] = Field(default_factory=dict)
    security_context: dict[str, Any] = Field(default_factory=dict)
    worker: Placement = Field(default_factory=Placement)
    executor: Placement = Field(default_factory=Placement)
    kube_context: str = ""  # a server outside the cluster: the kubeconfig context to use (never the current one)

    @model_validator(mode="after")
    def _default(self) -> "ComputeConfig":
        if self.default_profile not in self.profiles:
            raise ValueError(f"default_profile {self.default_profile!r} is not one of the profiles")
        self.profiles = dict(sorted(self.profiles.items(), key=lambda p: p[1].total_mib))  # smallest first
        return self

    def on_volume(self, path: Path) -> bool:
        """Workers see this folder: it is on one of the volumes they mount (at the same path as here)."""
        return any(path == Path(v.mount_path) or path.is_relative_to(v.mount_path) for v in self.volumes)

    def profile(self, name: str | None) -> tuple[str, Profile]:
        name = name or self.default_profile
        found = self.profiles.get(name)
        if found is None:
            raise ComputeError(f"There is no compute profile '{name}': use {', '.join(self.profiles)}")
        return name, found


def load_config(file: Path) -> ComputeConfig:
    try:
        return ComputeConfig.model_validate(json.loads(Path(file).read_text()))
    except OSError as e:
        raise ComputeError(f"PROOFLIX_COMPUTE_CONFIG: {file} can't be read ({e.strerror})") from None
    except ValidationError as e:
        first = e.errors()[0]
        raise ComputeError(f"PROOFLIX_COMPUTE_CONFIG: {'.'.join(map(str, first['loc']))}: {first['msg']}") from None
    except ValueError as e:
        raise ComputeError(f"PROOFLIX_COMPUTE_CONFIG: {file} isn't valid JSON ({e})") from None


def check(mode: str, namespace: str | None, image: str | None, config: Path | None, data_lake: Path | None) -> None:
    """Refuse a setup that could only fail later, run by run."""
    if mode not in MODES:
        raise ComputeError(f"PROOFLIX_COMPUTE must be {' or '.join(MODES)}, not {mode!r}")
    if mode == "local":
        return
    for name, value in (("PROOFLIX_COMPUTE_NAMESPACE", namespace), ("PROOFLIX_COMPUTE_IMAGE", image),
                        ("PROOFLIX_COMPUTE_CONFIG", config)):
        if not value:
            raise ComputeError(f"PROOFLIX_COMPUTE=kubernetes needs {name} (the Helm chart sets it: compute.enabled)")
    cfg = load_config(config)
    if data_lake is None or not cfg.on_volume(data_lake):
        raise ComputeError(
            f"PROOFLIX_COMPUTE=kubernetes needs the data lake ({data_lake or 'each workspace has its own'}) on a volume "
            "that every machine can mount: set dataLake.volume in the Helm chart, with ReadWriteMany"
        )


def spark_env(profile: Profile, max_executors: int, cfg: ComputeConfig, namespace: str, image: str) -> dict[str, str]:
    """The variables the workspace's Spark runtime reads (its infra/config.py): the same contract the Helm chart uses
    for the server. What only the worker's pod knows (its name, its address) is added there (``worker.py``)."""
    conf = {
        "spark.jars.packages": "",  # the jars are in the image
        "spark.delta.logStore.file.impl": LOG_STORE,
        "spark.sql.adaptive.enabled": "true",
        "spark.sql.shuffle.partitions": str(profile.shuffle_partitions),
        "spark.scheduler.mode": "FAIR",
        "spark.driver.maxResultSize": "2g",
        "spark.ui.enabled": "false",
    }
    if profile.executor is not None:
        ex = profile.executor
        heap = ex.heap(EXECUTOR_REST)
        conf |= {
            "spark.kubernetes.namespace": namespace,
            "spark.kubernetes.container.image": image,
            "spark.kubernetes.container.image.pullPolicy": cfg.image_pull_policy,
            "spark.kubernetes.authenticate.executor.serviceAccountName": cfg.executor_service_account,
            "spark.kubernetes.driver.ownPersistentVolumeClaim": "false",
            "spark.kubernetes.driver.reusePersistentVolumeClaim": "false",
            "spark.driver.bindAddress": "0.0.0.0",
            "spark.driver.port": str(DRIVER_PORT),
            "spark.driver.blockManager.port": str(BLOCK_MANAGER_PORT),
            "spark.blockManager.port": str(BLOCK_MANAGER_PORT),
            "spark.executor.cores": str(ex.cores),
            "spark.executor.memory": f"{heap}m",
            "spark.executor.memoryOverhead": f"{ex.mib - heap}m",
            "spark.kubernetes.executor.request.cores": ex.request_cores or str(ex.cores),
            "spark.dynamicAllocation.enabled": "true",
            "spark.dynamicAllocation.shuffleTracking.enabled": "true",
            "spark.dynamicAllocation.minExecutors": str(min(profile.min_executors, max_executors)),
            "spark.dynamicAllocation.maxExecutors": str(max_executors),
            "spark.decommission.enabled": "true",
            "spark.storage.decommission.enabled": "true",
            "spark.storage.decommission.shuffleBlocks.enabled": "true",
            "spark.storage.decommission.rddBlocks.enabled": "true",
            "spark.authenticate": "true",
            "spark.network.crypto.enabled": "true",
        }
    return {
        "PROOFLIX_SPARK_MASTER": (f"local[{profile.driver.cores}]" if profile.executor is None
                                  else "k8s://https://kubernetes.default.svc"),
        "PROOFLIX_SPARK_DRIVER_MEMORY": f"{profile.driver.heap(WORKER_REST)}m",
        "PROOFLIX_SPARK_CONF": json.dumps(conf | cfg.spark_conf),
    }


def executor_template(cfg: ComputeConfig, run_id: str, worker: str) -> dict:
    """The pod template of a worker's executors: the volumes, the user and where they may run."""
    return {
        "apiVersion": "v1", "kind": "Pod",
        "metadata": {"labels": labels(cfg, run_id, worker, "executor")},
        "spec": {
            **_pod(cfg, cfg.executor),
            "automountServiceAccountToken": False,  # executors never call Kubernetes
            "containers": [{"name": "executor", "securityContext": cfg.security_context,
                            "workingDir": WORK_DIR,  # where Spark unpacks the run's code, as in the worker
                            "volumeMounts": _mounts(cfg)}],
        },
    }


def labels(cfg: ComputeConfig, run_id: str, worker: str, role: str) -> dict[str, str]:
    return {"app.kubernetes.io/part-of": "prooflix-compute", "prooflix.io/instance": cfg.instance,
            "prooflix.io/run": run_id, "prooflix.io/worker": worker, "prooflix.io/role": role}


def _mounts(cfg: ComputeConfig) -> list[dict]:
    return [{"name": v.name, "mountPath": v.mount_path, "readOnly": v.read_only} for v in cfg.volumes]


def _pod(cfg: ComputeConfig, place: Placement) -> dict:
    spec: dict[str, Any] = {
        "securityContext": cfg.pod_security_context,
        "enableServiceLinks": False,
        "volumes": [{"name": v.name, "persistentVolumeClaim": {"claimName": v.claim, "readOnly": v.read_only}}
                    for v in cfg.volumes],
    }
    if cfg.image_pull_secrets:
        spec["imagePullSecrets"] = cfg.image_pull_secrets
    if place.node_selector:
        spec["nodeSelector"] = place.node_selector
    if place.tolerations:
        spec["tolerations"] = place.tolerations
    if place.priority_class:
        spec["priorityClassName"] = place.priority_class
    return spec


def worker_job(cfg: ComputeConfig, *, name: str, run_id: str, profile: Profile, image: str, boot_token: str) -> dict:
    """The Kubernetes Job of a run's worker. Its token works once, to register: the one used afterwards, connections
    and other secrets are never in the Job."""
    size = profile.driver
    env = [{"name": k, "value": v} for k, v in {
        **cfg.env, "PROOFLIX_WORKER_SERVER": cfg.server_url, "PROOFLIX_WORKER_TOKEN": boot_token}.items()]
    env += [{"name": f"PROOFLIX_WORKER_POD_{k}", "valueFrom": {"fieldRef": {"fieldPath": path}}}
            for k, path in (("NAME", "metadata.name"), ("IP", "status.podIP"))]
    tags = labels(cfg, run_id, name, "worker")
    pod = _pod(cfg, cfg.worker)
    return {
        "apiVersion": "batch/v1", "kind": "Job",
        "metadata": {"name": name, "labels": tags},
        "spec": {
            "backoffLimit": 0,  # Prooflix decides about another attempt, once this one is really gone
            "ttlSecondsAfterFinished": 3600,
            "template": {
                "metadata": {"labels": tags},
                "spec": {
                    **pod,
                    "restartPolicy": "Never",
                    "terminationGracePeriodSeconds": 20,
                    "serviceAccountName": cfg.worker_service_account,
                    "automountServiceAccountToken": profile.executor is not None,  # to create executors
                    "volumes": [*pod["volumes"], {"name": "work", "emptyDir": {}}],
                    "containers": [{
                        "name": "worker", "image": image, "imagePullPolicy": cfg.image_pull_policy,
                        "args": ["prooflix", "worker"],
                        "workingDir": WORK_DIR,
                        "env": env,
                        "securityContext": cfg.security_context,
                        "ports": [{"name": "driver", "containerPort": DRIVER_PORT},
                                  {"name": "blocks", "containerPort": BLOCK_MANAGER_PORT}],
                        "resources": {"requests": {"cpu": size.request_cores or str(size.cores), "memory": size.memory},
                                      "limits": {"memory": size.memory}},
                        "volumeMounts": [*_mounts(cfg), {"name": "work", "mountPath": WORK_DIR}],
                    }],
                },
            },
        },
    }
