"""Shared plan + run API (both offerings)."""
from __future__ import annotations

import json
import threading

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Note, Plan, Project, Run
from ..services import plans as plan_service
from ..services.common import file_ref, latest_artifact, latest_file
from ..services import variants
from ..services.compare import comparable, compare_runs
from ..services.exports import notebook, run_bundle, run_summary, script_name

router = APIRouter(prefix="/api")


def _plan(db: Session, plan_id: str) -> Plan:
    p = db.get(Plan, plan_id)
    if p is None:
        raise HTTPException(404, {"message": "Plan not found.", "hint": "It may have been deleted with its project. Open the project and choose a plan again."})
    return p


def _run(db: Session, run_id: str) -> Run:
    r = db.get(Run, run_id)
    if r is None:
        raise HTTPException(404, f"Run {run_id} was not found. It may have been deleted with its project.")
    return r


@router.get("/plans/{plan_id}")
def get_plan(plan_id: str, db: Session = Depends(get_db)) -> dict:
    return plan_service.plan_view(db, _plan(db, plan_id))


class PlanUpdate(BaseModel):
    data: dict
    title: str | None = Field(default=None, max_length=300)
    if_match: str | None = Field(default=None, max_length=64)  # the plan's etag when the editor loaded it


class ApproveIn(BaseModel):
    if_match: str | None = Field(default=None, max_length=64)


# Plan check-then-write must not interleave: two near-simultaneous saves/approvals would both pass the check.
_plan_lock = threading.Lock()


def _stale(exc: "plan_service.StaleEdit") -> HTTPException:
    return HTTPException(409, {"message": str(exc), "code": "stale", "latest_id": exc.latest_id})


@router.put("/plans/{plan_id}")
def update_plan(plan_id: str, body: PlanUpdate, db: Session = Depends(get_db)) -> dict:
    with _plan_lock:
        db.expire_all()
        plan = _plan(db, plan_id)
        if plan.status == "superseded":
            newer = plan_service.newer_version(db, plan)
            raise _stale(plan_service.StaleEdit("This plan version was replaced by a newer one. Open the latest "
                                                "version to keep working.", newer.id if newer else plan.id))
        try:
            plan_service.check_fresh(db, plan, body.if_match)
        except plan_service.StaleEdit as exc:
            raise _stale(exc) from exc
        shape = plan_service.shape_errors(plan.kind, body.data)
        if shape:  # refused before anything is saved: a malformed plan could not even be opened again
            raise HTTPException(422, {"message": "The plan is not in the expected shape.", "errors": shape})
        new = plan_service.update_plan(db, plan, body.data, body.title)
        db.commit()
    return plan_service.plan_view(db, new)


@router.post("/plans/{plan_id}/approve")
def approve_plan(plan_id: str, body: ApproveIn | None = None, db: Session = Depends(get_db)) -> dict:
    with _plan_lock:
        db.expire_all()
        plan = _plan(db, plan_id)
        if body and body.if_match and body.if_match != plan_service.plan_etag(plan):
            raise _stale(plan_service.StaleEdit("This plan was changed elsewhere (in another tab, window or by another "
                                                "person) after you reviewed it. Load the latest version and review it "
                                                "before approving.", plan.id))
        try:
            plan_service.approve(db, plan)
        except plan_service.PlanError as exc:
            raise HTTPException(422, {"message": str(exc), "errors": exc.errors}) from exc
        db.commit()
    return plan_service.plan_view(db, plan)


class CommitIn(BaseModel):
    expectation: str = Field(default="", max_length=4000)
    if_match: str | None = Field(default=None, max_length=200)


@router.post("/plans/{plan_id}/commit")
def commit_plan(plan_id: str, body: CommitIn, db: Session = Depends(get_db)) -> dict:
    """Commit an approved plan before its first run (see services/commitments.py; not proof of time)."""
    from ..services import commitments

    with _plan_lock:
        db.expire_all()
        plan = _plan(db, plan_id)
        if body.if_match and body.if_match != plan_service.plan_etag(plan):
            newer = plan_service.newer_version(db, plan) if plan.status == "superseded" else None
            raise _stale(plan_service.StaleEdit("This plan was changed elsewhere after you reviewed it. Load the latest "
                                                "version before committing it.", newer.id if newer else plan.id))
        try:
            commitments.commit(db, plan, body.expectation)
        except commitments.CommitError as exc:
            raise HTTPException(409, {"message": str(exc)}) from exc
        db.commit()
    return plan_service.plan_view(db, plan)


@router.post("/plans/{plan_id}/run")
def run_plan(plan_id: str, db: Session = Depends(get_db)) -> dict:
    with _plan_lock:  # never at the same instant as a commitment of this plan
        db.expire_all()
        plan = _plan(db, plan_id)
        try:
            run = plan_service.start_run(db, plan)
        except plan_service.PlanError as exc:
            raise HTTPException(422, {"message": str(exc), "errors": exc.errors}) from exc
    return run.to_dict(full=False)


@router.post("/plans/{plan_id}/use-latest-data")
def plan_use_latest_data(plan_id: str, db: Session = Depends(get_db)) -> dict:
    """Point a plan at the project's current data file (a new draft version when the plan was approved)."""
    with _plan_lock:
        db.expire_all()
        try:
            new = plan_service.use_latest_data(db, _plan(db, plan_id))
        except plan_service.StaleEdit as exc:
            raise _stale(exc) from exc
        except plan_service.PlanError as exc:
            raise HTTPException(422, {"message": str(exc), "errors": exc.errors}) from exc
        db.commit()
    return plan_service.plan_view(db, new)


@router.post("/plans/{plan_id}/use-current-repairs")
def plan_use_current_repairs(plan_id: str, db: Session = Depends(get_db)) -> dict:
    """Bring an analysis plan up to the dataset's current data repairs (a new draft version when it was approved)."""
    with _plan_lock:
        db.expire_all()
        try:
            new = plan_service.use_current_repairs(db, _plan(db, plan_id))
        except plan_service.StaleEdit as exc:
            raise _stale(exc) from exc
        except plan_service.PlanError as exc:
            raise HTTPException(422, {"message": str(exc), "errors": exc.errors}) from exc
        db.commit()
    return plan_service.plan_view(db, new)


@router.get("/plans/{plan_id}/variants")
def get_variants(plan_id: str, db: Session = Depends(get_db)) -> dict:
    """The decision variants of a reproduction plan: which were run, how each compared, and which could still run."""
    return variants.summary(db, _plan(db, plan_id))


@router.post("/plans/{plan_id}/variants")
def run_variants(plan_id: str, db: Session = Depends(get_db)) -> dict:
    """Approve and start the proposed variants (listed by GET first). Each is an ordinary plan and run."""
    try:
        run_ids = variants.create_variants(db, _plan(db, plan_id))
    except plan_service.PlanError as e:
        raise HTTPException(422, {"message": str(e), "errors": e.errors})
    return {"run_ids": run_ids}


_extend_lock = threading.Lock()


@router.post("/runs/{run_id}/extend")
def extend_run(run_id: str, again: bool = False, db: Session = Depends(get_db)) -> dict:
    """Replicate, then extend: a new dataset project starting from this reproduction (labelled as an extension).
    An existing extension of the run is opened instead, unless ``again`` asks for another one."""
    from ..services.extensions import ExtendError, extend, extensions_of

    with _extend_lock:  # two clicks or two tabs must not make two identical projects
        db.expire_all()
        run = _run(db, run_id)
        existing = extensions_of(db, run.project_id, run.id)
        if existing and not again:
            return {"project_id": existing[-1]["project_id"], "title": existing[-1]["title"], "existing": True}
        try:
            proj = extend(db, run)
        except ExtendError as exc:
            raise HTTPException(409, {"message": str(exc)}) from exc
    return {"project_id": proj.id, "title": proj.title, "existing": False}


def _sweep_profile(db: Session, plan) -> dict | None:
    """The profile the plan sees: its data file's, with the column types the plan was approved with."""
    import copy

    from ..models import Project
    from ..services.common import current_profile
    from ..services.datasets.overrides import column_overrides, effective_profile

    prof = current_profile(db, plan.project_id)
    if prof is None:
        return None
    eff = copy.deepcopy(effective_profile(prof.data, column_overrides(db.get(Project, plan.project_id))))
    pinned = plan.data.get("column_types") or {}
    for c in eff.get("columns", []):
        if c["name"] in pinned:
            c["kind"] = pinned[c["name"]]
    return eff


@router.get("/plans/{plan_id}/sweep")
def get_sweep(plan_id: str, db: Session = Depends(get_db)) -> dict:
    """A dataset analysis's robustness sweep: its result beside each variant of a settled choice (exploratory)."""
    from ..services.common import current_profile
    from ..services.datasets import sweep

    plan = _plan(db, plan_id)
    if plan.kind != "analysis":
        raise HTTPException(400, {"message": "A robustness sweep is for dataset analyses; reproductions use “Try the "
                                             "other decisions”."})
    return sweep.summary(db, plan, _sweep_profile(db, plan))


@router.post("/plans/{plan_id}/sweep")
def start_sweep(plan_id: str, db: Session = Depends(get_db)) -> dict:
    """Approve and start a variant for every settled choice not tried yet (see GET). Each is an ordinary plan and run."""
    from ..services.common import current_profile
    from ..services.datasets import sweep

    plan = _plan(db, plan_id)
    prof = _sweep_profile(db, plan)
    if prof is None:
        raise HTTPException(409, {"message": "The data has no profile yet."})
    try:
        run_ids = sweep.run_sweep(db, plan, prof)
    except plan_service.PlanError as e:
        raise HTTPException(422, {"message": str(e), "errors": e.errors})
    return {"run_ids": run_ids}


@router.get("/plans/{plan_id}/commitment.json")
def commitment_record(plan_id: str, db: Session = Depends(get_db)) -> Response:
    """The plan's commitment record, whole, so that anyone can recompute its fingerprint."""
    from ..services import commitments

    c = commitments.for_plan(db, _plan(db, plan_id))
    if c is None:
        raise HTTPException(404, {"message": "This plan is not committed."})
    return Response(json.dumps(commitments.full_record(c), indent=1, default=str), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="commitment_{c["id"]}.json"'})


@router.delete("/plans/{plan_id}")
def delete_plan(plan_id: str, db: Session = Depends(get_db)) -> dict:
    from ..services import commitments
    from ..services.datasets.sweep import members

    plan = _plan(db, plan_id)
    if plan.kind == "analysis" and members(db, plan):
        raise HTTPException(409, {"message": "This plan has sweep variants; it is kept as the result they are "
                                             "compared with."})
    if commitments.for_plan(db, plan):
        raise HTTPException(409, {"message": "This plan is committed; it is kept as the record of what was planned.",
                                  "hint": "Edit it instead: an edit makes a new version, reported as exploratory."})
    if db.scalar(select(Run).where(Run.plan_id == plan_id).limit(1)):
        raise HTTPException(409, {"message": "This plan has runs; it is kept as part of their record.", "hint": "Edit it instead: editing an approved plan creates a new version, and past runs keep this one."})
    for n in db.scalars(select(Note).where(Note.ref_kind == "plan", Note.ref_id == plan_id)):
        n.ref_kind, n.ref_id, n.ref_label = None, None, ""  # keep the note, drop the dead link
        n.body = n.body + f"\n\n(Written about plan “{plan.title}”, since deleted.)"
    db.delete(plan)
    db.commit()
    return {"deleted": plan_id}


@router.get("/runs")
def list_runs(project_id: str | None = None, db: Session = Depends(get_db)) -> list[dict]:
    q = select(Run).order_by(Run.created_at.desc()).limit(200)
    if project_id:
        q = q.where(Run.project_id == project_id)
    return [r.to_dict(full=False) for r in db.scalars(q)]


@router.get("/runs/compare")
def compare(a: str, b: str, db: Session = Depends(get_db)) -> dict:
    """Compare two runs of the same project. The earlier run is always shown as A."""
    ra, rb = _run(db, a), _run(db, b)
    problem = comparable(ra, rb)
    if problem:
        raise HTTPException(400, problem)
    if (ra.created_at or 0) > (rb.created_at or 0):
        ra, rb = rb, ra
    p = db.get(Project, ra.project_id)
    return {**compare_runs(ra, rb), "project": p.to_dict() if p else None}


@router.get("/runs/{run_id}")
def get_run(run_id: str, db: Session = Depends(get_db)) -> dict:
    r = _run(db, run_id)
    p = db.get(Project, r.project_id)
    from ..services.commitments import run_status as commitment_status
    from ..services.papers.sample_flow import paper_of

    from ..services.extensions import extensions_of

    from ..services.explain import cell_keys

    out = {**r.to_dict(full=True), "project": p.to_dict() if p else None, "commitment": commitment_status(db, r),
           "cell_keys": cell_keys(r) if r.status == "succeeded" else {},
           "extensions": extensions_of(db, r.project_id, r.id) if r.kind == "reproduction" else [],
           "current_data": file_ref(latest_file(db, r.project_id, "data")), "paper_compared": paper_of(db, r)}
    ext = (r.plan_snapshot or {}).get("extension_of") or {}
    if ext.get("run_id"):  # whether the reproduction it extends still exists (its paper project may be deleted)
        out["extension_source_exists"] = db.get(Run, ext["run_id"]) is not None
    if r.kind == "reproduction" and r.status not in {"queued", "running"} and "sample_flow" not in (r.comparison or {}):
        # Runs made before the sample-flow ledger existed: computed from what they recorded (not stored), and only
        # against the paper they were made with.
        from ..services.papers.sample_flow import ledger_for

        out["comparison"] = {**(r.comparison or {}), "sample_flow": ledger_for(db, r)}
    if r.kind == "reproduction" and r.status == "succeeded" and r.code_origin != "uploaded":
        # How the conclusion holds across the variants of the open decisions (computed now: variants run later).
        from ..services.papers.verdicts import robustness

        out["comparison"] = {**out["comparison"], "robustness": robustness(db, r)}
    return out


@router.get("/runs/{run_id}/explain")
def explain_number(run_id: str, ref: str, db: Session = Depends(get_db)) -> dict:
    """Where a number on the run came from (7.2): its table cell, code lines, second computation and the steps before
    it. ``ref`` is a recorded value's key, "metric:<name>" or "cell:<table id>:<row>:<column>"."""
    from ..services.explain import explain

    r = _run(db, run_id)
    try:
        return explain(r, ref)
    except KeyError:
        raise HTTPException(404, "This run has no such number.") from None


@router.get("/runs/{run_id}/export/{fmt}")
def export_run(run_id: str, fmt: str, include_inputs: bool = False, db: Session = Depends(get_db)) -> Response:
    r = _run(db, run_id)
    p = db.get(Project, r.project_id)
    if fmt == "explorable":
        from ..services.explorable import explorable_html

        try:
            page = explorable_html(db, r)
        except ValueError as exc:
            raise HTTPException(400, {"message": str(exc)}) from exc
        return Response(page, media_type="text/html; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="explorable-report-{r.id}.html"'})
    if fmt == "script":
        return Response(r.code, media_type="text/x-python",
                        headers={"Content-Disposition": f'attachment; filename="{script_name(r)}"'})
    if fmt == "notebook":
        return Response(json.dumps(notebook(r), indent=1), media_type="application/x-ipynb+json",
                        headers={"Content-Disposition": f'attachment; filename="run_{r.id}.ipynb"'})
    if fmt == "summary":
        return Response(run_summary(r, p), media_type="text/markdown",
                        headers={"Content-Disposition": f'attachment; filename="run_{r.id}_summary.md"'})
    if fmt == "results":
        return Response(json.dumps({"outputs": r.outputs, "comparison": r.comparison,
                                    "interpretation": r.interpretation}, indent=1, default=str),
                        media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="run_{r.id}_results.json"'})
    if fmt == "zip":
        return Response(run_bundle(db, r, include_inputs=include_inputs), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="run_{r.id}.zip"'})
    raise HTTPException(404, {"message": "Unknown export format.", "hint": "Use one of: notebook, script, summary, results, zip."})
