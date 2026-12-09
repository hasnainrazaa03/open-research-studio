"""Shared workspace API: health, projects, files, workspace summary."""
from __future__ import annotations

import shutil
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import Artifact, Plan, Project, Run, StoredFile
from ..services.common import latest_file, submit_job
from ..services.datasets.service import process_dataset
from ..services.execution.sandbox import sandbox_status
from ..services.execution.selfcheck import check_isolation
from ..ops import _location as data_location, storage_use
from ..services.exports import project_bundle
from ..services.report import build_report, report_markdown
from ..services.llm import provider_info
from ..services.papers.service import process_paper
from ..storage import UploadError, add_link, delete_file, delete_project_files, file_path, save_upload

router = APIRouter(prefix="/api")


def get_project(db: Session, project_id: str) -> Project:
    p = db.get(Project, project_id)
    if p is None:
        raise HTTPException(404, {"message": "Project not found.", "hint": "It may have been deleted. Open Paper studies or Datasets to see your projects."})
    return p


@router.post("/sandbox/check")
def sandbox_check() -> dict:
    """Re-check Docker and run the isolation probe in each sandbox in use (a few seconds)."""
    return check_isolation()


@router.get("/storage")
def storage() -> dict:
    """How much disk the app uses, by project, and its backups (Settings & privacy → Storage)."""
    return storage_use()


@router.api_route("/health", methods=["GET", "HEAD"])
def health() -> dict:
    return {
        "app_name": settings.app_name, "version": "0.1.0", "provider": provider_info(), "sandbox": sandbox_status(),
        "limits": {"max_upload_mb": settings.max_upload_mb, "max_rows": settings.max_rows,
                   "max_columns": settings.max_columns, "max_pdf_pages": settings.max_pdf_pages,
                   "run_timeout_s": settings.run_timeout_s, "run_memory_mb": settings.run_memory_mb},
        "storage": {"location": data_location(),
                    "note": "Uploaded files are stored on this machine only, never modified, and never used to train "
                            "models. Deleting a project deletes its files, notes, plans and run outputs."},
    }


class ProjectIn(BaseModel):
    kind: str = Field(pattern="^(paper|dataset)$")
    title: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=2000)


class ProjectPatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


def _project_summary(db: Session, p: Project) -> dict:
    files = list(db.scalars(select(StoredFile).where(StoredFile.project_id == p.id)))
    runs = list(db.scalars(select(Run).where(Run.project_id == p.id).order_by(Run.created_at.desc())))
    plans = list(db.scalars(select(Plan).where(Plan.project_id == p.id)))
    return {**p.to_dict(), "n_files": len(files), "n_runs": len(runs), "n_plans": len(plans),
            "last_run": runs[0].to_dict(full=False) if runs else None,
            "storage_bytes": sum(f.size_bytes for f in files)}


@router.get("/projects")
def list_projects(db: Session = Depends(get_db)) -> list[dict]:
    projects = db.scalars(select(Project).order_by(Project.updated_at.desc()))
    return [_project_summary(db, p) for p in projects]


@router.post("/projects")
def create_project(body: ProjectIn, db: Session = Depends(get_db)) -> dict:
    title = body.title.strip() or ("Untitled paper project" if body.kind == "paper" else "Untitled dataset project")
    p = Project(kind=body.kind, title=title, description=body.description.strip(), state={})
    db.add(p)
    db.commit()
    return p.to_dict()


@router.patch("/projects/{project_id}")
def patch_project(project_id: str, body: ProjectPatch, db: Session = Depends(get_db)) -> dict:
    p = get_project(db, project_id)
    if body.title is not None and body.title.strip():
        p.title = body.title.strip()
    if body.description is not None:
        p.description = body.description.strip()
    db.commit()
    return p.to_dict()


@router.delete("/projects/{project_id}")
def delete_project(project_id: str, db: Session = Depends(get_db)) -> dict:
    p = get_project(db, project_id)
    n_files = len(p.files)
    db.delete(p)
    db.commit()
    delete_project_files(project_id)
    return {"deleted": project_id, "files_deleted": n_files}


@router.post("/projects/{project_id}/files")
def upload_file(project_id: str, role: str = Form(...), file: UploadFile = File(...),
                process: bool = Form(True), db: Session = Depends(get_db)) -> dict:
    p = get_project(db, project_id)
    if p.kind == "dataset" and role != "data":
        raise HTTPException(400, {"message": "Dataset projects accept data files only.", "hint": "Upload a CSV, Excel (.xlsx) or Parquet file."})
    if p.kind == "paper" and role not in {"paper", "data", "code", "codebook", "supplement"}:
        raise HTTPException(400, {"message": "Unsupported file role.", "hint": "Use one of: paper, data, code, codebook, supplement."})
    previous = latest_file(db, project_id, role) if role == "data" else None
    try:
        sf = save_upload(db, p, role, file.filename or "upload", file.file)
    except UploadError as exc:
        db.rollback()
        raise HTTPException(400, {"message": str(exc), "hint": exc.hint}) from exc
    if previous is not None and previous.sha256 == sf.sha256 and previous.original_name == sf.original_name:
        # Byte-identical to the current data file: keep the current version instead of flagging every plan.
        dup_dir = file_path(sf).parent if sf.stored_path else None
        db.rollback()
        if dup_dir is not None and dup_dir.exists():
            for f in dup_dir.iterdir():
                f.chmod(0o644)
            shutil.rmtree(dup_dir, ignore_errors=True)
        return {**previous.to_dict(), "identical_to_current": True}
    db.commit()
    if process:
        _maybe_process(p)
    return sf.to_dict()


class LinkIn(BaseModel):
    url: str = Field(max_length=500)
    label: str = Field(default="", max_length=200)


@router.post("/projects/{project_id}/links")
def add_project_link(project_id: str, body: LinkIn, db: Session = Depends(get_db)) -> dict:
    p = get_project(db, project_id)
    try:
        sf = add_link(db, p, body.url, body.label)
    except UploadError as exc:
        raise HTTPException(400, {"message": str(exc), "hint": exc.hint}) from exc
    db.commit()
    return sf.to_dict()


def _maybe_process(p: Project) -> None:
    if p.kind == "paper":
        submit_job(p.id, process_paper, "paper processing")
    else:
        submit_job(p.id, process_dataset, "profiling")


@router.post("/projects/{project_id}/process")
def reprocess(project_id: str, db: Session = Depends(get_db)) -> dict:
    p = get_project(db, project_id)
    _maybe_process(p)
    return {"queued": True}


@router.get("/files/{file_id}/content")
def file_content(file_id: str, db: Session = Depends(get_db)):
    sf = db.get(StoredFile, file_id)
    if sf is None or not sf.stored_path:
        raise HTTPException(404, {"message": "File not found.", "hint": "It may have been deleted. Reload the project page."})
    path = file_path(sf)
    if not path.exists():
        raise HTTPException(404, {"message": "File is missing on disk.", "hint": "The file was removed outside the app. Upload it again."})
    inline = sf.media_type == "application/pdf"
    return FileResponse(path, media_type=sf.media_type if inline else "application/octet-stream",
                        filename=sf.original_name, content_disposition_type="inline" if inline else "attachment",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=60"})


@router.get("/files/{file_id}/text")
def file_text(file_id: str, db: Session = Depends(get_db)) -> dict:
    """Plain-text view of a code or codebook file (read only; never executed)."""
    from ..storage import TEXT_EXT, read_text

    sf = db.get(StoredFile, file_id)
    if sf is None:
        raise HTTPException(404, {"message": "File not found.", "hint": "It may have been deleted. Reload the project page."})
    ext = "." + sf.original_name.rsplit(".", 1)[-1].lower() if "." in sf.original_name else ""
    if ext not in TEXT_EXT:
        raise HTTPException(400, {"message": "This file is not a text file.", "hint": "Only code and text files can be shown here. Download the file instead."})
    return {"name": sf.original_name, "text": read_text(sf, limit=500_000)}


@router.delete("/files/{file_id}")
def remove_file(file_id: str, db: Session = Depends(get_db)) -> dict:
    sf = db.get(StoredFile, file_id)
    if sf is None:
        raise HTTPException(404, {"message": "File not found.", "hint": "It may have been deleted. Reload the project page."})
    pid = sf.project_id
    delete_file(db, sf)
    db.commit()
    return {"deleted": file_id, "project_id": pid}


def _stem(title: str, n: int) -> str:
    return ("".join(ch if ch.isalnum() else "_" for ch in title)[:n].strip("_")) or "project"


def attachment(filename: str) -> str:
    """Content-Disposition for any file name: an ASCII fallback plus the UTF-8 name (RFC 6266 / 5987)."""
    ascii_name = "".join(ch if ch.isascii() and (ch.isalnum() or ch in "._-") else "_" for ch in filename)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


@router.get("/projects/{project_id}/export")
def export_project(project_id: str, include_files: bool = True, db: Session = Depends(get_db)) -> Response:
    p = get_project(db, project_id)
    data = project_bundle(db, p, include_files=include_files)
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": attachment(f"{_stem(p.title, 40)}_{p.id}.zip")})


class SeenIn(BaseModel):
    what: str = Field(max_length=40)


@router.post("/projects/{project_id}/seen")
def record_seen(project_id: str, body: SeenIn, db: Session = Depends(get_db)) -> dict:
    """Note that raw rows were shown, for the record a pre-commitment keeps of what had been seen."""
    from ..services.commitments import CommitError, record_seen as note

    pid = get_project(db, project_id).id
    db.close()  # give the request's connection back before waiting for the state lock (which opens its own session)
    try:
        note(pid, body.what)
    except CommitError as exc:
        raise HTTPException(400, {"message": str(exc)}) from exc
    return {"ok": True}


@router.get("/projects/{project_id}/report")
def project_report(project_id: str, db: Session = Depends(get_db)) -> dict:
    """The project report as sections and blocks (rendered by the app as a printable page)."""
    return build_report(db, get_project(db, project_id))


@router.get("/projects/{project_id}/report.md")
def project_report_md(project_id: str, db: Session = Depends(get_db)) -> Response:
    p = get_project(db, project_id)
    return Response(report_markdown(build_report(db, p)), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": attachment(f"{_stem(p.title, 60)}_report.md")})


@router.get("/workspace")
def workspace(db: Session = Depends(get_db)) -> dict:
    projects = list(db.scalars(select(Project).order_by(Project.updated_at.desc())))
    titles = {p.id: p.title for p in projects}
    kinds = {p.id: p.kind for p in projects}
    runs = list(db.scalars(select(Run).order_by(Run.created_at.desc()).limit(200)))
    plans = list(db.scalars(select(Plan).order_by(Plan.created_at.desc()).limit(200)))
    files = list(db.scalars(select(StoredFile).order_by(StoredFile.created_at.desc()).limit(500)))
    attention = []
    latest_by_plan: dict[str, Run] = {}
    for r in runs:
        if r.plan_id and r.plan_id not in latest_by_plan:
            latest_by_plan[r.plan_id] = r
    for r in latest_by_plan.values():
        if (r.plan_snapshot or {}).get("variant_of"):
            continue  # sensitivity variants that do not match are expected: that is what they test
        base = {"project_id": r.project_id, "project_title": titles.get(r.project_id), "run_id": r.id,
                "project_kind": kinds.get(r.project_id)}
        if r.status == "failed":
            attention.append({**base, "severity": "error", "kind": "run_failed", "title": f"Run failed: {r.title}",
                              "message": (r.error or {}).get("message", ""), "hint": (r.error or {}).get("hint", "")})
        elif r.status == "not_executed":
            attention.append({**base, "severity": "info", "kind": "not_executed", "title": f"Not executed: {r.title}",
                              "message": (r.error or {}).get("hint", "")})
        elif (r.comparison or {}).get("verdict") in {"partial", "not_matched"}:
            attention.append({**base, "severity": "warning", "kind": "discrepancy",
                              "title": f"Discrepancies to review: {r.title}",
                              "message": (r.comparison or {}).get("summary", "")})
    for p in projects:
        proc = (p.state or {}).get("processing") or {}
        if proc.get("status") == "error":
            attention.append({"severity": "error", "kind": "processing_failed", "project_id": p.id,
                              "project_title": p.title, "project_kind": p.kind,
                              "title": f"Processing failed: {p.title}",
                              "message": proc.get("error", {}).get("message", ""),
                              "hint": proc.get("error", {}).get("hint", "")})
        if p.kind == "paper":
            g = db.scalar(select(Artifact).where(Artifact.project_id == p.id, Artifact.kind == "paper_guide")
                          .order_by(Artifact.version.desc()).limit(1))
            if g:
                s = g.data.get("summary", {})
                if s.get("blocked"):
                    attention.append({"severity": "warning", "kind": "guide_blocked", "project_id": p.id,
                                      "project_title": p.title, "project_kind": p.kind,
                                      "title": f"{s['blocked']} blocked step(s) in the replication guide",
                                      "message": "; ".join(b["title"] for b in g.data.get("blockers", [])[:3])})
                if s.get("needs_decision"):
                    attention.append({"severity": "info", "kind": "guide_decisions", "project_id": p.id,
                                      "project_title": p.title, "project_kind": p.kind,
                                      "title": f"{s['needs_decision']} decision(s) needed in the replication guide",
                                      "message": "Details the paper leaves unclear."})
    plans_with_runs = {r.plan_id for r in runs}
    for pl in plans:
        if pl.status == "draft" and pl.id not in plans_with_runs:
            attention.append({"severity": "info", "kind": "plan_draft", "project_id": pl.project_id,
                              "project_title": titles.get(pl.project_id), "project_kind": kinds.get(pl.project_id),
                              "plan_id": pl.id, "title": f"Plan awaiting review: {pl.title}",
                              "message": "Review and approve the plan to run it."})
    order = {"error": 0, "warning": 1, "info": 2}
    attention.sort(key=lambda a: order.get(a["severity"], 3))
    return {
        "projects": [_project_summary(db, p) for p in projects],
        "runs": [{**r.to_dict(full=False), "project_title": titles.get(r.project_id),
                  "project_kind": kinds.get(r.project_id)} for r in runs],
        "plans": [{k: v for k, v in pl.to_dict().items() if k != "data"} | {
            "project_title": titles.get(pl.project_id), "project_kind": kinds.get(pl.project_id),
            "method": pl.data.get("method") or pl.data.get("target", {}).get("label")} for pl in plans],
        "files": [{**f.to_dict(), "project_title": titles.get(f.project_id), "project_kind": kinds.get(f.project_id)}
                  for f in files],
        "attention": attention,
    }
