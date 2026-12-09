"""Offering 2 API: Explore a Dataset."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Plan
from ..services.common import update_state, current_profile, file_ref, latest_artifact, latest_file, save_artifact, set_state
from ..services.datasets.overrides import check_override, column_overrides, effective_profile
from ..services.datasets.questions import assess
from ..services.datasets.repairs import decide, repair_state
from ..services.datasets.service import dataset_state
from ..services.plans import plan_view
from .projects import get_project

router = APIRouter(prefix="/api/datasets")


def _dataset(db: Session, project_id: str):
    p = get_project(db, project_id)
    if p.kind != "dataset":
        raise HTTPException(400, {"message": "This is a paper study, not a dataset project.",
                                  "hint": "Open it as a paper study.", "kind": p.kind, "open": f"/papers/{p.id}"})
    return p


@router.get("/{project_id}")
def get_dataset(project_id: str, db: Session = Depends(get_db)) -> dict:
    return dataset_state(db, _dataset(db, project_id))


class AssessIn(BaseModel):
    question: str = Field(min_length=3, max_length=500)


@router.post("/{project_id}/assess")
def assess_question(project_id: str, body: AssessIn, db: Session = Depends(get_db)) -> dict:
    project = _dataset(db, project_id)
    prof = current_profile(db, project_id)
    if prof is None:
        raise HTTPException(409, {"message": "The dataset has not been profiled yet.", "hint": "Wait for profiling to finish on the project page; if it failed, upload the file again or retry there."})
    data = latest_file(db, project_id, "data")
    if data is None:
        raise HTTPException(409, {"message": "No dataset has been uploaded.", "hint": "Upload a CSV, Excel (.xlsx) or Parquet file on the project page."})
    profile = effective_profile(prof.data, column_overrides(project))
    out, stamp = assess(body.question, profile, file_ref(data), repair_state(project, profile))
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


class ColumnTypeIn(BaseModel):
    column: str = Field(min_length=1, max_length=500)
    kind: str | None = None  # None (or the inferred type) clears the correction


@router.put("/{project_id}/column-types")
def set_column_type(project_id: str, body: ColumnTypeIn, db: Session = Depends(get_db)) -> dict:
    """Correct (or reset) the inferred type of one column. Approved plans keep the types they were approved with."""
    project = _dataset(db, project_id)
    prof = current_profile(db, project_id)
    if prof is None:
        raise HTTPException(409, {"message": "The dataset has not been profiled yet.", "hint": "Wait for profiling to finish on the project page; if it failed, upload the file again or retry there."})
    in_data = any(c["name"] == body.column for c in prof.data["columns"])
    if not (body.kind is None and not in_data and body.column in column_overrides(project)):
        err = check_override(prof.data, body.column, body.kind)
        if err:
            raise HTTPException(400, err)
    inferred = next((c["kind"] for c in prof.data["columns"] if c["name"] == body.column), None)
    db.close()  # update_state opens its own session

    def change(state: dict) -> dict:
        # Read and written under the state lock: simultaneous changes to other columns are all kept.
        overrides = {str(k): str(v) for k, v in (state.get("column_overrides") or {}).items()}
        if body.kind is None or body.kind == inferred or not in_data:
            overrides.pop(body.column, None)  # (a correction left over from an earlier data version is just removed)
        else:
            overrides[body.column] = body.kind
        notes = {k: v for k, v in (state.get("column_override_notes") or {}).items() if k != body.column}
        return {"column_overrides": overrides, "column_override_notes": notes}  # the type is yours from now on
    updates = update_state(project_id, change) or {}
    return {"column_overrides": updates.get("column_overrides", {})}


class RepairIn(BaseModel):
    id: str = Field(min_length=1, max_length=20000)  # repair ids contain the column's name, which can be long
    decision: str | None = None  # approved | declined | None (back to the proposal)
    sig: str | None = Field(default=None, max_length=64)  # the proposal the page showed; refused if it changed


@router.put("/{project_id}/repairs")
def set_repair(project_id: str, body: RepairIn, db: Session = Depends(get_db)) -> dict:
    """Approve or decline a proposed data repair (once, for the dataset). New plans use the decision; existing plans
    keep the repairs they were drafted with and say when the decisions changed since."""
    project = _dataset(db, project_id)
    prof = current_profile(db, project_id)
    if prof is None:
        raise HTTPException(409, {"message": "The dataset has not been profiled yet.", "hint": "Wait for profiling to finish on the project page."})
    profile = effective_profile(prof.data, column_overrides(project))
    current = next((i for i in repair_state(project, profile)["items"] if i["id"] == body.id), None)
    if body.sig and current is not None and current["sig"] != body.sig:
        raise HTTPException(409, {"message": "This repair changed since the page was loaded (the data file was "
                                             "replaced, so it now covers other values).",
                                  "hint": "Reload the page and decide on the repair as it is now.", "code": "stale"})
    try:
        decide(project, profile, body.id, body.decision)  # refused here, with its reason, if it cannot be decided
    except ValueError as exc:
        raise HTTPException(400, {"message": str(exc), "hint": "Reload the page: the proposed repairs may have changed with a new data version."})
    db.close()  # update_state opens its own session
    from types import SimpleNamespace

    # Decided again on the state as it is under the lock, so simultaneous decisions on other repairs are all kept.
    update_state(project_id, lambda st: {"data_repairs": decide(SimpleNamespace(state=st), profile, body.id, body.decision)})
    from ..db import session_scope
    from ..models import Project

    with session_scope() as s2:
        return repair_state(s2.get(Project, project_id), profile)
