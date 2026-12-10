"""Small helpers shared by both offerings: artifacts, project state, background jobs."""
from __future__ import annotations

import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import session_scope
from ..models import Artifact, Project, StoredFile, iso, utcnow

_jobs = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ors-job")
_state_lock = threading.Lock()


def latest_artifact(db: Session, project_id: str, kind: str) -> Artifact | None:
    return db.scalar(select(Artifact).where(Artifact.project_id == project_id, Artifact.kind == kind)
                     .order_by(Artifact.version.desc()).limit(1))


def profile_for_file(db: Session, project_id: str, file_id: str | None) -> Artifact | None:
    """The profile of one specific data file. Profiles are keyed by file, so a slow profiling job for an older
    version can never stand in for the current one."""
    if not file_id:
        return None
    for a in db.scalars(select(Artifact).where(Artifact.project_id == project_id, Artifact.kind == "data_profile")
                        .order_by(Artifact.version.desc())):
        if (a.data or {}).get("file_id") == file_id:
            return a
    return None


def current_profile(db: Session, project_id: str) -> Artifact | None:
    """The profile of the project's current data file, or None while it is being profiled or if profiling failed."""
    data = latest_file(db, project_id, "data")
    return profile_for_file(db, project_id, data.id) if data else None


def save_artifact(db: Session, project_id: str, kind: str, data: dict, provider: dict | None = None) -> Artifact:
    prev = db.scalar(select(func.max(Artifact.version)).where(Artifact.project_id == project_id,
                                                              Artifact.kind == kind))
    a = Artifact(project_id=project_id, kind=kind, version=(prev or 0) + 1, data=data, provider=provider or {})
    db.add(a)
    db.flush()
    return a


def set_state(project_id: str, **updates) -> None:
    """Merge keys into project.state (assigning a new dict so SQLAlchemy persists it)."""
    with _state_lock, session_scope() as db:
        p = db.get(Project, project_id)
        if p is None:
            return
        st = dict(p.state or {})
        st.update(updates)
        p.state = st
        p.updated_at = utcnow()


def clip(text: str, n: int = 300) -> str:
    """A title cut to n characters at a word, with an ellipsis, never mid-word."""
    text = text or ""
    if len(text) <= n:
        return text
    cut = text[:n - 1].rsplit(" ", 1)[0].rstrip(" ,;:—-")
    return (cut or text[:n - 1]) + "…"


def update_state(project_id: str, change) -> dict | None:
    """Read project.state, apply ``change(state) -> dict of updates`` and write it back, all under the state lock, so
    two simultaneous edits of the same key (column types, notes) cannot overwrite each other. Returns the updates."""
    with _state_lock, session_scope() as db:
        p = db.get(Project, project_id)
        if p is None:
            return None
        st = dict(p.state or {})
        updates = change(st)
        st.update(updates)
        p.state = st
        p.updated_at = utcnow()
        return updates


def set_processing(project_id: str, status: str, stage: str = "", error: dict | None = None,
                   detail: str = "") -> None:
    set_state(project_id, processing={"status": status, "stage": stage, "error": error or {}, "detail": detail,
                                      "updated_at": iso(utcnow())})


def latest_file(db: Session, project_id: str, role: str) -> StoredFile | None:
    return db.scalar(select(StoredFile).where(StoredFile.project_id == project_id, StoredFile.role == role)
                     .order_by(StoredFile.created_at.desc()).limit(1))


def files_by_role(db: Session, project_id: str, role: str) -> list[StoredFile]:
    return list(db.scalars(select(StoredFile).where(StoredFile.project_id == project_id, StoredFile.role == role)
                           .order_by(StoredFile.created_at.desc())))


def file_ref(sf: StoredFile | None) -> dict | None:
    if sf is None:
        return None
    return {"file_id": sf.id, "name": sf.original_name, "sha256": sf.sha256, "version": sf.version,
            "size_bytes": sf.size_bytes}


def submit_job(project_id: str, fn: Callable[[str], None], label: str) -> None:
    def wrapped() -> None:
        try:
            fn(project_id)
        except Exception as exc:  # report unexpected failures on the project instead of losing them
            set_processing(project_id, "error", label, {
                "message": f"Unexpected error during {label}: {exc}",
                "hint": "Try again. If it keeps failing, check the server log.",
                "trace": traceback.format_exc()[-2000:]})

    # Recorded before it waits: at most two jobs run at a time, and a page that found no state would read the
    # project as failed. (The job replaces this with its first stage as soon as it starts.)
    set_processing(project_id, "running", "queued", detail=f"Waiting to start the {label}: at most two jobs run "
                                                           "at a time")
    _jobs.submit(wrapped)


def recover_interrupted_processing() -> None:
    """On startup, processing left running (or waiting) by a previous server process is marked as interrupted, so
    the page offers to try again instead of waiting for ever."""
    with _state_lock, session_scope() as db:
        for p in db.scalars(select(Project)):
            proc = (p.state or {}).get("processing") or {}
            if proc.get("status") == "running":
                p.state = {**(p.state or {}), "processing": {
                    "status": "error", "stage": proc.get("stage") or "", "detail": "",
                    "error": {"message": "Processing was interrupted because the server stopped.",
                              "hint": "Try again: the file itself is not at fault.", "type": "interrupted"},
                    "updated_at": iso(utcnow())}}
