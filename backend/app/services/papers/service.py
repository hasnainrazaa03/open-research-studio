"""Offering 1 orchestration: process a paper project into document -> walkthrough -> targets -> guide."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...config import settings
from ...db import session_scope
from ...models import Note, Plan, Project, Run, StoredFile
from ..common import (file_ref, current_profile, files_by_role, latest_artifact, latest_file, save_artifact, set_processing,
                      set_state)
from ..execution.runner import run_system_script
from ..llm import provider_info
from .coverage import coverage
from .assistant import build_walkthrough
from .document import build_document
from .guide import build_guide
from .reproduction import detect_targets
from .supplements import parse_codebook, scan_code


def materials(db: Session, project_id: str) -> dict:
    data = latest_file(db, project_id, "data")
    code = files_by_role(db, project_id, "code")
    codebook = latest_file(db, project_id, "codebook")
    return {"data": file_ref(data), "code": [file_ref(c) for c in code], "codebook": file_ref(codebook),
            "has_data": data is not None}


def process_paper(project_id: str) -> None:
    """Background job. Each stage updates project.state.processing so the UI can show progress."""
    with session_scope() as db:
        paper = latest_file(db, project_id, "paper")
        data = latest_file(db, project_id, "data")
        if paper is None:
            set_processing(project_id, "error", "extract", {"message": "No paper PDF has been uploaded.",
                                                            "hint": "Upload the paper as a PDF under Materials."})
            return
        paper_id, paper_name = paper.id, paper.original_name
        db.expunge(paper)
        if data is not None:
            db.expunge(data)

    set_processing(project_id, "running", "extract", detail="Extracting text from the PDF in the sandbox")
    res = run_system_script("extract_pdf.py", [paper], {"path": f"inputs/{paper_name}",
                                                        "max_pages": settings.max_pdf_pages})
    if not res["ok"]:
        set_processing(project_id, "error", "extract", res["error"])
        return
    document = build_document(res["result"], paper_id, paper_name)
    with session_scope() as db:
        save_artifact(db, project_id, "paper_document", document)

    profile = None
    if data is not None:
        set_processing(project_id, "running", "profile", detail="Profiling the attached dataset in the sandbox")
        pr = run_system_script("profile_dataset.py", [data], {"path": f"inputs/{data.original_name}",
                                                              "max_rows": settings.max_rows,
                                                              "max_cols": settings.max_columns})
        if pr["ok"]:
            profile = {**pr["result"], "file_id": data.id, "file_name": data.original_name}
            with session_scope() as db:
                save_artifact(db, project_id, "data_profile", profile)
        else:
            set_state(project_id, data_profile_error=pr["error"])

    set_processing(project_id, "running", "walkthrough", detail="Building the source-linked walkthrough")
    with session_scope() as db:
        mats = materials(db, project_id)
        code_hits: list[dict] = []
        for sf in files_by_role(db, project_id, "code"):
            if not sf.original_name.lower().endswith(".zip"):
                code_hits += scan_code(sf)
        codebook = []
        cb = latest_file(db, project_id, "codebook")
        if cb is not None:
            codebook = parse_codebook(cb)
        save_artifact(db, project_id, "paper_supplements", {"code_hits": code_hits, "codebook": codebook})

    walkthrough, stamp = build_walkthrough(document, profile, codebook, code_hits, mats)
    targets = detect_targets(document)
    set_processing(project_id, "running", "guide", detail="Drafting the replication guide")
    guide = build_guide(document, walkthrough, profile, code_hits, mats, targets)
    with session_scope() as db:
        save_artifact(db, project_id, "paper_walkthrough", walkthrough, stamp)
        save_artifact(db, project_id, "paper_targets", {"targets": targets})
        save_artifact(db, project_id, "paper_guide", guide, {"name": "rules", "model": "guide-builder-v1",
                                                             "note": "Built from the walkthrough and materials"})
        p = db.get(Project, project_id)
        if p and (not p.title or p.title.startswith("Untitled")):
            p.title = document["title"][:200]
    set_processing(project_id, "done", "complete", detail="Walkthrough and guide are ready")


def _consistency(targets, doc, wt, profile, dismissed: dict) -> dict:
    """Consistency flags for each detected table (see consistency.py), computed from the paper and the data profile,
    with the ones the researcher marked as not applicable."""
    from .consistency import apply_dismissals, table_checks

    out = {}
    for t in (targets.data.get("targets", []) if targets else []):
        res = table_checks(t, doc.data if doc else None, wt.data if wt else None, profile.data if profile else None)
        if res is not None:
            out[t["id"]] = apply_dismissals(res, t["id"], dismissed)
    return out


def current_finding_keys(db: Session, project_id: str, target_id: str) -> set[str]:
    """The keys of the consistency findings a table has now (for marking one not applicable)."""
    from .consistency import flag_key, table_checks

    targets = latest_artifact(db, project_id, "paper_targets")
    t = next((x for x in (targets.data.get("targets", []) if targets else []) if x.get("id") == target_id), None)
    if t is None:
        return set()
    doc = latest_artifact(db, project_id, "paper_document")
    wt = latest_artifact(db, project_id, "paper_walkthrough")
    profile = current_profile(db, project_id)
    res = table_checks(t, doc.data if doc else None, wt.data if wt else None, profile.data if profile else None)
    return {flag_key(target_id, f) for f in (res or {}).get("flags", [])}


def paper_state(db: Session, project: Project) -> dict:
    pid = project.id
    files = list(db.scalars(select(StoredFile).where(StoredFile.project_id == pid)
                            .order_by(StoredFile.created_at.desc())))
    doc = latest_artifact(db, pid, "paper_document")
    wt = latest_artifact(db, pid, "paper_walkthrough")
    guide = latest_artifact(db, pid, "paper_guide")
    targets = latest_artifact(db, pid, "paper_targets")
    profile = current_profile(db, pid)
    plans = list(db.scalars(select(Plan).where(Plan.project_id == pid).order_by(Plan.created_at.desc())))
    runs = list(db.scalars(select(Run).where(Run.project_id == pid).order_by(Run.created_at.desc())))
    document = None
    if doc:
        d = doc.data
        document = {k: d[k] for k in ("file_id", "file_name", "title", "n_pages", "truncated", "sections",
                                      "captions", "metadata")}
    return {
        "project": project.to_dict(),
        "n_notes": db.scalar(select(func.count()).select_from(Note).where(Note.project_id == project.id)) or 0,
        "files": [f.to_dict() for f in files],
        "materials": materials(db, pid),
        "document": document,
        "walkthrough": {**wt.data, "version": wt.version, "provider": wt.provider,
                        "created_at": wt.to_dict()["created_at"]} if wt else None,
        "guide": {**guide.data, "version": guide.version, "created_at": guide.to_dict()["created_at"]} if guide else None,
        "targets": targets.data["targets"] if targets else [],
        "results": coverage(targets.data["targets"] if targets else [], [r for r in runs if r.kind == "reproduction"]),
        "consistency": _consistency(targets, doc, wt, profile, (project.state or {}).get("consistency_dismissed") or {}),
        "data_profile": {"overview": profile.data["overview"], "file_id": profile.data.get("file_id"),
                         "columns": [{k: c[k] for k in ("name", "kind", "pct_missing", "n_unique")}
                                     for c in profile.data["columns"]]} if profile else None,
        "plans": [p.to_dict() for p in plans],
        "runs": [r.to_dict(full=False) for r in runs],
        "provider": provider_info(),
    }
