"""Operating the app: readiness, the request log and its secret masking, storage use, and backup → restore into a
working workspace (python -m app.backup)."""
from __future__ import annotations

import dataclasses
import io
import json
import logging
import os
import sqlite3
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from app import backup, logs, ops
from app.backup import BackupError
from app.config import REPO_ROOT, settings
from app.schema import head_revision

ASSET = Path(__file__).resolve().parents[1] / "app" / "samples" / "assets" / "district_indicators.csv"


@pytest.fixture(scope="module")
def project(client):
    """A dataset project with an uploaded file and a note, so a backup has something to keep."""
    p = client.post("/api/projects", json={"kind": "dataset", "title": "Backup me"}).json()
    with ASSET.open("rb") as f:
        r = client.post(f"/api/projects/{p['id']}/files", data={"role": "data", "process": "false"},
                        files={"file": ("district_indicators.csv", f, "text/csv")})
    assert r.status_code in (200, 201), r.text
    client.post(f"/api/projects/{p['id']}/notes", json={"body": "why I kept the 999 codes out"})
    yield p
    client.delete(f"/api/projects/{p['id']}")


# --- readiness ---------------------------------------------------------------------------------------------------------

def test_ready_when_database_folder_and_disk_are_fine(client):
    r = client.get("/api/health/ready")
    assert r.status_code == 200
    assert r.json() == {"status": "ready", "checks": {"database": "ok", "data_folder": "ok", "disk_space": "ok"}}
    assert client.head("/api/health/ready").status_code == 200


def test_not_ready_says_what_failed_and_nothing_more(client, monkeypatch):
    monkeypatch.setattr(ops, "settings", dataclasses.replace(settings, min_free_mb=10**12))
    r = client.get("/api/health/ready")
    assert r.status_code == 503 and r.json()["status"] == "not_ready" and r.json()["checks"]["disk_space"] == "low"
    assert str(settings.data_dir) not in r.text  # names what failed, never paths or sizes


# --- logs ------------------------------------------------------------------------------------------------------------

def test_request_log_has_the_route_not_the_query_or_body(client, project, caplog):
    caplog.set_level(logging.INFO, logger="ors.request")
    r = client.get(f"/api/datasets/{project['id']}?q=private+search+terms", headers={"x-request-id": "abc-123"})
    assert r.headers["x-request-id"] == "abc-123"
    rec = [x for x in caplog.records if x.name == "ors.request"][-1]
    f = rec.fields
    assert f["route"] == "/api/datasets/{project_id}" and f["method"] == "GET" and f["status"] == 200
    assert f["request_id"] == "abc-123" and f["ms"] >= 0 and f["bytes"] > 0 and f["client"] == "127.0.0.1"
    line = logs.JsonFormatter().format(rec)
    assert "private" not in line and project["id"] not in line
    bad = client.get("/api/workspace", headers={"x-request-id": "x" * 200 + "\n"})
    assert len(bad.headers["x-request-id"]) == 16  # a new id instead of the one that was not sensible


def test_successful_health_checks_are_not_logged(client, caplog):
    caplog.set_level(logging.INFO, logger="ors.request")
    client.get("/api/health/live")
    client.get("/api/health/ready")
    assert not [r for r in caplog.records if r.name == "ors.request"]


def test_secrets_never_reach_the_log(monkeypatch):
    monkeypatch.setattr(logs, "_SECRETS", ["hunter2-very-secret"])
    rec = logging.LogRecord("ors", logging.ERROR, __file__, 1, "call failed: key=%s and %s", (
        "hunter2-very-secret", "sk-ant-api03-ABCDEFGHIJKLMNOP"), None)
    for fmt in (logs.JsonFormatter(), logs.TextFormatter()):
        out = fmt.format(rec)
        assert "hunter2" not in out and "ABCDEFGHIJ" not in out and out.count("[redacted]") == 2
    assert json.loads(logs.JsonFormatter().format(rec))["level"] == "error"


def test_secret_values_come_from_key_like_variables(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-not-shaped-like-anthropic-123")
    monkeypatch.setenv("SOME_SERVICE_TOKEN", "tok-1234567")
    monkeypatch.setenv("ORS_PORT", "8000")
    values = logs._secret_values()
    assert "sk-not-shaped-like-anthropic-123" in values and "tok-1234567" in values and "8000" not in values


# --- storage ---------------------------------------------------------------------------------------------------------

def test_storage_use_by_project(client, project):
    s = client.get("/api/storage").json()
    mine = next(p for p in s["projects"] if p["id"] == project["id"])
    assert mine["title"] == "Backup me" and mine["files_bytes"] >= ASSET.stat().st_size
    assert s["total_bytes"] >= s["database_bytes"] + s["projects_bytes"] > 0
    assert s["disk"]["free_bytes"] > 0 and s["low_disk"] is False
    assert s["location"] == ops._location()  # the folder, or the volume when the app runs in a container


# --- backups ---------------------------------------------------------------------------------------------------------

def test_backup_restores_into_a_working_workspace(client, project, tmp_path):
    out = backup.create(tmp_path / "b.tar.gz")
    assert out["counts"]["projects"] >= 1 and out["files"] >= 1 and out["schema_revision"] == head_revision()
    assert oct((tmp_path / "b.tar.gz").stat().st_mode & 0o777) == "0o600"
    with tarfile.open(tmp_path / "b.tar.gz") as tar:
        names = tar.getnames()
    assert "studio.db" in names and names[-1] == "manifest.json"
    assert not any(n.startswith(("jobs/", "backups/")) or ".access-password" in n or ".secret-key" in n for n in names)
    assert backup.verify(tmp_path / "b.tar.gz")["files"] == out["files"]

    restored = tmp_path / "restored"
    r = backup.restore(tmp_path / "b.tar.gz", restored)
    assert r["schema_revision"] == head_revision() and r["counts"] == out["counts"]
    # A server started on the restored folder shows the project, its file and its note.
    script = f"""
import json
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 1)) as c:
    st = c.get("/api/datasets/{project['id']}").json()
    data = next(f for f in st["files"] if f["role"] == "data")
    content = c.get("/api/files/" + data["id"] + "/content")
    notes = c.get("/api/projects/{project['id']}/notes").json()
    notes = notes.get("notes", notes) if isinstance(notes, dict) else notes
    print(json.dumps({{"title": st["project"]["title"], "bytes": len(content.content),
                       "status": content.status_code, "notes": [n["body"] for n in notes]}}))
"""
    env = os.environ | {"ORS_DATA_DIR": str(restored), "ORS_SEED_SAMPLES": "false"}
    run = subprocess.run([sys.executable, "-c", script], cwd=REPO_ROOT / "backend", env=env, capture_output=True,
                         text=True, timeout=120)
    assert run.returncode == 0, run.stderr[-3000:]
    seen = json.loads(run.stdout.strip().splitlines()[-1])
    assert seen == {"title": "Backup me", "bytes": ASSET.stat().st_size, "status": 200,
                    "notes": ["why I kept the 999 codes out"]}


def test_restore_never_overwrites_a_workspace(tmp_path, project):
    backup.create(tmp_path / "b.tar.gz")
    target = tmp_path / "busy"
    target.mkdir()
    (target / "studio.db").write_text("someone's work")
    with pytest.raises(BackupError, match="not empty"):
        backup.restore(tmp_path / "b.tar.gz", target)
    assert (target / "studio.db").read_text() == "someone's work"


def _rewrite(src: Path, dst: Path, change) -> None:
    """Copy an archive, letting ``change(name, bytes)`` alter or drop members (returns bytes or None)."""
    with tarfile.open(src) as a, tarfile.open(dst, "w:gz") as b:
        for m in a:
            data = a.extractfile(m).read() if m.isreg() else b""
            new = change(m.name, data)
            if new is None:
                continue
            m.size = len(new)
            b.addfile(m, io.BytesIO(new))


def test_a_damaged_or_incomplete_archive_is_refused(tmp_path, project):
    good = tmp_path / "b.tar.gz"
    backup.create(good)
    flipped = tmp_path / "flipped.tar.gz"
    _rewrite(good, flipped, lambda n, d: (d[:-1] + bytes([d[-1] ^ 1])) if n.startswith("projects/") and d else d)
    with pytest.raises(BackupError, match="does not match its manifest"):
        backup.verify(flipped)
    truncated = tmp_path / "truncated.tar.gz"
    truncated.write_bytes(good.read_bytes()[: good.stat().st_size // 2])
    with pytest.raises(BackupError):
        backup.verify(truncated)
    no_manifest = tmp_path / "no-manifest.tar.gz"
    _rewrite(good, no_manifest, lambda n, d: None if n == "manifest.json" else d)
    with pytest.raises(BackupError, match="no manifest"):
        backup.restore(no_manifest, tmp_path / "x")
    assert not any((tmp_path / "x").iterdir())  # nothing was put in place


@pytest.mark.parametrize("evil", ["../escape.txt", "/etc/evil", "projects/../../escape", "jobs/x", "link"])
def test_an_archive_cannot_write_outside_the_folder(tmp_path, evil):
    arch = tmp_path / "evil.tar.gz"
    with tarfile.open(arch, "w:gz") as t:
        if evil == "link":
            ti = tarfile.TarInfo("projects/p/link")
            ti.type, ti.linkname = tarfile.SYMTYPE, "/etc/passwd"
            t.addfile(ti)
        else:
            t.addfile(tarfile.TarInfo(evil), io.BytesIO(b""))
    with pytest.raises(BackupError):
        backup.restore(arch, tmp_path / "target")
    assert not (tmp_path / "escape.txt").exists() and not (tmp_path.parent / "escape").exists()


def test_an_archive_from_a_newer_version_is_refused(tmp_path, project):
    good = tmp_path / "b.tar.gz"
    backup.create(good)
    newer = tmp_path / "newer.tar.gz"

    def bump(name, data):
        if name != "manifest.json":
            return data
        m = json.loads(data)
        m["schema_revision"] = "9999"
        return json.dumps(m).encode()

    _rewrite(good, newer, bump)
    with pytest.raises(BackupError, match="newer version"):
        backup.restore(newer, tmp_path / "t")
    assert not (tmp_path / "t" / "studio.db").exists()


def test_backup_command_line(tmp_path, project):
    env = os.environ | {"ORS_DATA_DIR": str(settings.data_dir), "ORS_SEED_SAMPLES": "false"}
    run = lambda *a: subprocess.run([sys.executable, "-m", "app.backup", *a], cwd=REPO_ROOT / "backend", env=env,
                                    capture_output=True, text=True, timeout=120)
    made = run("create", str(tmp_path / "cli.tar.gz"))
    assert made.returncode == 0 and "Backed up" in made.stdout and "somewhere other than" in made.stdout
    assert run("verify", str(tmp_path / "cli.tar.gz")).stdout.startswith("OK:")
    refused = run("restore", str(tmp_path / "cli.tar.gz"), "--data-dir", str(settings.data_dir))
    assert refused.returncode == 1 and "not empty" in refused.stderr
    done = run("restore", str(tmp_path / "cli.tar.gz"), "--data-dir", str(tmp_path / "new"))
    assert done.returncode == 0 and "Restored" in done.stdout
    assert sqlite3.connect(tmp_path / "new" / "studio.db").execute("SELECT count(*) FROM projects").fetchone()[0] >= 1
