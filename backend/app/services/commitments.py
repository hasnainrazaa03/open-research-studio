"""Local pre-commitment: commit an approved plan before its first run, with a record of what had already been seen.

A commitment freezes one plan version (its full content), an optional statement of what the researcher expects, and
the exposure record: the data version, whether its raw rows were opened in the app, and every run and question that
already existed in the project, with the variables those runs used. Runs of the committed version are reported as
pre-committed; any other run of the same analysis (an edited version, a variant, another plan for the same result) is
exploratory, with a field-by-field table of how its plan deviates from the commitment; runs made before the
commitment are reported as seen before committing.

Not proof of time. The record is kept on this computer, its time comes from this computer's clock, and anyone with
access to the files could change it. It shows what was planned and what had been seen, not when. Its fingerprint
(SHA-256 of the record) can be shared with someone else, or with a registry, to make later changes detectable.

Commitments are stored as project artifacts (kind "plan_commitment"), one version per commitment.
"""
from __future__ import annotations

import copy
import hashlib
import json
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Artifact, Plan, Project, Run, iso, utcnow
from .common import save_artifact

KIND = "plan_commitment"
NOT_PROOF = ("Not proof of time: the record is kept on this computer, with this computer's clock, and anyone with access "
             "to its files could change it. It shows what was planned and what had been seen, not when. Share the "
             "fingerprint with someone else (or a registry) to make later changes detectable.")


class CommitError(ValueError):
    pass


def lineage_root(db: Session, plan: Plan) -> str:
    seen = set()
    while plan.parent_id and plan.id not in seen:
        seen.add(plan.id)
        parent = db.get(Plan, plan.parent_id)
        if parent is None:
            break
        plan = parent
    return plan.id


def _variables(data: dict) -> set[str]:
    if "variables" in data:  # an analysis plan
        out: set[str] = set()
        for v in (data.get("variables") or {}).values():
            out |= set(v) if isinstance(v, list) else ({v} if isinstance(v, str) and v else set())
        return out
    a = data.get("analysis") or {}
    out = {a.get("outcome"), a.get("group")}
    for m in a.get("models") or []:
        out |= set(m.get("terms") or [])
    for r in a.get("rows") or []:
        out.add(r.get("variable"))
    return {x for x in out if x}


def _summary(r: Run) -> str:
    it, cmp = r.interpretation or {}, r.comparison or {}
    if cmp.get("verdict"):
        return {"matched": "matched the paper", "partial": "partly matched", "not_matched": "did not match",
                "could_not_check": "could not be checked"}.get(cmp["verdict"], cmp["verdict"])
    return (it.get("headline") or r.status)[:200]


def exposure(db: Session, project: Project, plan: Plan) -> dict:
    """What had already been seen in this project when the plan is committed (from the app's own records)."""
    data_ref = (plan.data.get("data") if plan.kind == "analysis" else (plan.data.get("materials") or {}).get("data")) or {}
    seen = ((project.state or {}).get("exposure") or {})
    mine = _variables(plan.data)
    runs = list(db.scalars(select(Run).where(Run.project_id == project.id).order_by(Run.created_at)))
    root = lineage_root(db, plan)
    earlier = []
    for r in runs:
        rp = db.get(Plan, r.plan_id) if r.plan_id else None
        snap = r.plan_snapshot or {}
        shared = sorted(mine & _variables(snap)) if snap else []
        earlier.append({"id": r.id, "title": r.title, "created_at": iso(r.created_at), "status": r.status,
                        "result": _summary(r), "same_analysis": bool(rp and lineage_root(db, rp) == root),
                        "shared_variables": shared})
    own_q = (plan.data.get("question") or "").strip()
    questions = [a.data.get("question") for a in db.scalars(
        select(Artifact).where(Artifact.project_id == project.id, Artifact.kind == "assessment")
        .order_by(Artifact.version)) if (a.data or {}).get("question") and a.data["question"].strip() != own_q]
    return {"data": {"name": data_ref.get("name"), "version": data_ref.get("version"),
                     "sha256": data_ref.get("sha256")},
            "profile_shown": plan.kind == "analysis",  # the profile is computed and shown when the data is added
            "raw_rows": seen.get("raw_rows"), "finding_rows": seen.get("finding_rows"),
            "earlier_runs": earlier, "questions": list(dict.fromkeys(questions))[:50]}


def fingerprint(record: dict) -> str:
    body = {k: record[k] for k in ("id", "plan_id", "plan_version", "plan_data", "committed_at", "expectation",
                                   "exposure")}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def all_commitments(db: Session, project_id: str) -> list[dict]:
    return [a.data for a in db.scalars(select(Artifact).where(Artifact.project_id == project_id, Artifact.kind == KIND)
                                       .order_by(Artifact.version))]


def for_plan(db: Session, plan: Plan) -> dict | None:
    return next((c for c in all_commitments(db, plan.project_id) if c["plan_id"] == plan.id), None)


def can_commit(db: Session, plan: Plan) -> str | None:
    """Why this plan cannot be committed, or None."""
    if plan.status != "approved":
        return "Approve the plan first: a commitment freezes the plan exactly as it will run."
    if for_plan(db, plan):
        return "This plan version is already committed."
    if db.scalar(select(Run.id).where(Run.plan_id == plan.id).limit(1)):
        return ("This plan has already been run, so committing it now would not be a pre-commitment. Its results stay "
                "exploratory; edit the plan to commit a new version before running it.")
    if plan.data.get("variant_of"):
        return "Variants created to test other decisions are exploratory by design and cannot be committed."
    return None


def commit(db: Session, plan: Plan, expectation: str) -> dict:
    why = can_commit(db, plan)
    if why:
        raise CommitError(why)
    project = db.get(Project, plan.project_id)
    record = {"id": secrets.token_hex(6), "plan_id": plan.id, "plan_version": plan.version, "plan_title": plan.title,
              "plan_kind": plan.kind, "lineage_root": lineage_root(db, plan),
              "target_id": (plan.data.get("target") or {}).get("id"), "plan_hash": plan.content_hash,
              "plan_data": copy.deepcopy(plan.data), "committed_at": iso(utcnow()),
              "expectation": (expectation or "").strip()[:4000], "exposure": exposure(db, project, plan)}
    record["fingerprint"] = fingerprint(record)
    save_artifact(db, plan.project_id, KIND, record, {"name": "local", "model": "commitment-v1"})
    return record


def public(c: dict) -> dict:
    """A commitment without the frozen plan body (for listings)."""
    return {k: v for k, v in c.items() if k != "plan_data"} | {"intact": fingerprint(c) == c.get("fingerprint")}


def run_status(db: Session, run: Run) -> dict | None:
    """How a run stands against the project's commitments: pre_committed, exploratory (with deviations), before (made
    before the commitment it would fall under), or None when the project has no commitment."""
    from .compare import plan_diff

    cs = all_commitments(db, run.project_id)
    if not cs or run.plan_id is None:
        return None
    plan = db.get(Plan, run.plan_id)
    root = lineage_root(db, plan) if plan else None
    target = ((run.plan_snapshot or {}).get("target") or {}).get("id")
    snap_version = ((run.plan_snapshot or {}).get("_plan") or {}).get("version")
    for c in cs:
        if c["plan_id"] == run.plan_id and (snap_version is None or snap_version == c["plan_version"]):
            return {"status": "pre_committed", "commitment": public(c), "deviations": []}
    related = [c for c in cs if c["lineage_root"] == root or (target and c.get("target_id") == target)
               or (plan and plan.data.get("variant_of") and c["plan_id"] == plan.data.get("variant_of"))]
    if not related:
        return {"status": "exploratory", "commitment": None, "deviations": [],
                "note": "No commitment covers this analysis: it is exploratory."}
    c = related[-1]
    if iso(run.created_at) < c["committed_at"]:
        return {"status": "before", "commitment": public(c), "deviations": [],
                "note": "Made before the commitment, and listed in its record of what had been seen."}
    snap = {k: v for k, v in (run.plan_snapshot or {}).items() if k != "_plan"}
    devs = [d for d in plan_diff(c["plan_data"], snap) if not d["path"].startswith(("suggested_filters", "commitment"))]
    return {"status": "exploratory", "commitment": public(c), "deviations": devs,
            "note": f"Deviates from the plan committed on {c['committed_at'][:16].replace('T', ' ')} UTC in "
                    f"{len(devs)} field{'s' if len(devs) != 1 else ''}." if devs else
                    "Same plan content as the commitment, but a different plan version: reported as exploratory."}


def record_seen(project: Project, what: str) -> None:
    """Note that something was shown in the app (raw rows, rows behind a data-quality finding)."""
    if what not in {"raw_rows", "finding_rows"}:
        raise CommitError("Unknown view.")
    state = dict(project.state or {})
    exp = dict(state.get("exposure") or {})
    now = iso(utcnow())
    cur = dict(exp.get(what) or {"first": now, "times": 0})
    cur["last"], cur["times"] = now, int(cur.get("times") or 0) + 1
    exp[what] = cur
    state["exposure"] = exp
    project.state = state
