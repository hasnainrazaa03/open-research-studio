"""Operating the app: readiness (GET /api/health/ready) and storage use (GET /api/storage, shown in Settings)."""
from __future__ import annotations

import logging
import os
import shutil
import stat
import uuid
from pathlib import Path

from sqlalchemy import select, text

from .config import settings
from .db import SessionLocal, engine
from .models import Project

_log = logging.getLogger("ors.ops")


def readiness() -> tuple[bool, dict]:
    """Whether this server can do its work now. Names only what failed; details stay in the server log."""
    from .schema import current_revision, head_revision

    checks: dict[str, str] = {}
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["database"] = "ok" if current_revision() == head_revision() else "schema not up to date"
    except Exception as exc:  # noqa: BLE001 - any failure means not ready
        checks["database"] = "unavailable"
        _log.warning("Not ready: the database cannot be used (%s)", exc)
    probe = settings.data_dir / f".ready-{uuid.uuid4().hex[:8]}"
    try:
        probe.write_bytes(b"ok")
        probe.unlink()
        checks["data_folder"] = "ok"
    except OSError as exc:
        checks["data_folder"] = "not writable"
        _log.warning("Not ready: the data folder is not writable (%s)", exc)
    try:
        free = shutil.disk_usage(settings.data_dir).free
        checks["disk_space"] = "ok" if free >= settings.min_free_mb * 2**20 else "low"
    except OSError:
        checks["disk_space"] = "unknown"
    return all(v == "ok" for v in checks.values()), checks


def _tree_size(root: Path) -> int:
    total = 0
    for here, _dirs, names in os.walk(root, followlinks=False):
        for name in names:
            try:
                st = os.lstat(os.path.join(here, name))
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                total += st.st_size
    return total


def _location() -> str:
    from .services.execution.sandbox import in_container

    if in_container():
        return "the app's data volume, mounted at /data in its container (with compose.yaml: the volume <project>_ors-data, e.g. open-research-studio_ors-data)"
    return str(settings.data_dir)


def storage_use() -> dict:
    data = settings.data_dir
    with SessionLocal() as db:
        titles = {p.id: (p.title, p.kind, p.is_sample) for p in db.scalars(select(Project))}
    projects = []
    for d in sorted(settings.projects_dir.iterdir()) if settings.projects_dir.is_dir() else []:
        if not d.is_dir() or d.is_symlink():
            continue
        files, runs = _tree_size(d / "files"), _tree_size(d / "runs")
        other = _tree_size(d) - files - runs
        title, kind, sample = titles.get(d.name, (None, None, False))
        projects.append({"id": d.name, "title": title, "kind": kind, "is_sample": sample, "files_bytes": files,
                         "runs_bytes": runs + other, "total_bytes": files + runs + other, "orphan": title is None})
    on_disk = {p["id"] for p in projects}
    for pid, (title, kind, sample) in titles.items():  # projects with nothing stored yet
        if pid not in on_disk:
            projects.append({"id": pid, "title": title, "kind": kind, "is_sample": sample, "files_bytes": 0,
                             "runs_bytes": 0, "total_bytes": 0, "orphan": False})
    projects.sort(key=lambda p: (p["total_bytes"], p["title"] or ""), reverse=True)
    database = sum(p.stat().st_size for p in data.glob("studio.db*") if p.is_file())
    backups_dir = data / "backups"
    archives = sorted((p for p in backups_dir.glob("*.tar.gz") if p.is_file()), key=lambda p: p.stat().st_mtime) \
        if backups_dir.is_dir() else []
    partial = list(backups_dir.glob("*.partial")) if backups_dir.is_dir() else []
    automatic = sorted(backups_dir.glob("studio-*-before-*.db")) if backups_dir.is_dir() else []
    jobs = _tree_size(settings.jobs_dir)
    projects_total = sum(p["total_bytes"] for p in projects)
    backups_total = _tree_size(backups_dir) if backups_dir.is_dir() else 0
    try:
        disk = shutil.disk_usage(data)
        disk_info = {"total_bytes": disk.total, "free_bytes": disk.free}
    except OSError:
        disk_info = {"total_bytes": None, "free_bytes": None}
    return {
        "location": _location(),
        "total_bytes": database + projects_total + backups_total + jobs,
        "database_bytes": database,
        "projects_bytes": projects_total,
        "jobs_bytes": jobs,
        "disk": disk_info,
        "low_disk": disk_info["free_bytes"] is not None and disk_info["free_bytes"] < settings.min_free_mb * 2**20,
        "projects": projects,
        "backups": {
            "bytes": backups_total,
            "archives": len(archives), "archives_bytes": sum(p.stat().st_size for p in archives),
            "newest_archive": archives[-1].name if archives else None,
            "automatic": len(automatic), "automatic_bytes": sum(p.stat().st_size for p in automatic),
            "incomplete": len(partial), "incomplete_bytes": sum(p.stat().st_size for p in partial),
        },
    }
