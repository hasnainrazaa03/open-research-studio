"""Decision variants: run a reproduction plan once per alternative choice of its researcher decisions.

When a paper leaves choices open (how zeros are handled before a log, which robust standard errors, whether
estimates are weighted), a partial match is often explained by one of them. Instead of editing and rerunning
by hand, the user approves a small, listed set of variants; each is an ordinary plan + run, so every variant
keeps its own code, provenance and comparison. The table of variants shows which combination matches.

Variant plans store ``variant_of`` (the root plan) and ``variant`` ({decision id: choice}) in their data.
"""
from __future__ import annotations

import copy
import itertools

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Plan, Run

MAX_VARIANTS = 8


def _open_decisions(data: dict) -> list[dict]:
    return [d for d in data.get("sample", {}).get("decisions", []) if len(d.get("options", [])) > 1]


def _label(d: dict, value) -> str:
    return next((o["label"] for o in d["options"] if o["value"] == value), str(value))


def _short_label(d: dict) -> str:
    kind = d.get("kind")
    if kind == "log_zero":
        return f"Zeros in {d.get('column', 'the logged variable')}"
    if kind == "se_type":
        return "Robust standard errors"
    if kind == "weights":
        return "Weights"
    q = d.get("question", d.get("id", ""))
    return q if len(q) <= 40 else q[:39] + "…"


def proposed_specs(data: dict) -> tuple[str, list[dict]]:
    """Return (mode, specs). Every combination when that is at most MAX_VARIANTS runs, else one change at a time."""
    decs = _open_decisions(data)
    if not decs:
        return "none", []
    base = {d["id"]: d["choice"] for d in decs}
    n_combos = 1
    for d in decs:
        n_combos *= len(d["options"])
    if n_combos - 1 <= MAX_VARIANTS:
        specs = [dict(zip(base, combo)) for combo in itertools.product(*[[o["value"] for o in d["options"]] for d in decs])]
        return "all", [s for s in specs if s != base]
    specs = []
    for d in decs:
        for o in d["options"]:
            if o["value"] != d["choice"]:
                specs.append({**base, d["id"]: o["value"]})
    return "one_at_a_time", specs[:MAX_VARIANTS]


def root_of(plan: Plan) -> str:
    return plan.data.get("variant_of") or plan.id


def family(db: Session, root: Plan) -> list[Plan]:
    """The root plan and its variants, oldest first: plans created as its variants, and approved plans for the
    same result that differ from it only in researcher decisions (e.g. a rerun edited by hand)."""
    from .compare import plan_diff

    plans = db.scalars(select(Plan).where(Plan.project_id == root.project_id, Plan.kind == "reproduction")
                       .order_by(Plan.created_at)).all()
    target = root.data.get("target", {}).get("id")
    out = []
    for p in plans:
        if p.id == root.id:
            out.append(p)
        elif p.data.get("target", {}).get("id") != target or p.data.get("approach") == "authors_code":
            continue
        elif p.data.get("variant_of") == root.id or (
                p.status == "approved" and all(r["path"].startswith("decision.") for r in plan_diff(root.data, p.data))):
            out.append(p)
    return out


def _choices(plan: Plan) -> dict:
    return {d["id"]: d["choice"] for d in _open_decisions(plan.data)}


def summary(db: Session, plan: Plan) -> dict:
    root = db.get(Plan, root_of(plan)) or plan
    decs = _open_decisions(root.data)
    members = family(db, root)
    tried = {tuple(sorted(_choices(p).items())) for p in members}
    mode, specs = proposed_specs(root.data)
    todo = [s for s in specs if tuple(sorted(s.items())) not in tried]
    rows = []
    for p in members:
        run = db.scalar(select(Run).where(Run.plan_id == p.id).order_by(Run.created_at.desc()).limit(1))
        if run is None and p.id != root.id:
            continue
        cmp = (run.comparison or {}) if run else {}
        ch = _choices(p)
        rows.append({"plan_id": p.id, "title": p.title, "is_root": p.id == root.id,
                     "choices": {d["id"]: _label(d, ch.get(d["id"])) for d in decs},
                     "changed": [d["id"] for d in decs if ch.get(d["id"]) != d["choice"]],
                     "run": run.to_dict(full=False) if run else None,
                     "n_matched": cmp.get("n_matched"), "n_checked": cmp.get("n_checked")})
    # One row per combination of choices: the root first, otherwise the most recent run.
    by_combo: dict[tuple, dict] = {}
    for r in rows:
        key = tuple(sorted(r["choices"].items()))
        prev = by_combo.get(key)
        if prev is None:
            by_combo[key] = {**r, "n_runs": 1}
            continue
        keep = prev if prev["is_root"] else r
        by_combo[key] = {**keep, "n_runs": prev["n_runs"] + 1}
    rows = sorted(by_combo.values(), key=lambda r: (-(r["n_matched"] if r["n_matched"] is not None else -1),
                                                     not r["is_root"]))
    # Which decisions matter: compare each single-decision variant with the root's result.
    root_row = next((r for r in rows if r["is_root"]), None)
    sensitivity = []
    for d in decs:
        singles = [r for r in rows if r["changed"] == [d["id"]] and r["n_matched"] is not None]
        if not singles or root_row is None or root_row["n_matched"] is None:
            effect = "untested"
        else:
            deltas = {r["n_matched"] - root_row["n_matched"] for r in singles}
            effect = ("none" if deltas == {0} else "worse" if max(deltas) <= 0 else
                      "better" if min(deltas) >= 0 else "mixed")
        sensitivity.append({"id": d["id"], "short": _short_label(d), "effect": effect})
    return {"root_id": root.id, "root_title": root.title, "mode": mode, "max": MAX_VARIANTS,
            "decisions": [{"id": d["id"], "short": _short_label(d), "question": d["question"], "options": d["options"],
                           "choice": d["choice"]} for d in decs],
            "rows": rows, "sensitivity": sensitivity,
            "proposed": [{"choices": {d["id"]: _label(d, s[d["id"]]) for d in decs},
                          "changed": [d["id"] for d in decs if s[d["id"]] != d["choice"]]} for s in todo]}


def create_variants(db: Session, plan: Plan) -> list[str]:
    """Create, approve and start every proposed variant not tried yet. Returns the new run ids."""
    from .plans import PlanError, approve, start_run

    root = db.get(Plan, root_of(plan)) or plan
    if root.kind != "reproduction" or root.data.get("approach") == "authors_code":
        raise PlanError("Decision variants are available for reproduction plans rebuilt from the paper.")
    if root.status != "approved":
        raise PlanError("Approve the plan before running its variants.")
    decs = {d["id"]: d for d in _open_decisions(root.data)}
    tried = {tuple(sorted(_choices(p).items())) for p in family(db, root)}
    _, specs = proposed_specs(root.data)
    run_ids = []
    for spec in specs:
        if tuple(sorted(spec.items())) in tried:
            continue
        data = copy.deepcopy(root.data)
        data.pop("column_types", None)
        changed = []
        for d in data["sample"]["decisions"]:
            if d["id"] in spec and spec[d["id"]] != d["choice"]:
                d["evidence_original"] = d.get("evidence_original", d.get("evidence"))
                d.update({"choice": spec[d["id"]], "evidence": "user", "user_changed": True,
                          "rationale": (d.get("rationale", "") + " Variant run to test this decision.").strip()})
                changed.append(_label(decs[d["id"]], spec[d["id"]]))
        data["variant_of"], data["variant"] = root.id, spec
        title = f"{root.title} — variant: {'; '.join(changed)}"[:300]
        p = Plan(project_id=root.project_id, kind="reproduction", title=title, status="draft", data=data,
                 parent_id=root.id)
        db.add(p)
        db.flush()
        approve(db, p)
        db.commit()
        run_ids.append(start_run(db, p).id)
    return run_ids
