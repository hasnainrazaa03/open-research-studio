"""Running the app in its own container (compose.yaml): run containers see the right host paths, the worker image is
built when missing, weaker sandboxes are labelled honestly, and every response carries the hardening headers.

The container itself is checked end to end by scripts/compose_check.sh (it needs Docker and builds the images).
"""
from __future__ import annotations

import dataclasses
import sys
import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path

import pytest

from app.config import REPO_ROOT, settings
from app.services.execution import sandbox as sb

VOLUME = "/var/lib/docker/volumes/open-research-studio_ors-data/_data"


@pytest.fixture(autouse=True)
def _fresh_state(monkeypatch):
    monkeypatch.setattr(sb, "_host_dir_cache", None)
    monkeypatch.setattr(sb.DockerBackend, "_cache", None)
    monkeypatch.setattr(sb.WorkerImageBuild, "_thread", None)
    monkeypatch.setattr(sb.WorkerImageBuild, "_failed", None)


def _in_container(monkeypatch, mounts: list[dict] | None, image_present: bool = True):
    """Pretend the app runs in a container whose mounts Docker describes as ``mounts``."""
    monkeypatch.setattr(sb, "in_container", lambda: True)
    monkeypatch.setattr(sb, "_own_container_id", lambda: "a" * 64)
    monkeypatch.setattr(sb, "_docker_cli", lambda: "/usr/local/bin/docker")

    def quiet(cmd, timeout=10):
        if cmd[1:3] == ["image", "inspect"]:
            return subprocess.CompletedProcess(cmd, 0 if image_present else 1, "sha256:abc|2026-12-07|PYTHON_VERSION=3.12.16;", "")
        if cmd[1] == "inspect":
            return subprocess.CompletedProcess(cmd, 0 if mounts is not None else 1, json.dumps(mounts or []), "")
        if cmd[1] == "info":
            return subprocess.CompletedProcess(cmd, 0, "29.4.3\n", "")
        if cmd[1:3] == ["image", "ls"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return None

    monkeypatch.setattr(sb, "_quiet", quiet)


def test_on_the_host_run_containers_mount_the_data_folder_itself(monkeypatch):
    monkeypatch.setattr(sb, "in_container", lambda: False)
    assert sb.host_data_dir() == (settings.data_dir.resolve(), "")
    job = settings.jobs_dir / "j1"
    assert sb.host_path(job) == job.resolve()


def test_in_a_container_run_containers_mount_the_volume_by_its_host_path(monkeypatch):
    data = settings.data_dir.resolve()
    _in_container(monkeypatch, [
        {"Type": "bind", "Source": "/var/run/docker.sock", "Destination": "/var/run/docker.sock"},
        {"Type": "volume", "Source": "/var/lib/docker/volumes/other/_data", "Destination": str(data.parent)},
        {"Type": "volume", "Source": VOLUME, "Destination": str(data)},  # the most specific mount wins
    ])
    assert sb.host_data_dir() == (Path(VOLUME), "")
    job = settings.jobs_dir / "abc123"
    cmd = sb.DockerBackend().command(job, ["code/main.py"], sb.Limits(), "ors-abc123")
    assert f"{VOLUME}/jobs/abc123/inputs:/job/inputs:ro" in cmd
    assert f"{VOLUME}/jobs/abc123/outputs:/job/outputs:rw" in cmd
    assert not any(str(data) in part for part in cmd if ":/job/" in part)
    assert sb.DockerBackend().status(refresh=True)["state"] == "ready"


def test_in_a_container_without_a_volume_docker_is_not_used(monkeypatch):
    _in_container(monkeypatch, [{"Type": "bind", "Source": "/var/run/docker.sock", "Destination": "/var/run/docker.sock"}])
    host, why = sb.host_data_dir()
    assert host is None and "not on a Docker volume" in why
    st = sb.DockerBackend().status(refresh=True)
    assert st["state"] == "unusable_path" and not st["available"] and "ORS_HOST_DATA_DIR" in st["reason"]
    res = sb.DockerBackend().run(settings.jobs_dir / "nope", ["code/main.py"], sb.Limits())
    assert res.setup_error and "cannot see the app's files" in res.setup_error


def test_the_host_path_can_be_given_explicitly(monkeypatch):
    monkeypatch.setattr(sb, "settings", dataclasses.replace(settings, host_data_dir="/srv/ors/data"))
    assert sb.host_path(settings.jobs_dir / "j2") == Path("/srv/ors/data/jobs/j2")


def test_installations_in_containers_label_their_containers_apart(monkeypatch):
    monkeypatch.setattr(sb, "settings", dataclasses.replace(settings, host_data_dir="/var/lib/docker/volumes/a/_data"))
    a = sb._owner_id()
    monkeypatch.setattr(sb, "settings", dataclasses.replace(settings, host_data_dir="/var/lib/docker/volumes/b/_data"))
    assert sb._owner_id() != a


def test_a_socket_the_app_may_not_use_is_explained(monkeypatch):
    _in_container(monkeypatch, [])

    def quiet(cmd, timeout=10):
        if cmd[1] == "info":
            return subprocess.CompletedProcess(cmd, 1, "", "permission denied while trying to connect to the Docker daemon socket")
        return subprocess.CompletedProcess(cmd, 1, "", "")

    monkeypatch.setattr(sb, "_quiet", quiet)
    st = sb.DockerBackend().status(refresh=True)
    assert st["state"] == "not_running" and "permission denied" in st["reason"]


def test_separate_process_does_not_claim_a_network_block_it_cannot_make(monkeypatch):
    # Inside an unprivileged container, `unshare --net` is refused: the run must not try it, and the label must say
    # that the network is not blocked.
    monkeypatch.setattr(sb.ProcessBackend, "_unshare_ok", None)
    monkeypatch.setattr(sb.sys, "platform", "linux")
    monkeypatch.setattr(sb.shutil, "which", lambda name: "/usr/bin/unshare")
    monkeypatch.setattr(sb, "_quiet", lambda cmd, timeout=10: subprocess.CompletedProcess(
        cmd, 1, "", "unshare: unshare failed: Operation not permitted"))
    backend = sb.ProcessBackend()
    assert backend._unshare() is None
    info = backend.info(sb.Limits())
    assert info.network_blocked is False and "not blocked" in info.description


def test_worker_image_is_built_once_when_missing_and_a_failure_is_explained(monkeypatch):
    monkeypatch.setattr(sb, "settings", dataclasses.replace(settings, worker_autobuild=True, docker_image=""))
    release = threading.Event()
    calls: list[list[str]] = []

    def fake_run(cmd, **_kw):
        calls.append(cmd)
        release.wait(10)
        return subprocess.CompletedProcess(cmd, 1, "#5 [2/3] RUN pip install\n", "ERROR: network is unreachable\n")

    monkeypatch.setattr(sb.subprocess, "run", fake_run)
    docker = sb.DockerBackend()
    assert sb.WorkerImageBuild.state(docker)["state"] == "building"
    assert sb.WorkerImageBuild.state(docker)["state"] == "building"  # still the same build
    release.set()
    sb.WorkerImageBuild._thread.join(10)
    assert len(calls) == 1
    cmd = calls[0]
    assert cmd[1] == "build" and docker.image() in cmd and str(sb.WORKER_DIR) == cmd[-1]
    assert f"org.openresearchstudio.worker={docker.image().split(':')[1]}" in cmd
    failed = sb.WorkerImageBuild.state(docker)
    assert failed["state"] == "build_failed" and "network is unreachable" in failed["reason"]
    # Settings & privacy → Check isolation tries again at once.
    assert sb.WorkerImageBuild.state(docker, force=True)["state"] == "building"
    sb.WorkerImageBuild._thread.join(10)


def test_worker_image_is_not_built_unless_asked():
    assert settings.worker_autobuild is False  # on only in the container image (Dockerfile)
    assert sb.WorkerImageBuild.state(sb.DockerBackend()) is None


def test_hardening_headers(client):
    r = client.get("/api/health/live")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    page = client.get("/api/files/nope/content", headers={"accept": "text/html"})
    assert page.headers["content-type"].startswith("text/html")
    csp = page.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp and "unsafe-eval" not in csp
    assert "font-src 'self' data:" in csp  # the UI's build inlines small fonts as data: URLs


def test_production_server_settings(monkeypatch):
    import uvicorn

    from app import serve

    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw, app=app))
    serve.main()
    assert seen["app"] == "app.main:app" and seen["workers"] == 1 and "reload" not in seen
    assert seen["server_header"] is False
    assert seen["proxy_headers"] is False  # forwarded headers are applied by app/access.py, from trusted proxies only


def test_image_build_context_leaves_out_data_and_secrets():
    ignored = {ln.strip() for ln in (REPO_ROOT / ".dockerignore").read_text().splitlines()}
    assert {".env", "data/", "**/.venv/", "**/node_modules/", ".git/"} <= ignored


def _docker_state(monkeypatch, state: str, available: bool = False):
    monkeypatch.setattr(sb.DockerBackend, "status", lambda self, refresh=False: {
        "available": available, "state": state, "reason": f"(docker is {state})", "image": "ors-worker:x",
        "custom_image": False})


@pytest.mark.parametrize("state", ["building", "image_missing", "build_failed", "unusable_path"])
def test_no_separate_process_while_docker_is_reachable(monkeypatch, state):
    # Code in a separate process runs as the server's user; if that user can reach Docker (the app's container has
    # the host's socket), the code could control the host. So nothing runs until Docker isolation is ready.
    _docker_state(monkeypatch, state)
    monkeypatch.setattr(sb.MacSandboxBackend, "available", lambda self: False)
    assert not sb.BACKENDS["process"].available()
    for origin in ("system", "template", "uploaded"):
        sel = sb.select_backend(origin)
        assert sel.backend is None, origin
    assert "not be isolated from Docker" in sb.select_backend("system").reason
    from app.services.execution.runner import run_system_script

    out = run_system_script("profile_dataset.py", [], {"path": "inputs/x.csv"}, timeout_s=10)
    assert not out["ok"] and out["error"]["type"] == "sandbox_unavailable" and "Docker" in out["error"]["hint"]


def test_separate_process_is_used_when_docker_is_out_of_reach(monkeypatch):
    _docker_state(monkeypatch, "not_running")
    monkeypatch.setattr(sb.MacSandboxBackend, "available", lambda self: False)
    assert sb.BACKENDS["process"].available()
    assert sb.select_backend("template").backend is sb.BACKENDS["process"]


def test_isolation_probe_notices_a_reachable_docker_socket():
    import socket
    import tempfile

    from app.services.execution.runner import run_system_script

    short = Path(tempfile.mkdtemp(prefix="ors-", dir="/tmp"))  # unix socket paths are limited to ~100 characters
    path = str(short / "docker.sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(4)
    try:
        args = {"backend": "process", "projects_dir": "/nonexistent", "home": None, "write_probe": "/nonexistent/x",
                "data_dir": "/nonexistent", "secret_names": [], "docker_sockets": [path, str(short / "missing.sock")]}
        out = run_system_script("isolation_probe.py", [], args, timeout_s=30, backend=sb.BACKENDS["process"])
        docker = next(c for c in out["result"]["checks"] if c["key"] == "docker")
        assert docker["blocked"] is False and path in docker["detail"]
        args["docker_sockets"] = [str(short / "missing.sock")]
        out = run_system_script("isolation_probe.py", [], args, timeout_s=30, backend=sb.BACKENDS["process"])
        assert next(c for c in out["result"]["checks"] if c["key"] == "docker")["blocked"] is True
    finally:
        server.close()
        Path(path).unlink(missing_ok=True)
        short.rmdir()


NOT_DUMPABLE_SCENARIO = r"""
import json, sys, tempfile
from pathlib import Path
from app.main import _not_dumpable
from app.services.execution import sandbox as sb
from app.services.execution.runner import run_system_script

# /proc/<pid>/environ shows the environment a process started with (where a server's API keys are). The stand-in key
# is a variable only this process started with (its name is unique to this test).
name = sys.argv[1]
assert name.encode() + b"=" in Path("/proc/self/environ").read_bytes()
sb.ProcessBackend._unshare_ok = (None,)  # a plain child process of this one
args = {"backend": "process", "projects_dir": "/nonexistent", "home": None, "write_probe": "/nonexistent/x",
        "data_dir": "/nonexistent", "secret_names": [name], "docker_sockets": []}

def blocked():
    out = run_system_script("isolation_probe.py", [], args, timeout_s=30, backend=sb.BACKENDS["process"])
    return next(c for c in out["result"]["checks"] if c["key"] == "secrets")["blocked"]

before = blocked()
_not_dumpable()
print(json.dumps({"before": before, "after": blocked()}))
"""


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc and prctl are Linux only")
def test_runs_cannot_read_the_servers_environment_once_it_is_not_dumpable(tmp_path):
    # In a fresh process: this test process may already be non-dumpable (the app's startup made it so).
    name = f"ORS_TEST_STAND_IN_KEY_{os.getpid()}_{tmp_path.name[-6:].upper()}"
    env = dict(os.environ) | {"ORS_DATA_DIR": str(tmp_path), "ORS_SEED_SAMPLES": "false", name: "not-a-real-key"}
    r = subprocess.run([sys.executable, "-c", NOT_DUMPABLE_SCENARIO, name], cwd=REPO_ROOT / "backend", env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    seen = json.loads(r.stdout.strip().splitlines()[-1])
    assert seen == {"before": False, "after": True}  # the probe could read it before, and cannot after


def test_head_requests_and_no_api_doc_pages(client):
    assert client.head("/api/health/live").status_code == 200
    for path in ("/docs", "/redoc"):
        assert "swagger" not in client.get(path).text.lower() and "redoc.standalone" not in client.get(path).text
    assert client.get("/openapi.json").status_code == 200


def test_helper_commands_get_no_secrets(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-not-a-real-key-123456")
    monkeypatch.setenv("ORS_PASSWORD", "not-a-real-password")
    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    env = sb.cli_env()
    assert "ANTHROPIC_API_KEY" not in env and "ORS_PASSWORD" not in env and env["DOCKER_HOST"].startswith("unix://")
    seen = {}
    monkeypatch.setattr(sb.subprocess, "run", lambda cmd, **kw: seen.update(kw) or subprocess.CompletedProcess(cmd, 0, "", ""))
    sb._quiet(["docker", "info"])
    assert "ANTHROPIC_API_KEY" not in seen["env"]
