"""The Docker sandbox, verified against a real container: isolation, limits, versions, cleanup, and fallbacks.

Skipped when Docker is not running or the worker image for this version is not built (make worker-image).
The checks that need no Docker (the image recipe and its pins) always run.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app.config import REPO_ROOT, settings
from app.services.execution.runner import execute, explain_failure, new_job_dir
from app.services.execution.sandbox import (BACKENDS, OWNER_LABEL, SESSION_ID, SESSION_LABEL, DockerBackend, Limits,
                                            _owner_id, cleanup_containers, expected_worker_image)

DOCKER = BACKENDS["docker"]
needs_docker = pytest.mark.skipif(not DOCKER.available(), reason="Docker or the worker image is not available")


def _run(code: str, limits: Limits | None = None, origin: str = "template"):
    job = new_job_dir("test")
    (job / "code" / "main.py").write_text(code)
    (job / "inputs" / "data.csv").write_text("a,b\n1,2\n")
    sel, res = execute(job, origin, limits=limits)
    out = job / "outputs" / "r.json"
    data = json.loads(out.read_text()) if out.is_file() else None
    shutil.rmtree(job, ignore_errors=True)
    return sel, res, data


def test_image_tag_matches_build_script():
    tag = subprocess.run([str(REPO_ROOT / "scripts" / "build-worker.sh"), "--print-tag"], capture_output=True,
                         text=True, check=True).stdout.strip()
    assert tag == expected_worker_image()


def test_worker_requirements_match_the_lock():
    r = subprocess.run([sys.executable, str(REPO_ROOT / "backend" / "scripts" / "worker_requirements.py"), "--check"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    text = (REPO_ROOT / "worker" / "requirements.txt").read_text()
    assert "--hash=sha256:" in text and "pandas==" in text


@needs_docker
def test_container_isolation(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-not-a-real-key-123456")
    secret = settings.data_dir / "secret.txt"
    secret.write_text("top secret")
    code = f"""
import errno, json, os, socket, subprocess
r = {{}}
s = socket.socket(); s.settimeout(2)
try:
    s.connect(("192.0.2.1", 9)); r["net"] = "open"
except OSError as e:
    r["net"] = e.errno
def write(p):
    try:
        open(p, "w").write("x"); return "ok"
    except OSError as e:
        return e.errno
r["root"] = write("/escape.txt"); r["code"] = write("code/x.py"); r["inputs"] = write("inputs/x.csv")
r["outputs"] = write("outputs/x.txt"); r["tmp"] = write("/tmp/x.sh")
os.chmod("/tmp/x.sh", 0o755)
try:
    subprocess.run(["/tmp/x.sh"]); r["exec_tmp"] = "ok"
except OSError as e:
    r["exec_tmp"] = e.errno
try:
    open({str(secret)!r}).read(); r["host_file"] = "ok"
except OSError as e:
    r["host_file"] = e.errno
r["uid"] = os.getuid()
r["key_visible"] = any("sk-ant" in v for v in os.environ.values()) or "ANTHROPIC_API_KEY" in os.environ
r["memory"] = open("/sys/fs/cgroup/memory.max").read().strip()
r["pids"] = open("/sys/fs/cgroup/pids.max").read().strip()
r["cpu"] = open("/sys/fs/cgroup/cpu.max").read().strip()
json.dump(r, open("outputs/r.json", "w"))
"""
    sel, res, r = _run(code)
    assert sel.backend.name == "docker", res
    assert res.exit_code == 0, res.stderr
    assert r["net"] == 101  # ENETUNREACH: no network at all
    assert r["root"] == r["code"] == r["inputs"] == 30  # EROFS: read-only
    assert r["outputs"] == "ok" and r["tmp"] == "ok"
    assert r["exec_tmp"] == 13  # EACCES: /tmp is mounted noexec
    assert r["host_file"] == 2  # ENOENT: the host's files are not mounted
    assert r["uid"] != 0 and r["key_visible"] is False
    assert r["memory"] == str(settings.run_memory_mb * 2**20) and r["pids"] == "128" and r["cpu"] == "100000 100000"


@needs_docker
def test_memory_limit_stops_the_container():
    sel, res, _ = _run("print('start')\nx = bytearray(600 * 2**20)\nx[::4096] = b'1' * len(x[::4096])\nprint('end')\n",
                       Limits(memory_mb=256))
    assert sel.backend.name == "docker"
    assert res.killed_reason == "memory limit of 256 MB exceeded", (res.exit_code, res.stderr)
    assert "start" in res.stdout and "end" not in res.stdout


@needs_docker
def test_time_limit_keeps_the_log():
    sel, res, _ = _run("print('[20,000 rows] Loaded data')\nwhile True:\n    pass\n", Limits(timeout_s=3))
    assert sel.backend.name == "docker"
    assert res.timed_out and res.killed_reason == "time limit of 3 s exceeded"
    assert "Loaded data" in res.stdout and res.duration_s < 15


@needs_docker
def test_process_limit_contains_a_fork_bomb():
    code = """
import json, threading, time
n = 0
try:
    for _ in range(400):
        threading.Thread(target=time.sleep, args=(5,), daemon=True).start(); n += 1
except RuntimeError:
    pass
json.dump({"started": n}, open("outputs/r.json", "w"))
"""
    _, res, r = _run(code)
    assert res.exit_code == 0, res.stderr
    assert r["started"] < 128


@needs_docker
def test_output_file_size_limit():
    job = new_job_dir("test")
    (job / "code" / "main.py").write_text("open('outputs/big.bin', 'wb').write(b'0' * 3 * 2**20)\n")
    _, res = execute(job, "template", limits=Limits(max_file_mb=1))
    assert res.exit_code != 0 and (job / "outputs" / "big.bin").stat().st_size <= 2**20
    assert "size limit" in explain_failure(res, job / "outputs")["message"]
    shutil.rmtree(job, ignore_errors=True)


@needs_docker
def test_library_versions_match_the_app():
    import numpy, pandas, scipy, sklearn, statsmodels  # noqa: E401, PLC0415

    code = ("import json, numpy, pandas, scipy, sklearn, statsmodels\n"
            "json.dump({m.__name__: m.__version__ for m in (numpy, pandas, scipy, sklearn, statsmodels)}, "
            "open('outputs/r.json', 'w'))\n")
    _, res, r = _run(code)
    assert res.exit_code == 0, res.stderr
    assert r == {m.__name__: m.__version__ for m in (numpy, pandas, scipy, sklearn, statsmodels)}


@needs_docker
def test_missing_image_falls_back_without_pulling(monkeypatch):
    """If the container cannot start (here: the image is gone), nothing is pulled from a registry, template code
    runs once more in the next sandbox, and uploaded code is reported as not run."""
    monkeypatch.setattr(DockerBackend, "image", staticmethod(lambda: "ors-worker:not-built-0000"))
    sel, res, _ = _run("import json; json.dump({}, open('outputs/r.json', 'w'))\n")
    assert sel.backend.name != "docker" and res.exit_code == 0
    DockerBackend._cache = None
    monkeypatch.setattr(DOCKER, "available", lambda: True)
    job = new_job_dir("test")
    (job / "code" / "main.py").write_text("print('hi')\n")
    sel, res = execute(job, "uploaded")
    assert sel.backend.name == "docker" and res.setup_error and "not-built-0000" in res.setup_error
    assert explain_failure(res, job / "outputs", uploaded=True)["type"] == "sandbox_unavailable"
    shutil.rmtree(job, ignore_errors=True)
    DockerBackend._cache = None


@needs_docker
def test_cleanup_removes_only_this_installations_leftovers():
    docker = shutil.which("docker") or "docker"
    image = expected_worker_image()

    def create(name: str, labels: dict) -> None:
        flags = [x for k, v in labels.items() for x in ("--label", f"{k}={v}")]
        subprocess.run([docker, "create", "--pull", "never", "--name", name, *flags, image, "true"], check=True,
                       capture_output=True)

    names = {"old": "ors-test-cleanup-old", "current": "ors-test-cleanup-current", "other": "ors-test-cleanup-other"}
    subprocess.run([docker, "rm", "-f", *names.values()], capture_output=True)
    create(names["old"], {OWNER_LABEL: _owner_id(), SESSION_LABEL: "earlier"})
    create(names["current"], {OWNER_LABEL: _owner_id(), SESSION_LABEL: SESSION_ID})
    create(names["other"], {OWNER_LABEL: "another-install", SESSION_LABEL: "earlier"})
    try:
        assert cleanup_containers() >= 1
        left = subprocess.run([docker, "ps", "-a", "--format", "{{.Names}}"], capture_output=True, text=True).stdout
        assert names["old"] not in left and names["current"] in left and names["other"] in left
    finally:
        subprocess.run([docker, "rm", "-f", *names.values()], capture_output=True)


@needs_docker
def test_isolation_check_reports_every_protection():
    from app.services.execution.selfcheck import check_isolation

    r = check_isolation()
    docker = next(x for x in r["results"] if x["backend"] == "docker")
    assert docker["ok"] and set(docker["used_for"]) == {"system", "template", "uploaded"}
    assert {c["key"] for c in docker["checks"]} == {"network", "write_outside", "read_projects", "read_home",
                                                     "secrets", "root"}
    assert all(c["blocked"] for c in docker["checks"]), docker["checks"]
    assert not list(Path(settings.data_dir).glob(".isolation-check-*"))
