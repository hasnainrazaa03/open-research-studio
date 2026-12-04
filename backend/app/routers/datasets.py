"""Offering 2 API: Explore a Dataset."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Plan
from ..services.common import file_ref, latest_artifact, latest_file, save_artifact
from ..services.datasets.questions import assess
from ..services.datasets.service import dataset_state
from ..services.plans import plan_view
from .projects import get_project

router = APIRouter(prefix="/api/datasets")


def _dataset(db: Session, project_id: str):
    p = get_project(db, project_id)
    if p.kind != "dataset":
        raise HTTPException(400, "This is not a dataset project.")
    return p


@router.get("/{project_id}")
def get_dataset(project_id: str, db: Session = Depends(get_db)) -> dict:
    return dataset_state(db, _dataset(db, project_id))


class AssessIn(BaseModel):
    question: str = Field(min_length=3, max_length=500)


@router.post("/{project_id}/assess")
def assess_question(project_id: str, body: AssessIn, db: Session = Depends(get_db)) -> dict:
    _dataset(db, project_id)
    prof = latest_artifact(db, project_id, "data_profile")
    if prof is None:
        raise HTTPException(409, "The dataset has not been profiled yet.")
    data = latest_file(db, project_id, "data")
    if data is None:
        raise HTTPException(409, "No dataset has been uploaded.")
    out, stamp = assess(body.question, prof.data, file_ref(data))
    plan_dict = None
    if out["plan"]:
        out["plan"]["provider"] = stamp
        title = (out["assessment"]["method_label"] or "Analysis") + ": " + body.question.strip()[:120]
        plan = Plan(project_id=project_id, kind="analysis", title=title, status="draft", data=out["plan"])
        db.add(plan)
        db.flush()
        out["assessment"]["plan_id"] = plan.id
        plan_dict = plan_view(db, plan)
    a = save_artifact(db, project_id, "assessment", out["assessment"], stamp)
    db.commit()
    return {"assessment": {**a.data, "id": a.id, "provider": stamp}, "plan": plan_dict}
