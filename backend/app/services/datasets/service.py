"""Offering 2 orchestration: profile an uploaded dataset and manage question assessments."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...config import settings
from ...db import session_scope
from ...models import Artifact, Note, Plan, Project, Run, StoredFile
from ..common import current_profile, file_ref, latest_artifact, latest_file, save_artifact, set_processing
from ..execution.runner import run_system_script
from ..llm import provider_info
from .methods import method_catalog
from .overrides import KINDS, column_overrides, override_notes, effective_profile
from .questions import suggestions
from .repairs import repair_state


def process_dataset(project_id: str) -> None:
    with session_scope() as db:
        data = latest_file(db, project_id, "data")
        if data is None:
            set_processing(project_id, "error", "profile", {"message": "No dataset has been uploaded.",
                                                            "hint": "Upload a CSV, Excel (.xlsx) or Parquet file."})
            return
        db.expunge(data)
    set_processing(project_id, "running", "profile", detail="Reading and profiling the data in the sandbox")
    res = run_system_script("profile_dataset.py", [data], {"path": f"inputs/{data.original_name}",
                                                           "max_rows": settings.max_rows,
                                                           "max_cols": settings.max_columns})
    if not res["ok"]:
        set_processing(project_id, "error", "profile", res["error"])
        return
    profile = {**res["result"], "file_id": data.id, "file_name": data.original_name, "sandbox": res["sandbox"]}
    with session_scope() as db:
        save_artifact(db, project_id, "data_profile", profile)
    from ..extensions import create_pending_plan

    create_pending_plan(project_id)  # an extension of a reproduction: its plan, now that the data is profiled
    set_processing(project_id, "done", "complete", detail="Profile ready")


def dataset_state(db: Session, project: Project) -> dict:
    pid = project.id
    files = list(db.scalars(select(StoredFile).where(StoredFile.project_id == pid)
                            .order_by(StoredFile.created_at.desc())))
    prof = current_profile(db, pid)
    assessments = list(db.scalars(select(Artifact).where(Artifact.project_id == pid,
                                                         Artifact.kind == "assessment")
                                  .order_by(Artifact.version.desc()).limit(20)))
    plans = list(db.scalars(select(Plan).where(Plan.project_id == pid).order_by(Plan.created_at.desc())))
    runs = list(db.scalars(select(Run).where(Run.project_id == pid).order_by(Run.created_at.desc())))
    data = latest_file(db, pid, "data")
    profile = effective_profile(prof.data, column_overrides(project), override_notes(project)) if prof else None
    ext = (project.state or {}).get("extension_of") or {}
    return {
        "project": project.to_dict(),
        "extension_source_exists": (db.get(Project, ext["project_id"]) is not None) if ext.get("project_id") else None,
        "n_notes": db.scalar(select(func.count()).select_from(Note).where(Note.project_id == project.id)) or 0,
        "files": [f.to_dict() for f in files],
        "data_file": file_ref(data),
        "profile": profile,
        "profile_version": prof.version if prof else None,
        "suggestions": suggestions(profile) if profile else [],
        "repairs": repair_state(project, profile) if profile else None,
        "column_kinds": KINDS,
        "assessments": [{**a.data, "id": a.id, "version": a.version, "provider": a.provider,
                         "created_at": a.to_dict()["created_at"]} for a in assessments],
        "plans": [p.to_dict() for p in plans],
        "runs": [r.to_dict(full=False) for r in runs],
        "methods": method_catalog(),
        "provider": provider_info(),
    }
