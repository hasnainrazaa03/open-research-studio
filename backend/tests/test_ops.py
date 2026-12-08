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


# --- backups that cannot be complete fail cleanly; restores keep what they should ---------------------------------------

def _copy_data(tmp_path: Path) -> Path:
    """A copy of the test workspace to break things in (never the shared one)."""
    import shutil as sh

    from app.schema import backup_database

    d = tmp_path / "data"
    d.mkdir()
    backup_database(settings.db_path, d, "x").rename(d / "studio.db")
    sh.copytree(settings.projects_dir, d / "projects", symlinks=True)
    return d


def _leftovers(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def test_an_unreadable_file_fails_the_backup_and_leaves_nothing(tmp_path, project):
    d = _copy_data(tmp_path)
    victim = next((d / "projects" / project["id"] / "files").rglob("*.csv"))
    victim.chmod(0o000)
    if os.access(victim, os.R_OK):
        victim.chmod(0o444)
        pytest.skip("this user or filesystem ignores file permissions (e.g. root, or a shared folder)")
    try:
        with pytest.raises(BackupError, match="cannot be read") as err:
            backup.create(tmp_path / "out" / "b.tar.gz", data_dir=d)
        assert victim.name in str(err.value)
    finally:
        victim.chmod(0o444)
    assert _leftovers(tmp_path / "out") == []


def test_a_file_the_database_needs_but_is_gone_fails_the_backup(tmp_path, project):
    d = _copy_data(tmp_path)
    victim = next((d / "projects" / project["id"] / "files").rglob("*.csv"))
    victim.chmod(0o644)
    victim.unlink()
    with pytest.raises(BackupError, match="missing from the data folder"):
        backup.create(tmp_path / "out" / "b.tar.gz", data_dir=d)
    assert _leftovers(tmp_path / "out") == []


def test_a_failure_midway_leaves_no_partial_archive(tmp_path, project, monkeypatch):
    d = _copy_data(tmp_path)
    real = tarfile.TarFile.addfile
    calls = {"n": 0}

    def disk_full(self, ti, fileobj=None):
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError(28, "No space left on device")
        return real(self, ti, fileobj)

    monkeypatch.setattr(tarfile.TarFile, "addfile", disk_full)
    with pytest.raises(OSError):
        backup.create(tmp_path / "out" / "b.tar.gz", data_dir=d)
    assert _leftovers(tmp_path / "out") == []  # no .partial file, no temporary database copy


def test_a_backup_that_would_not_fit_is_refused_before_it_starts(tmp_path, project, monkeypatch):
    import collections

    monkeypatch.setattr(backup.shutil, "disk_usage", lambda p: collections.namedtuple("u", "total used free")(1, 1, 10))
    with pytest.raises(BackupError, match="Not enough free space"):
        backup.create(tmp_path / "out" / "b.tar.gz")
    assert _leftovers(tmp_path / "out") == []


def test_runs_in_progress_are_restored_as_not_finished_without_partial_outputs(tmp_path, project):
    d = _copy_data(tmp_path)
    con = sqlite3.connect(d / "studio.db")
    con.execute("INSERT INTO runs (id, project_id, kind, title, status, mode, code_origin, sandbox, inputs, "
                "plan_snapshot, plan_hash, code, command, environment, params, logs, outputs, interpretation, "
                "comparison, provider, citations, limitations, error, created_at) VALUES ('inflight0001', ?, "
                "'analysis', 'Run', 'running', 'executed', 'template', '{}', '[]', '{}', '', '', '', '{}', '{}', "
                "'', '{}', '{}', '{}', '{}', '[]', '[]', '{}', '2026-12-07')", (project["id"],))
    con.commit()
    con.close()
    partial_out = d / "projects" / project["id"] / "runs" / "inflight0001" / "outputs" / "half.csv"
    partial_out.parent.mkdir(parents=True)
    partial_out.write_text("a,b\n1,")
    out = backup.create(tmp_path / "b.tar.gz", data_dir=d)
    assert out["unfinished_runs"] == 1
    with tarfile.open(tmp_path / "b.tar.gz") as tar:
        assert not any("inflight0001" in n for n in tar.getnames())
    backup.restore(tmp_path / "b.tar.gz", tmp_path / "r")
    status, error = sqlite3.connect(tmp_path / "r" / "studio.db").execute(
        "SELECT status, error FROM runs WHERE id = 'inflight0001'").fetchone()
    assert status == "failed" and "still in progress when the backup was made" in error
    assert sqlite3.connect(d / "studio.db").execute(
        "SELECT status FROM runs WHERE id = 'inflight0001'").fetchone() == ("running",)  # the live database untouched


def test_restore_keeps_originals_read_only_and_tolerates_finder_files(tmp_path, project):
    backup.create(tmp_path / "b.tar.gz")
    target = tmp_path / "r"
    target.mkdir()
    (target / ".DS_Store").write_bytes(b"\0")
    backup.restore(tmp_path / "b.tar.gz", target)
    original = next((target / "projects" / project["id"] / "files").rglob("*.csv"))
    assert oct(original.stat().st_mode & 0o777) == "0o444"


def test_an_unreadable_archive_says_so_not_that_it_is_damaged(tmp_path, project):
    arch = tmp_path / "b.tar.gz"
    backup.create(arch)
    arch.chmod(0o000)
    if os.access(arch, os.R_OK):
        arch.chmod(0o600)
        pytest.skip("this user or filesystem ignores file permissions (e.g. root, or a shared folder)")
    try:
        with pytest.raises(BackupError, match="cannot be read by this user") as err:
            backup.restore(arch, tmp_path / "r")
        assert "chmod a+r" in str(err.value) and "damaged" not in str(err.value)
    finally:
        arch.chmod(0o600)


def test_a_restore_that_cannot_be_upgraded_leaves_the_folder_empty(tmp_path, project):
    good = tmp_path / "b.tar.gz"
    backup.create(good)
    broken = tmp_path / "broken.tar.gz"

    def old_db(name, data):
        if name != "studio.db":
            return data
        db = tmp_path / "old.db"
        db.write_bytes(data)
        con = sqlite3.connect(db)
        con.execute("DROP TABLE alembic_version")
        con.execute("ALTER TABLE notes DROP COLUMN ref_kind")  # an old database this version cannot adopt
        con.commit()
        con.close()
        return db.read_bytes()

    _rewrite(good, broken, old_db)
    m_changed = tmp_path / "broken2.tar.gz"

    def fix_manifest(name, data):
        if name != "manifest.json":
            return data
        m = json.loads(data)
        import hashlib

        db = (tmp_path / "old.db").read_bytes()
        m["files"]["studio.db"] = {"size": len(db), "sha256": hashlib.sha256(db).hexdigest()}
        m["schema_revision"] = None
        return json.dumps(m).encode()

    _rewrite(broken, m_changed, fix_manifest)
    with pytest.raises(BackupError, match="left empty again"):
        backup.restore(m_changed, tmp_path / "t")
    assert _leftovers(tmp_path / "t") == []


# --- logs: the request id reaches the person and the log ------------------------------------------------------------

def test_an_unexpected_error_is_logged_once_with_the_id_the_person_sees(client, monkeypatch, caplog):
    from app.routers import projects as projects_router

    caplog.set_level(logging.INFO)
    monkeypatch.setattr(projects_router, "storage_use", lambda: 1 / 0)
    r = client.get("/api/storage")
    rid = r.headers["x-request-id"]
    assert r.status_code == 500 and rid in r.json()["error"]["hint"] and r.json()["error"]["request_id"] == rid
    errors = [x for x in caplog.records if x.getMessage() == "Unhandled error"]
    assert len(errors) == 1 and errors[0].fields["request_id"] == rid and errors[0].exc_info
    line = [x for x in caplog.records if x.name == "ors.request"][-1]
    assert line.fields["status"] == 500 and line.fields["bytes"] > 0
    text = logs.TextFormatter().format(line)
    assert f"id={rid}" in text and "B " in text


def test_masking_survives_json_escaping_and_covers_late_secrets(monkeypatch):
    monkeypatch.setattr(logs, "_SECRETS", [])
    logs.add_secret('pa"ss\\word-123')
    logs.add_secret("generated-pw-abcdef")
    rec = logging.LogRecord("ors", logging.INFO, __file__, 1, "route /api/%s/x and %s",
                            ('pa"ss\\word-123', "generated-pw-abcdef"), None)
    out = logs.JsonFormatter().format(rec)
    assert "word-123" not in out and "generated-pw" not in out and out.count("[redacted]") == 2


def test_a_variable_naming_a_secrets_file_is_not_itself_masked(monkeypatch):
    monkeypatch.setenv("ORS_PASSWORD_FILE", "/run/secrets/ors_password")
    assert "/run/secrets/ors_password" not in logs._secret_values()


def test_projects_with_nothing_stored_are_listed(client):
    p = client.post("/api/projects", json={"kind": "dataset", "title": "Empty so far"}).json()
    try:
        row = next(x for x in client.get("/api/storage").json()["projects"] if x["id"] == p["id"])
        assert row["total_bytes"] == 0 and row["title"] == "Empty so far"
    finally:
        client.delete(f"/api/projects/{p['id']}")
