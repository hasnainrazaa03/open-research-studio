"""Running the app in its own container (compose.yaml): run containers see the right host paths, the worker image is
built when missing, weaker sandboxes are labelled honestly, and every response carries the hardening headers.

The container itself is checked end to end by scripts/compose_check.sh (it needs Docker and builds the images).
"""
from __future__ import annotations

import dataclasses
import json
import subprocess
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
    assert seen["server_header"] is False and seen["proxy_headers"] is True
    assert seen["forwarded_allow_ips"] == settings.trusted_proxies


def test_image_build_context_leaves_out_data_and_secrets():
    ignored = {ln.strip() for ln in (REPO_ROOT / ".dockerignore").read_text().splitlines()}
    assert {".env", "data/", "**/.venv/", "**/node_modules/", ".git/"} <= ignored
