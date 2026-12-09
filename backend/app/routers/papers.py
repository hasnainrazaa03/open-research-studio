"""Offering 1 API: Understand & Reproduce a Paper."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Plan
from ..services.common import current_profile, file_ref, latest_artifact, save_artifact
from ..services.exports import walkthrough_markdown
from ..services.papers import reproduction
from ..services.papers.assistant import explain
from ..services.papers.guide import apply_edits, build_guide, guide_markdown
from ..services.papers.service import materials, paper_state
from ..services.plans import plan_view
from .projects import get_project

router = APIRouter(prefix="/api/papers")


def _paper(db: Session, project_id: str):
    p = get_project(db, project_id)
    if p.kind != "paper":
        raise HTTPException(400, {"message": "This is a dataset project, not a paper study.",
                                  "hint": "Open it as a dataset project.", "kind": p.kind,
                                  "open": f"/datasets/{p.id}"})
    return p


def _doc(db: Session, project_id: str) -> dict:
    a = latest_artifact(db, project_id, "paper_document")
    if a is None:
        raise HTTPException(409, {"message": "The paper has not been processed yet.", "hint": "Wait for processing to finish; if it failed, re-run it from the Materials tab."})
    return a.data


@router.get("/{project_id}")
def get_paper(project_id: str, db: Session = Depends(get_db)) -> dict:
    return paper_state(db, _paper(db, project_id))


@router.get("/{project_id}/pages/{page}")
def get_page(project_id: str, page: int, db: Session = Depends(get_db)) -> dict:
    _paper(db, project_id)
    doc = _doc(db, project_id)
    pg = next((p for p in doc["pages"] if p["number"] == page), None)
    if pg is None:
        raise HTTPException(404, {"message": "Page not found.", "hint": "Choose a page between 1 and the last page of the PDF."})
    return {"number": page, "text": pg["text"], "n_pages": doc["n_pages"], "file_id": doc["file_id"]}


class ExplainIn(BaseModel):
    item_id: str | None = None
    section_id: str | None = None
    question: str = Field(default="", max_length=1000)


@router.post("/{project_id}/explain")
def explain_endpoint(project_id: str, body: ExplainIn, db: Session = Depends(get_db)) -> dict:
    _paper(db, project_id)
    doc = _doc(db, project_id)
    wt = latest_artifact(db, project_id, "paper_walkthrough")
    item = None
    if body.item_id and wt:
        for t in wt.data["topics"]:
            for it in t["items"]:
                if it["id"] == body.item_id:
                    item = it
        if item is None:
            raise HTTPException(404, {"message": "Walkthrough item not found.", "hint": "The walkthrough may have been rebuilt. Reload the page and choose the item again."})
    if not (item or body.section_id or body.question.strip()):
        raise HTTPException(400, {"message": "Choose an item or section, or ask a question.", "hint": "Type a question, or pick an item or section to explain."})
    result, stamp = explain(doc, wt.data if wt else None, item=item, section_id=body.section_id,
                            question=body.question.strip())
    return {**result, "provider": stamp}


class GuideIn(BaseModel):
    steps: list[dict]
    base_version: int | None = None  # the guide version the editor loaded


@router.put("/{project_id}/guide")
def save_guide(project_id: str, body: GuideIn, db: Session = Depends(get_db)) -> dict:
    _paper(db, project_id)
    old = latest_artifact(db, project_id, "paper_guide")
    if old is None:
        raise HTTPException(409, {"message": "Generate the guide first.", "hint": "Wait for processing to finish, then open the Replication guide tab."})
    if body.base_version is not None and body.base_version != old.version:
        raise HTTPException(409, {"message": f"The guide was changed in another tab or window (it is now version "
                                             f"{old.version}). Load the latest version; nothing was saved here.",
                                  "code": "stale"})
    new = apply_edits(old.data, body.steps)
    a = save_artifact(db, project_id, "paper_guide", new, {"name": "user", "model": "edited"})
    db.commit()
    return {**a.data, "version": a.version}


@router.post("/{project_id}/guide/regenerate")
def regenerate_guide(project_id: str, db: Session = Depends(get_db)) -> dict:
    _paper(db, project_id)
    doc = _doc(db, project_id)
    wt = latest_artifact(db, project_id, "paper_walkthrough")
    prof = current_profile(db, project_id)
    sup = latest_artifact(db, project_id, "paper_supplements")
    targets = latest_artifact(db, project_id, "paper_targets")
    guide = build_guide(doc, wt.data if wt else {}, prof.data if prof else None,
                        (sup.data if sup else {}).get("code_hits", []), materials(db, project_id),
                        targets.data["targets"] if targets else [])
    a = save_artifact(db, project_id, "paper_guide", guide, {"name": "rules", "model": "guide-builder-v1"})
    db.commit()
    return {**a.data, "version": a.version}


@router.get("/{project_id}/guide/export")
def export_guide(project_id: str, db: Session = Depends(get_db)) -> Response:
    p = _paper(db, project_id)
    g = latest_artifact(db, project_id, "paper_guide")
    if g is None:
        raise HTTPException(404, {"message": "No guide yet.", "hint": "Wait for processing to finish, then try again."})
    return Response(guide_markdown(g.data, p.title), media_type="text/markdown",
                    headers={"Content-Disposition": 'attachment; filename="replication_guide.md"'})


@router.get("/{project_id}/walkthrough/export")
def export_walkthrough(project_id: str, db: Session = Depends(get_db)) -> Response:
    _paper(db, project_id)
    w = latest_artifact(db, project_id, "paper_walkthrough")
    if w is None:
        raise HTTPException(404, {"message": "No walkthrough yet.", "hint": "Wait for processing to finish, then try again."})
    return Response(walkthrough_markdown(w.data), media_type="text/markdown",
                    headers={"Content-Disposition": 'attachment; filename="walkthrough.md"'})


class PlanIn(BaseModel):
    target_id: str
    approach: str = Field(default="template", pattern="^(template|authors_code)$")


@router.post("/{project_id}/plans")
def create_repro_plan(project_id: str, body: PlanIn, db: Session = Depends(get_db)) -> dict:
    _paper(db, project_id)
    doc = _doc(db, project_id)
    targets = latest_artifact(db, project_id, "paper_targets")
    target = next((t for t in (targets.data["targets"] if targets else []) if t["id"] == body.target_id), None)
    if target is None:
        raise HTTPException(404, {"message": "Result not found in the paper.", "hint": "The detected results may have changed after re-processing. Reload the Reproduce tab and choose again."})
    wt = latest_artifact(db, project_id, "paper_walkthrough")
    prof = current_profile(db, project_id)
    sup = latest_artifact(db, project_id, "paper_supplements")
    mats = materials(db, project_id)
    data = reproduction.draft_plan(target, doc, wt.data if wt else {}, prof.data if prof else None,
                                   (sup.data if sup else {}).get("code_hits", []), mats["data"], mats["code"])
    guide = latest_artifact(db, project_id, "paper_guide")
    if reproduction.apply_guide_decisions(data, guide.data if guide else None):
        data.setdefault("notes", []).append("Decisions you made in the replication guide were applied; "
                                            "you can still change them here.")
    if body.approach == "authors_code":
        code = [c for c in mats["code"] if c and c["name"].lower().endswith(".py")]
        data["approach"] = "authors_code"
        data["authors_code"] = {"file_id": code[0]["file_id"] if code else None,
                                "entry_name": code[0]["name"] if code else "",
                                "entrypoint": code[0]["name"] if code else ""}
        data["comparisons_note"] = ("Output of the authors' code is not parsed automatically; the comparison will be "
                                    "marked 'could not be checked'.")
    title = f"Reproduce {target['label']}" + (" (authors' code)" if body.approach == "authors_code" else "")
    plan = Plan(project_id=project_id, kind="reproduction", title=title, status="draft", data=data)
    db.add(plan)
    db.commit()
    return plan_view(db, plan)


@router.get("/{project_id}/materials")
def get_materials(project_id: str, db: Session = Depends(get_db)) -> dict:
    _paper(db, project_id)
    m = materials(db, project_id)
    return {**m, "data_ref": file_ref(None) if not m["data"] else m["data"]}


class DismissIn(BaseModel):
    target_id: str = Field(max_length=200)
    row_index: int = Field(ge=0, le=100000)
    col_index: int = Field(ge=0, le=1000)
    kind: str = Field(max_length=20)
    severity: Literal["flag", "note"] = "flag"
    dismissed: bool = True
    reason: str = Field(default="", max_length=500)


@router.post("/{project_id}/consistency/dismiss")
def dismiss_flag(project_id: str, body: DismissIn, db: Session = Depends(get_db)) -> dict:
    """Mark a consistency flag as not applicable (or undo it); kept on the record and shown in the report."""
    from ..models import iso, utcnow
    from ..services.common import _state_lock
    from ..db import session_scope
    from ..models import Project

    from ..services.papers.consistency import flag_key
    from ..services.papers.service import current_finding_keys

    _paper(db, project_id)
    key = flag_key(body.target_id, {"row_index": body.row_index, "col_index": body.col_index, "kind": body.kind,
                                    "severity": body.severity})
    if body.dismissed and key not in current_finding_keys(db, project_id, body.target_id):
        raise HTTPException(422, {"message": "This table has no such consistency finding now.",
                                  "hint": "Reload the page: the findings may have changed (for example after data was "
                                          "attached)."})
    db.close()  # give the request's connection back before waiting for the state lock
    with _state_lock, session_scope() as s:
        p = s.get(Project, project_id)
        st = dict(p.state or {})
        d = dict(st.get("consistency_dismissed") or {})
        if body.dismissed:
            d[key] = {"reason": body.reason.strip(), "at": iso(utcnow())}
        else:
            d.pop(key, None)
        st["consistency_dismissed"] = d
        p.state = st
    return {"ok": True}


@router.get("/{project_id}/reproducibility")
def get_reproducibility(project_id: str, db: Session = Depends(get_db)) -> dict:
    """The record behind the reproducibility exports (ACRe / SSRP fields, the Data Editors' list of tables and
    programs, a draft in the CODECHECK format), with each export's file names."""
    from ..services.papers import certificate

    rec = certificate.build(db, _paper(db, project_id))
    cols, rows = certificate.tables_programs_rows(rec)
    return {**rec, "tables_programs": {"columns": cols, "rows": rows},
            "codecheck_manifest": certificate.codecheck_manifest(rec) if rec.get("ready") else [],
            "files": [{"name": n, "path": path} for n, (path, _mime) in certificate.FILES.items()]}


@router.get("/{project_id}/reproducibility/{name}")
def download_reproducibility(project_id: str, name: str, db: Session = Depends(get_db)) -> Response:
    from ..services.papers import certificate
    from .projects import _stem, attachment

    p = _paper(db, project_id)
    if name == "bundle.zip":
        return Response(certificate.bundle(db, p), media_type="application/zip",
                        headers={"Content-Disposition": attachment(f"{_stem(p.title, 60)}_reproducibility.zip")})
    if name not in certificate.FILES:
        raise HTTPException(404, {"message": "Unknown export.",
                                  "hint": "Use one of: bundle.zip, " + ", ".join(certificate.FILES) + "."})
    path, mime = certificate.FILES[name]
    return Response(certificate.render(certificate.build(db, p), name), media_type=f"{mime}; charset=utf-8",
                    headers={"Content-Disposition": attachment(path.rsplit("/", 1)[-1])})
