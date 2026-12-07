"""Decision variants: run a reproduction plan once per alternative choice of its researcher decisions.

When a paper leaves choices open (how zeros are handled before a log, which robust standard errors, whether
estimates are weighted), a partial match is often explained by one of them. Instead of editing and rerunning
by hand, the user approves a small, listed set of variants; each is an ordinary plan + run, so every variant
keeps its own code, provenance and comparison.

A *family* is the set of approved plans for one result that differ only in their decisions. Its *base* is the
plan as drafted (fewest decisions changed by the user, then the earliest), so every member's page tells the
same story. Effects are judged from the computed values, never from match counts alone.
"""
from __future__ import annotations

import copy
import itertools
import math
import threading

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Plan, Run

MAX_VARIANTS = 8
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _relevant(data: dict, d: dict) -> bool:
    """Decisions the generated code actually uses for this kind of result."""
    if d.get("kind") in {"se_type", "weights"}:
        return (data.get("analysis") or {}).get("type") == "regression"
    return True


def _open_decisions(data: dict) -> list[dict]:
    return [d for d in data.get("sample", {}).get("decisions", [])
            if len(d.get("options", [])) > 1 and _relevant(data, d)]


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


def _key(choices: dict) -> tuple:
    return tuple(sorted((k, str(v)) for k, v in choices.items()))


def proposed_specs(data: dict) -> tuple[str, list[dict]]:
    """Return (mode, specs). Every combination when that is at most MAX_VARIANTS runs, else one change at a time."""
    decs = _open_decisions(data)
    if not decs:
        return "none", []
    base = {d["id"]: d["choice"] for d in decs}
    n_combos = math.prod(len(d["options"]) for d in decs)
    if n_combos - 1 <= MAX_VARIANTS:
        specs = [dict(zip(base, combo)) for combo in itertools.product(*[[o["value"] for o in d["options"]] for d in decs])]
        return "all", [s for s in specs if s != base]
    specs = [{**base, d["id"]: o["value"]} for d in decs for o in d["options"] if o["value"] != d["choice"]]
    return "one_at_a_time", specs[:MAX_VARIANTS]


def _candidates(db: Session, plan: Plan) -> list[Plan]:
    """``plan`` plus the approved template plans for the same result that differ from it only in decisions."""
    from .compare import plan_diff

    target = plan.data.get("target", {}).get("id")
    data_id = ((plan.data.get("materials") or {}).get("data") or {}).get("file_id")  # variants share one data file
    plans = db.scalars(select(Plan).where(Plan.project_id == plan.project_id, Plan.kind == "reproduction")
                       .order_by(Plan.created_at)).all()
    out = []
    for p in plans:
        if p.id == plan.id:
            out.append(p)
        elif (p.status in {"approved", "superseded"} and p.data.get("approach") != "authors_code"
              and p.data.get("target", {}).get("id") == target
              and ((p.data.get("materials") or {}).get("data") or {}).get("file_id") == data_id
              and all(r["path"].startswith("decision.") for r in plan_diff(plan.data, p.data))):
            out.append(p)
    return out


def _n_user_changed(p: Plan) -> int:
    return sum(1 for d in p.data.get("sample", {}).get("decisions", []) if d.get("user_changed"))


def base_of(db: Session, plan: Plan) -> tuple[Plan, list[Plan]]:
    """The family's base plan (the plan as drafted) and all members, oldest first."""
    members = _candidates(db, plan)
    approved = [p for p in members if p.status in {"approved", "superseded"}] or members
    base = min(approved, key=lambda p: (_n_user_changed(p), p.created_at))
    return base, members


def _choices(plan: Plan, decs: list[dict]) -> dict:
    by_id = {d["id"]: d["choice"] for d in plan.data.get("sample", {}).get("decisions", [])}
    return {d["id"]: by_id.get(d["id"]) for d in decs}


def _computed(run: Run | None) -> dict:
    return {r["key"]: r.get("computed") for r in ((run.comparison or {}).get("rows", []) if run else [])}


def _effect(base_run: Run | None, base_row: dict, singles: list[tuple[dict, Run]]) -> str:
    """How changing one decision (all else equal) affects the result, judged from the computed values."""
    if not singles or base_run is None or base_run.status != "succeeded":
        return "untested"
    bv = _computed(base_run)
    moved = False
    for _, run in singles:
        rv = _computed(run)
        for k in set(bv) | set(rv):
            a, b = bv.get(k), rv.get(k)
            if (a is None) != (b is None) or (a is not None and b is not None and abs(a - b) > 1e-12 * max(1, abs(a))):
                moved = True
    if not moved:
        return "no_change"
    if not base_row.get("n_checked"):
        return "changes_unchecked"
    deltas = {(row.get("n_matched") or 0) - (base_row.get("n_matched") or 0) for row, _ in singles}
    if deltas == {0}:
        return "within_rounding"
    return "worse" if max(deltas) <= 0 else "better" if min(deltas) >= 0 else "mixed"


def summary(db: Session, plan: Plan) -> dict:
    base, members = base_of(db, plan)
    decs = _open_decisions(base.data)
    sources: dict[str, int] = {}
    for d in decs:
        ev = d.get("evidence_original", d.get("evidence"))
        sources[ev] = sources.get(ev, 0) + 1
    combos: dict[tuple, dict] = {}
    for p in members:
        runs = db.scalars(select(Run).where(Run.plan_id == p.id).order_by(Run.created_at.desc())).all()
        if not runs and p.id != base.id:
            continue
        done = next((r for r in runs if r.status not in {"queued", "running"}), None)
        busy = any(r.status in {"queued", "running"} for r in runs)
        ch = _choices(p, decs)
        key = _key(ch)
        row = combos.get(key)
        # One row per combination: the base plan's row wins, otherwise the most recent finished run.
        newer = row is None or (done is not None and (row["_done"] is None or done.created_at > row["_done"].created_at))
        if row is None or p.id == base.id or (not row["is_base"] and newer):
            cmp = (done.comparison or {}) if done else {}
            combos[key] = {
                "plan_id": p.id, "title": p.title, "is_base": p.id == base.id,
                "choices": {d["id"]: _label(d, ch.get(d["id"])) for d in decs},
                "changed": [d["id"] for d in decs if ch.get(d["id"]) != d["choice"]],
                "run": done.to_dict(full=False) if done else None, "_done": done,
                "n_matched": cmp.get("n_matched"), "n_checked": cmp.get("n_checked"),
                "n_runs": (row["n_runs"] if row else 0) + len(runs), "running": busy or bool(row and row["running"]),
            }
        else:
            row["n_runs"] += len(runs)
            row["running"] = row["running"] or busy
    rows = list(combos.values())
    base_row = next((r for r in rows if r["is_base"]), {})
    effects = []
    for d in decs:
        singles = [(r, r["_done"]) for r in rows if r["changed"] == [d["id"]] and r["_done"] is not None]
        effects.append({"id": d["id"], "short": _short_label(d),
                        "effect": _effect(base_row.get("_done"), base_row, singles)})
    rows.sort(key=lambda r: (not r["is_base"], -(r["n_matched"] if r["n_matched"] is not None else -1)))
    for r in rows:
        r.pop("_done", None)
    checked = [r for r in rows if r["n_checked"]]
    top = max((r["n_matched"] for r in checked), default=None)
    mode, specs = proposed_specs(base.data)
    tried = {_key(_choices(p, decs)) for p in members}
    todo = [s for s in specs if _key(s) not in tried]
    return {"base_id": base.id, "base_title": base.title, "mode": mode, "max": MAX_VARIANTS,
            "decision_sources": sources,
            "decisions": [{"id": d["id"], "short": _short_label(d), "question": d["question"], "options": d["options"],
                           "choice": d["choice"]} for d in decs],
            "rows": rows, "sensitivity": effects,
            "best": None if top is None else {"n_matched": top, "n_checked": max(r["n_checked"] for r in checked),
                                               "n_combinations": sum(1 for r in checked if r["n_matched"] == top)},
            "proposed": [{"choices": {d["id"]: _label(d, s[d["id"]]) for d in decs},
                          "changed": [d["id"] for d in decs if s[d["id"]] != d["choice"]]} for s in todo]}


def create_variants(db: Session, plan: Plan) -> list[str]:
    """Create, approve and start every proposed variant not tried yet. Returns the new run ids."""
    from .plans import PlanError, approve, start_run

    if plan.kind != "reproduction" or plan.data.get("approach") == "authors_code":
        raise PlanError("Decision variants are available for reproduction plans rebuilt from the paper.")
    if plan.status != "approved":
        raise PlanError("Approve the plan before running its variants.")
    base, _ = base_of(db, plan)
    with _locks_guard:
        lock = _locks.setdefault(base.id, threading.Lock())
    with lock:  # two simultaneous requests must not create the same variants twice
        db.expire_all()
        base, members = base_of(db, plan)
        decs = _open_decisions(base.data)
        by_id = {d["id"]: d for d in decs}
        tried = {_key(_choices(p, decs)) for p in members}
        _, specs = proposed_specs(base.data)
        run_ids = []
        for spec in specs:
            if _key(spec) in tried:
                continue
            data = copy.deepcopy(base.data)
            data.pop("column_types", None)
            changed = []
            for d in data["sample"]["decisions"]:
                if d["id"] in spec and spec[d["id"]] != d["choice"]:
                    before, after = _label(by_id[d["id"]], d["choice"]), _label(by_id[d["id"]], spec[d["id"]])
                    d.update({"evidence_original": d.get("evidence_original", d.get("evidence")), "evidence": "user",
                              "user_changed": True, "variant_choice": True, "choice": spec[d["id"]], "sources": [],
                              "rationale": f"Variant of plan {base.id} (“{base.title}”): {before} → {after}, run to "
                                           "test how sensitive the result is to this decision. Not a choice made "
                                           "by the paper or its authors."})
                    changed.append(after)
            data["variant_of"], data["variant"] = base.id, spec
            p = Plan(project_id=base.project_id, kind="reproduction",
                     title=f"{base.title} — variant: {'; '.join(changed)}"[:300], status="draft", data=data,
                     parent_id=base.id)
            db.add(p)
            db.flush()
            approve(db, p)
            db.commit()
            run_ids.append(start_run(db, p).id)
        return run_ids
