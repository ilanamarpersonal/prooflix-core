"""Distributed runs: python tasks in a worker of their own (real worker processes; only Kubernetes is replaced)."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn

from prooflix import run_workers, runtime
from prooflix.compute import ComputeConfig, ComputeError, check, executor_template, spark_env, worker_job
from prooflix.config import Settings
from prooflix.connections import Connection
from prooflix.kube_jobs import KubeLauncher, WorkerState, pod_state
from prooflix.main import create_app

TASKS = '''
import asyncio, os, sys, time
from helper import WORD

def where(ctx, path=None):
    ctx.log("hello from the worker")
    print("printed")
    return {"pid": os.getpid(), "word": WORD, "workspace": str(ctx.workspace), "root": ctx.root_run_id,
            "data": (ctx.workspace / path).read_text() if path else None}

def add(a, b):
    return a + b

def boom():
    raise ValueError("bad row 7")

def leave():
    sys.exit(3)

def secret(connection, ctx, other=None):
    return ctx.connection(other or connection)["password"]

def once_dead(marker, ctx):
    p = ctx.workspace / marker
    with p.open("a") as f:
        f.write(f"{os.getpid()}\\n")
    if len(p.read_text().split()) == 1:
        time.sleep(60)
    return p.read_text().split()

def always_dead():
    os._exit(9)

def loop(ctx, marker):
    while not ctx.wait(0.05):
        pass
    (ctx.workspace / marker).write_text("stopped")

def stubborn(marker, ctx):
    with (ctx.workspace / marker).open("a") as f:
        f.write(f"{os.getpid()}\\n")
    if ctx.attempt == 1:
        time.sleep(60)
    return ctx.attempt

async def forever():
    await asyncio.sleep(600)

def big():
    return "x" * (17 << 20)
'''


class Processes:
    """Starts workers as processes instead of pods, with only what a Job gives them."""

    def __init__(self, folder: Path):
        self.folder, self.url = folder, ""
        self.started: dict[str, subprocess.Popen] = {}
        self.tokens: list[str] = []
        self.overlaps = 0
        self.old: list[str] = []
        self.removed: list[str] = []
        self.oom = False

    def start(self, name, run_id, profile, boot_token):
        self.overlaps += sum(1 for n, p in self.started.items() if run_id in n and p.poll() is None)
        cwd = self.folder / name
        cwd.mkdir(parents=True)
        self.tokens.append(boot_token)
        env = {"PATH": os.environ["PATH"], "HOME": str(self.folder), "PROOFLIX_WORKER_SERVER": self.url,
               "PROOFLIX_WORKER_TOKEN": boot_token}
        self.started[name] = subprocess.Popen([sys.executable, "-m", "prooflix.cli", "worker"], cwd=cwd, env=env)

    def state(self, name):
        code = self.started[name].poll()
        if code is None:
            return WorkerState("running")
        return WorkerState("ended", f"exit code {code}", out_of_memory=self.oom)

    def delete(self, name):
        self.removed.append(name)
        if name in self.started and self.started[name].poll() is None:
            self.started[name].kill()

    def gone(self, name):
        return name not in self.started or self.started[name].poll() is not None

    def last_words(self, name):
        return ["java.lang.OutOfMemoryError"]

    def leftovers(self):
        return self.old


def config(lake: Path, **more) -> dict:
    return {
        "instance": "test", "server_url": "http://prooflix:8000", "default_profile": "small",
        "profiles": {
            "small": {"driver": {"cores": 1, "memory": "2Gi"}},
            "large": {"driver": {"cores": 2, "memory": "4Gi"}, "executor": {"cores": 4, "memory": "10Gi"},
                      "max_executors": 8, "shuffle_partitions": 200},
        },
        "volumes": [{"name": "datalake", "claim": "lake", "mount_path": str(lake)}], **more,
    }


@pytest.fixture
def server(ws_factory, tmp_path, monkeypatch):
    (ws_factory.root / "src" / "jobs.py").write_text(TASKS)
    (ws_factory.root / "src" / "helper.py").write_text('WORD = "first"\n')
    lake = tmp_path / "lake"
    lake.mkdir()
    (lake / "hello.txt").write_text("from the lake")
    file = tmp_path / "compute.json"
    file.write_text(json.dumps(config(lake)))
    launcher = Processes(tmp_path / "pods")
    monkeypatch.setattr(runtime, "KubeLauncher", lambda *a: launcher)
    for name, value in (("WATCH_SECONDS", 0.05), ("POLL_SECONDS", 1.0)):
        monkeypatch.setattr(run_workers, name, value)
    home = tmp_path / "home"
    settings = Settings(workspace=ws_factory.root, home=home, scheduler=False, auth=True, compute="kubernetes",
                        compute_namespace="ns", compute_image="img", compute_config=file, data_lake=lake)
    app = create_app(settings)
    srv = uvicorn.Server(uvicorn.Config(app, port=0, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    while not srv.started:
        time.sleep(0.01)
    launcher.url = f"http://127.0.0.1:{srv.servers[0].sockets[0].getsockname()[1]}"
    client = httpx.Client(base_url=launcher.url, timeout=30)
    client.post("/api/auth/setup", json={"username": "admin", "password": "Password1"}).raise_for_status()

    class Api:
        ws, pods, http, lake_dir = ws_factory, launcher, client, lake
        application = app

        def start(self, pipeline, **params):
            r = client.post(f"/api/pipelines/{pipeline}/runs", json={"parameters": params})
            assert r.status_code == 202, r.text
            return r.json()["id"]

        def get(self, run_id):
            return client.get(f"/api/runs/{run_id}").json()

        def until(self, run_id, test, seconds=30):
            end = time.time() + seconds
            while time.time() < end:
                run = self.get(run_id)
                if test(run):
                    return run
                time.sleep(0.05)
            raise AssertionError(f"timed out: {json.dumps(run, indent=1)}")

        def run(self, pipeline, **params):
            return self.until(self.start(pipeline, **params), lambda r: r["ended_at"])

    yield Api()
    client.close()
    srv.should_exit = True
    thread.join(60)
    for p in launcher.started.values():
        p.kill()


def test_a_run_uses_one_worker_and_its_sub_pipelines_share_it(server):
    server.ws.add("child", """
        tasks:
          - {key: b, type: python, entrypoint: "jobs:where"}
        outputs: {pid: "${tasks.b.output.pid}", root: "${tasks.b.output.root}"}
    """)
    server.ws.add("top", """
        tasks:
          - {key: a, type: python, entrypoint: "jobs:where", parameters: {path: data/hello.txt}}
          - {key: sub, type: pipeline, pipeline: child, depends_on: [a]}
          - {key: sh, type: shell, command: "echo $PPID", depends_on: [a]}
        outputs: {a: "${tasks.a.output}", sub: "${tasks.sub.output}"}
    """)
    run = server.run("top")
    assert run["status"] == "SUCCEEDED", run
    a, sub = run["outputs"]["a"], run["outputs"]["sub"]
    assert a["data"] == "from the lake" and a["word"] == "first"  # data/ works as in the server
    assert a["pid"] == sub["pid"] != os.getpid() and sub["root"] == run["id"]
    assert len(server.pods.started) == 1
    logs = "\n".join(run["tasks"]["a"]["logs"])
    assert "Starting a worker (small)" in logs and "hello from the worker" in logs and "printed" in logs
    assert run["compute"]["profile"] == "small"
    child = server.get(run["tasks"]["sub"]["child_run_id"])
    assert child["compute"]["worker"] == run["compute"]["worker"]
    ended = server.until(run["id"], lambda r: r["compute"]["state"] == "ended")  # the worker leaves with its run
    assert ended["compute"]["executors"] == 0
    assert all(p.poll() == 0 for p in server.pods.started.values())  # by itself, not killed


def test_no_worker_for_a_run_that_needs_none(server):
    server.ws.add("sh", 'tasks: [{key: a, type: shell, command: "echo hi"}]')
    assert server.run("sh")["status"] == "SUCCEEDED"
    assert not server.pods.started


def test_a_run_keeps_the_code_it_started_with(server):
    server.ws.add("p", """
        tasks:
          - {key: a, type: python, entrypoint: "jobs:where"}
          - {key: edit, type: shell, command: "echo 'WORD = \\"second\\"' > src/helper.py", depends_on: [a]}
          - {key: b, type: python, entrypoint: "jobs:where", depends_on: [edit]}
        outputs: {a: "${tasks.a.output.word}", b: "${tasks.b.output.word}"}
    """)
    assert server.run("p")["outputs"] == {"a": "first", "b": "first"}
    assert server.run("p")["outputs"] == {"a": "second", "b": "second"}


def test_errors_and_checks_match_local_mode(server):
    server.ws.add("bad", 'tasks: [{key: a, type: python, entrypoint: "jobs:boom"}]')
    server.ws.add("exits", 'tasks: [{key: a, type: python, entrypoint: "jobs:leave"}]')
    server.ws.add("big", 'tasks: [{key: a, type: python, entrypoint: "jobs:big"}]')
    server.ws.add("os", 'tasks: [{key: a, type: python, entrypoint: "os:getcwd"}]')
    server.ws.add("imported", 'tasks: [{key: a, type: python, entrypoint: "jobs:asyncio"}]')
    assert server.run("bad")["tasks"]["a"]["error"] == "ValueError: bad row 7"
    assert server.run("exits")["tasks"]["a"]["error"] == "SystemExit: 3"
    assert "at most 16 MB" in server.run("big")["tasks"]["a"]["error"]
    assert "not in the workspace src" in server.run("os")["tasks"]["a"]["error"]  # refused by the server
    assert "not a function defined in the workspace" in server.run("imported")["tasks"]["a"]["error"]  # by the worker


def test_a_killed_worker_is_replaced_once_and_never_overlaps(server):
    server.ws.add("p", """
        tasks: [{key: a, type: python, entrypoint: "jobs:once_dead", parameters: {marker: data/pids}}]
        outputs: {pids: "${tasks.a.output}"}
    """)
    run_id = server.start("p")
    marker = server.lake_dir / "pids"
    server.until(run_id, lambda r: marker.exists() and marker.read_text().strip())
    os.kill(int(marker.read_text()), signal.SIGKILL)
    run = server.until(run_id, lambda r: r["ended_at"])
    assert run["status"] == "SUCCEEDED" and len(run["outputs"]["pids"]) == 2
    assert run["tasks"]["a"]["attempt"] == 1  # not one of the task's own retries
    assert any("Starting the task again in a new worker" in line for line in run["tasks"]["a"]["logs"])
    assert server.pods.overlaps == 0


def test_a_worker_that_keeps_dying_fails_the_task(server):
    server.ws.add("p", 'tasks: [{key: a, type: python, entrypoint: "jobs:always_dead"}]')
    run = server.run("p")
    assert run["status"] == "FAILED" and "The run's worker stopped: exit code 9" in run["tasks"]["a"]["error"]
    assert any("java.lang.OutOfMemoryError" in line for line in run["tasks"]["a"]["logs"])  # why, in the run's log
    assert len(server.pods.started) == 2


def test_out_of_memory_is_not_tried_again(server):
    server.pods.oom = True
    server.ws.add("p", 'tasks: [{key: a, type: python, entrypoint: "jobs:always_dead"}]')
    run = server.run("p")
    assert "ran out of memory (2Gi): choose a larger compute profile" in run["tasks"]["a"]["error"]
    assert len(server.pods.started) == 1


def test_a_silent_worker_is_lost(server, monkeypatch):
    server.ws.add("p", """
        tasks: [{key: a, type: python, entrypoint: "jobs:once_dead", parameters: {marker: data/pids}}]
        outputs: {pids: "${tasks.a.output}"}
    """)
    run_id = server.start("p")
    marker = server.lake_dir / "pids"
    server.until(run_id, lambda r: marker.exists() and marker.read_text().strip())
    os.kill(int(marker.read_text()), signal.SIGSTOP)  # as when its machine hangs
    monkeypatch.setattr(run_workers, "LOST_SECONDS", 1)
    server.until(run_id, lambda r: len(server.pods.started) == 2)
    monkeypatch.setattr(run_workers, "LOST_SECONDS", 60)
    run = server.until(run_id, lambda r: r["ended_at"])
    assert run["status"] == "SUCCEEDED" and len(run["outputs"]["pids"]) == 2
    assert server.pods.overlaps == 0


def test_stop_reaches_the_task(server):
    server.ws.add("p", 'tasks: [{key: a, type: python, entrypoint: "jobs:loop", parameters: {marker: data/m}}]')
    server.ws.add("q", 'tasks: [{key: a, type: python, entrypoint: "jobs:forever"}]')
    for pipeline in ("p", "q"):
        run_id = server.start(pipeline)
        server.until(run_id, lambda r: r["compute"] and r["compute"]["state"] == "running")
        server.http.post(f"/api/runs/{run_id}/cancel").raise_for_status()
        assert server.until(run_id, lambda r: r["ended_at"], seconds=15)["status"] == "CANCELLED"
    assert (server.lake_dir / "m").read_text() == "stopped"


def test_a_timed_out_attempt_has_ended_before_the_next_starts(server, monkeypatch):
    monkeypatch.setattr(run_workers, "STOP_SECONDS", 0.5)
    server.ws.add("p", """
        tasks:
          - {key: a, type: python, entrypoint: "jobs:stubborn", parameters: {marker: data/pids}, retries: 1,
             timeout_seconds: 3}
    """)
    run = server.run("p")
    assert run["status"] == "SUCCEEDED" and run["tasks"]["a"]["output"] == 2
    assert len(set((server.lake_dir / "pids").read_text().split())) == 2  # the first worker had to go
    assert server.pods.overlaps == 0


def test_runs_over_the_limit_wait(server):
    server.ws.add("p", 'tasks: [{key: a, type: python, entrypoint: "jobs:loop", parameters: {marker: data/m}}]')
    server.ws.add("q", 'tasks: [{key: a, type: python, entrypoint: "jobs:add", parameters: {a: 1, b: 2}}]')
    first = server.start("p")
    server.until(first, lambda r: r["compute"] and r["compute"]["state"] == "running")
    second = server.start("q")
    waiting = server.until(second, lambda r: r["compute"] and r["compute"]["state"] == "waiting")
    assert "PROOFLIX_MAX_WORKERS" in waiting["compute"]["message"]
    third = server.start("q")
    server.until(third, lambda r: r["compute"] and r["compute"]["state"] == "waiting")
    server.http.post(f"/api/runs/{third}/cancel").raise_for_status()  # one that never got a worker
    server.http.post(f"/api/runs/{first}/cancel").raise_for_status()
    assert server.until(second, lambda r: r["ended_at"])["status"] == "SUCCEEDED"
    assert server.get(third)["status"] == "CANCELLED"
    assert server.run("q")["status"] == "SUCCEEDED"  # every slot was given back


def test_connections_are_only_those_the_run_names(server):
    for name in ("bankdb", "other"):
        server.application.state.connections.save(Connection(name=name, kind="postgresql", host="db", port=5432,
                                                             database="bank", user="u", password=f"pw-{name}"))
    server.ws.add("p", """
        parameters: {other: ""}
        tasks:
          - {key: a, type: python, entrypoint: "jobs:secret", parameters: {connection: bankdb}}
    """)
    server.ws.add("named", """
        connections: [other]
        tasks: [{key: a, type: python, entrypoint: "jobs:secret", parameters: {connection: x, other: other}}]
    """)
    assert server.run("p")["tasks"]["a"]["output"] == "pw-bankdb"
    assert server.run("named")["tasks"]["a"]["output"] == "pw-other"
    (server.ws.root / "src" / "jobs.py").write_text('def secret(connection, ctx):\n    return ctx.connection("other")\n')
    error = server.run("p")["tasks"]["a"]["error"]
    assert "doesn't name the connection 'other'" in error and "pw-" not in error


def test_worker_routes_take_only_a_live_workers_token(server):
    server.ws.add("p", 'tasks: [{key: a, type: python, entrypoint: "jobs:loop", parameters: {marker: data/m}}]')
    run_id = server.start("p")
    server.until(run_id, lambda r: r["compute"] and r["compute"]["state"] == "running")
    boot = server.pods.tokens[0]
    routes = [("POST", "/register"), ("GET", "/package"), ("POST", "/next"), ("POST", "/heartbeat"),
              ("POST", "/calls/x"), ("GET", "/calls/x/connections/y")]
    for method, path in routes:
        body = {"seq": 1} if method == "POST" and path not in ("/next", "/register") else {} if method == "POST" else None
        # the admin's session is worth nothing here, and the token shown in the Job worked once
        for headers in ({}, {"Authorization": f"Bearer {boot}"}, {"Authorization": "Bearer x"}):
            r = server.http.request(method, f"/api/worker{path}", json=body, headers=headers)
            assert r.status_code == 401, (path, headers, r.text)
    worker = server.application.state.executor.compute._groups[run_id].worker
    assert boot not in worker.token
    server.http.post(f"/api/runs/{run_id}/cancel").raise_for_status()


def test_workers_of_an_earlier_server_are_removed_first(server):
    server.pods.old = ["prooflix-run-old-1"]
    server.ws.add("p", 'tasks: [{key: a, type: python, entrypoint: "jobs:add", parameters: {a: 1, b: 2}}]')
    assert server.run("p")["status"] == "SUCCEEDED"
    assert server.pods.removed[0] == "prooflix-run-old-1"


def test_the_profile_comes_from_the_pipeline_or_the_largest_it_calls(server):
    server.ws.add("big", """
        compute: {profile: large, max_executors: 5}
        tasks: [{key: a, type: python, entrypoint: "jobs:add", parameters: {a: 1, b: 2}}]
    """)
    server.ws.add("calls", "tasks: [{key: a, type: pipeline, pipeline: big}]")
    server.ws.add("own", """
        compute: {profile: small}
        tasks: [{key: a, type: pipeline, pipeline: big}]
    """)
    server.ws.add("unknown", """
        compute: {profile: huge}
        tasks: [{key: a, type: python, entrypoint: "jobs:add", parameters: {a: 1, b: 2}}]
    """)
    pool = server.application.state.executor.compute

    def chosen(pid):
        return pool._choice(server.ws.workspace.load_all()[pid].spec)

    assert chosen("big") == chosen("calls") == ("large", 5)
    assert chosen("own") == ("small", None)
    run = server.run("unknown")
    assert run["error"] == "There is no compute profile 'huge': use small, large"


# ------------------------------------------------------------ settings and manifests (no server)
def test_local_is_the_default_and_a_bad_setup_is_refused(tmp_path, monkeypatch):
    for name in ("PROOFLIX_COMPUTE", "PROOFLIX_COMPUTE_CONFIG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PROOFLIX_HOME", str(tmp_path))
    assert Settings.from_env().compute == "local"
    monkeypatch.setenv("PROOFLIX_COMPUTE", "kubernetes")
    with pytest.raises(ComputeError, match="needs PROOFLIX_COMPUTE_NAMESPACE"):
        Settings.from_env()
    file = tmp_path / "c.json"
    file.write_text(json.dumps(config(tmp_path / "lake")))
    with pytest.raises(ComputeError, match="ReadWriteMany"):
        check("kubernetes", "ns", "img", file, tmp_path / "elsewhere")
    with pytest.raises(ComputeError, match="ReadWriteMany"):
        check("kubernetes", "ns", "img", file, None)
    check("kubernetes", "ns", "img", file, tmp_path / "lake" / "bank")
    with pytest.raises(ComputeError, match="local or kubernetes"):
        check("swarm", None, None, None, None)
    unsorted = config(tmp_path)
    unsorted["profiles"] = dict(reversed(unsorted["profiles"].items()))  # Helm sorts them by name
    assert list(ComputeConfig.model_validate(unsorted).profiles) == ["small", "large"]
    file.write_text(json.dumps(config(tmp_path, default_profile="none")))
    with pytest.raises(ComputeError, match="not one of the profiles"):
        check("kubernetes", "ns", "img", file, tmp_path)


def test_job_and_spark_settings(tmp_path):
    cfg = ComputeConfig.model_validate(config(tmp_path, spark_conf={"spark.x": "1"}, worker_service_account="w"))
    large, small = cfg.profiles["large"], cfg.profiles["small"]
    job = worker_job(cfg, name="n", run_id="r", profile=large, image="img", boot_token="t")
    pod = job["spec"]["template"]["spec"]
    assert job["spec"]["backoffLimit"] == 0 and pod["restartPolicy"] == "Never"  # Prooflix retries, not Kubernetes
    assert pod["automountServiceAccountToken"] is True and pod["serviceAccountName"] == "w"
    assert pod["containers"][0]["resources"]["limits"] == {"memory": "4Gi"}
    assert pod["containers"][0]["volumeMounts"][0]["mountPath"] == str(tmp_path)  # the same path everywhere
    alone = worker_job(cfg, name="n", run_id="r", profile=small, image="img", boot_token="t")
    assert alone["spec"]["template"]["spec"]["automountServiceAccountToken"] is False  # it creates no executors

    env = spark_env(large, 5, cfg, "ns", "img")
    conf = json.loads(env["PROOFLIX_SPARK_CONF"])
    assert env["PROOFLIX_SPARK_MASTER"].startswith("k8s://") and conf["spark.dynamicAllocation.maxExecutors"] == "5"
    assert conf["spark.executor.memory"] == "8192m" and conf["spark.executor.memoryOverhead"] == "2048m"
    tiny = large.model_copy(update={"executor": large.executor.model_copy(update={"memory": "1536Mi"})})
    conf_tiny = json.loads(spark_env(tiny, 5, cfg, "ns", "img")["PROOFLIX_SPARK_CONF"])
    assert conf_tiny["spark.executor.memoryOverhead"] == "640m"  # not 20%: too little for a small one
    assert conf["spark.delta.logStore.file.impl"].endswith("CreateOnceFileLogStore") and conf["spark.x"] == "1"
    assert conf["spark.authenticate"] == "true"
    assert spark_env(small, 0, cfg, "ns", "img")["PROOFLIX_SPARK_MASTER"] == "local[1]"
    template = executor_template(cfg, "r", "w")
    assert template["spec"]["automountServiceAccountToken"] is False
    assert template["metadata"]["labels"]["prooflix.io/role"] == "executor"


def test_pod_states_are_explained():
    def pod(phase, state=None, **status):
        return {"status": {"phase": phase, "containerStatuses": [{"state": state}] if state else [], **status}}

    assert pod_state(pod("Running", {"running": {}})).phase == "running"
    oom = pod_state(pod("Failed", {"terminated": {"reason": "OOMKilled", "exitCode": 137}}))
    assert oom.out_of_memory and oom.phase == "ended"
    assert pod_state(pod("Pending", {"waiting": {"reason": "ImagePullBackOff"}})).broken
    full = pod_state(pod("Pending", conditions=[{"type": "PodScheduled", "status": "False", "message": "Insufficient cpu"}]))
    assert "no machine has room yet: Insufficient cpu" in full.message


def test_the_kubernetes_launcher(tmp_path):
    class Api:
        def __init__(self):
            self.calls, self.pods = [], []

        def create(self, path, body):
            self.calls.append(("create", path, body["metadata"]["name"]))

        def delete(self, path):
            self.calls.append(("delete", path))

        def get(self, path):
            self.calls.append(("get", path))
            return {"items": self.pods if "/pods" in path else [{"metadata": {"name": "old"}}]}

    cfg = ComputeConfig.model_validate(config(tmp_path))
    api = Api()
    launcher = KubeLauncher(cfg, "compute", "img", client=api)
    launcher.start("n", "r", cfg.profiles["small"], "t")
    assert api.calls[-1] == ("create", "/apis/batch/v1/namespaces/compute/jobs", "n")
    assert launcher.state("n").phase == "missing" and launcher.gone("n")
    api.pods = [{"metadata": {"deletionTimestamp": "now"}, "status": {"phase": "Running"}}]
    api.pods[0]["metadata"]["name"] = "n-x"
    api.text = lambda path: f"{path.split('?')[0]}\nbye"
    assert launcher.last_words("n") == ["/api/v1/namespaces/compute/pods/n-x/log", "bye"]
    assert not launcher.gone("n")  # still stopping: it may write
    launcher.delete("n")
    assert api.calls[-1] == ("delete", "/apis/batch/v1/namespaces/compute/jobs/n")
    assert launcher.leftovers() == ["old"] and "instance%3Dtest" in api.calls[-1][1]


def test_outside_a_cluster_the_current_context_is_never_used(tmp_path, monkeypatch):
    monkeypatch.delenv("KUBERNETES_SERVICE_HOST", raising=False)
    launcher = KubeLauncher(ComputeConfig.model_validate(config(tmp_path)), "ns", "img")
    with pytest.raises(ComputeError, match="kube_context"):
        launcher.client


def test_a_stopping_server_removes_workers_at_once(server):
    server.ws.add("p", 'tasks: [{key: a, type: python, entrypoint: "jobs:stubborn", parameters: {marker: data/pids}}]')
    run_id = server.start("p")
    server.until(run_id, lambda r: (server.lake_dir / "pids").exists())
    app = server.application
    began = time.time()
    loop = app.state.executor._active[run_id].get_loop()
    asyncio.run_coroutine_threadsafe(app.state.executor.shutdown(), loop).result(20)
    assert time.time() - began < 5
    assert all(p.poll() is not None for p in server.pods.started.values())
    assert server.get(run_id)["status"] == "CANCELLED"


def test_a_spark_context_that_is_still_starting_gives_no_progress(monkeypatch):
    from types import SimpleNamespace

    from prooflix import worker

    starting = SimpleNamespace(SparkContext=SimpleNamespace(_active_spark_context=SimpleNamespace()))
    monkeypatch.setitem(sys.modules, "pyspark", starting)
    assert worker._progress() == {}


def test_the_top_run_shows_the_compute_its_sub_pipeline_uses(server):
    server.ws.add("child", """
        tasks: [{key: a, type: python, entrypoint: "jobs:add", parameters: {a: 1, b: 2}}]
    """)
    server.ws.add("top", "tasks: [{key: sub, type: pipeline, pipeline: child}]")
    run = server.run("top")
    assert run["status"] == "SUCCEEDED"
    assert run["compute"]["worker"].startswith("prooflix-run-")
