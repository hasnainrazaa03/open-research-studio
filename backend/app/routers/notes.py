"""Research notes: the user's own dated notes on a project, optionally about one plan or run.

Notes are stored locally with the project, included in project exports and reports, deleted with the project,
and never sent to a language model.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Note, Plan, Run
from .projects import get_project

router = APIRouter(prefix="/api")


class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=10_000)
    ref_kind: str | None = Field(default=None, pattern="^(plan|run)$")
    ref_id: str | None = Field(default=None, max_length=32)


class NotePatch(BaseModel):
    body: str = Field(min_length=1, max_length=10_000)


def _note(db: Session, note_id: str) -> Note:
    n = db.get(Note, note_id)
    if n is None:
        raise HTTPException(404, "Note not found.")
    return n


@router.get("/projects/{project_id}/notes")
def list_notes(project_id: str, ref_kind: str | None = None, ref_id: str | None = None,
               db: Session = Depends(get_db)) -> list[dict]:
    get_project(db, project_id)
    q = select(Note).where(Note.project_id == project_id).order_by(Note.created_at.desc())
    if ref_kind and ref_id:
        q = q.where(Note.ref_kind == ref_kind, Note.ref_id == ref_id)
    return [n.to_dict() for n in db.scalars(q)]


@router.post("/projects/{project_id}/notes")
def add_note(project_id: str, body: NoteIn, db: Session = Depends(get_db)) -> dict:
    get_project(db, project_id)
    text = body.body.strip()
    if not text:
        raise HTTPException(400, "A note cannot be empty.")
    label = ""
    if body.ref_kind:
        model = Plan if body.ref_kind == "plan" else Run
        ref = db.get(model, body.ref_id or "")
        if ref is None or ref.project_id != project_id:
            raise HTTPException(400, f"That {body.ref_kind} is not part of this project.")
        label = ref.title
    n = Note(project_id=project_id, body=text, ref_kind=body.ref_kind if body.ref_kind else None,
             ref_id=body.ref_id if body.ref_kind else None, ref_label=label[:300])
    db.add(n)
    db.commit()
    return n.to_dict()


@router.patch("/notes/{note_id}")
def edit_note(note_id: str, body: NotePatch, db: Session = Depends(get_db)) -> dict:
    n = _note(db, note_id)
    text = body.body.strip()
    if not text:
        raise HTTPException(400, "A note cannot be empty.")
    n.body = text
    db.commit()
    return n.to_dict()


@router.delete("/notes/{note_id}")
def delete_note(note_id: str, db: Session = Depends(get_db)) -> dict:
    n = _note(db, note_id)
    db.delete(n)
    db.commit()
    return {"deleted": note_id}
