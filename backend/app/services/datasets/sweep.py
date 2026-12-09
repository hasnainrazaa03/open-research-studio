"""Robustness sweep for dataset analyses: the primary (approved) analysis plus up to 8 variants, each changing one choice
the plan settled, reported as exploratory beside the primary result.

Choices a plan settles, when they apply to its data and method:
  duplicates    fully duplicated rows dropped, or kept                       (the profile found duplicates)
  codes:<col>   missing-data codes (999, -1 …) treated as missing, or as numbers   (a used column has codes)
  trim          extreme values of the outcome (outside its 1st–99th percentile) dropped   (numeric outcome)
  winsorize     extreme values of the outcome set to those percentiles               (numeric outcome)
  per_unit      one row per unit (its latest period) in panel data                   (rows repeat units)
  cluster       standard errors clustered by unit in a regression on panel data      (rows repeat units)

Each variant is an ordinary approved plan (data["variant_of"] = the primary plan, data["sweep_choice"] = the choice),
run in the sandbox like any other. The sweep never searches for a preferred result: every variant is run and shown.
"""
from __future__ import annotations

import copy
import threading

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import Plan, Run

MAX_VARIANTS = 8
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()
SWEEP_METHODS = {"descriptive", "group_comparison", "correlation", "regression", "time_trend", "prediction"}


def _col(profile: dict, name: str | None) -> dict:
    return next((c for c in profile.get("columns", []) if c["name"] == name), {})


def _outcome(data: dict) -> str | None:
    v = data.get("variables") or {}
    return v.get("outcome") or v.get("value") or v.get("target") or ((v.get("variables") or [None])[0])


def choices(data: dict, profile: dict) -> list[dict]:
    """The settled choices this plan could be varied on, each with what the primary does and what a variant would do."""
    from .codegen import _used

    method = data.get("method")
    if method not in SWEEP_METHODS:
        return []
    pre = data.get("preprocessing") or {}
    used = _used(data)
    out: list[dict] = []
    if ((profile.get("overview") or {}).get("n_duplicate_rows") or 0) > 0:
        on = bool(pre.get("drop_duplicates"))
        out.append({"id": "duplicates", "label": "Fully duplicated rows",
                    "primary": "dropped" if on else "kept", "variant": "kept" if on else "dropped"})
    for name in used:
        st = _col(profile, name).get("stats") or {}
        codes = [c["value"] for c in st.get("sentinel_values") or []]
        if codes:
            on = name in (pre.get("sentinels") or {})
            shown = ", ".join(str(int(c)) if float(c).is_integer() else str(c) for c in codes)
            out.append({"id": f"codes:{name}", "label": f"Missing-data codes in {name} ({shown})",
                        "primary": "treated as missing" if on else "analysed as numbers",
                        "variant": "analysed as numbers" if on else "treated as missing", "codes": codes})
    y = _outcome(data)
    yc = _col(profile, y)
    # (not for a 0/1 outcome analysed as a number: dropping or capping its extremes changes nothing)
    if y and yc.get("kind") == "numeric" and (yc.get("n_unique") or 3) > 2 and method != "prediction" \
            and not pre.get("outliers"):
        out.append({"id": "trim", "label": f"Extreme values of {y}", "primary": "kept as they are",
                    "variant": "dropped (outside its 1st–99th percentile)"})
        out.append({"id": "winsorize", "label": f"Extreme values of {y}", "primary": "kept as they are",
                    "variant": "set to its 1st and 99th percentile (winsorized)"})
    st = (profile.get("overview") or {}).get("structure") or {}
    if st.get("type") == "panel" and st.get("unit_column") and st.get("time_column") and method in {
            "descriptive", "group_comparison", "correlation", "regression"} and not pre.get("one_per_unit"):
        out.append({"id": "per_unit", "label": f"Rows per {st['unit_column']}",
                    "primary": "every row (units observed several times count several times)",
                    "variant": f"one row per {st['unit_column']} (its latest {st['time_column']})"})
    if st.get("type") == "panel" and st.get("unit_column") and method == "regression" \
            and not (data.get("options") or {}).get("cluster"):
        out.append({"id": "cluster", "label": "Standard errors", "primary": "robust (HC1), rows independent",
                    "variant": f"clustered by {st['unit_column']}"})
    return out[:MAX_VARIANTS]


def variant_data(data: dict, choice: dict, profile: dict) -> dict:
    d = copy.deepcopy(data)
    d.pop("column_types", None)
    d.pop("suggested_filters", None)
    pre = d.setdefault("preprocessing", {})
    cid = choice["id"]
    if cid == "duplicates":
        pre["drop_duplicates"] = not pre.get("drop_duplicates")
    elif cid.startswith("codes:"):
        name = cid.split(":", 1)[1]
        sentinels = dict(pre.get("sentinels") or {})
        if name in sentinels:
            sentinels.pop(name)
        else:
            sentinels[name] = list(choice.get("codes") or [])
        pre["sentinels"] = sentinels
    elif cid in {"trim", "winsorize"}:
        pre["outliers"] = {"column": _outcome(d), "mode": cid, "lower": 0.01, "upper": 0.99}
    elif cid == "per_unit":
        st = (profile.get("overview") or {}).get("structure") or {}
        pre["one_per_unit"] = {"unit": st["unit_column"], "time": st["time_column"], "rule": "latest"}
    elif cid == "cluster":
        st = (profile.get("overview") or {}).get("structure") or {}
        d.setdefault("options", {})["cluster"] = st["unit_column"]
        d["assumptions"] = [a for a in d.get("assumptions") or [] if "HC1" not in a] + [
            f"Standard errors are clustered by {st['unit_column']} (a variant of the plan's robust HC1 errors)."]
    d["variant_of"] = None  # set by the caller
    d["sweep_choice"] = {k: choice[k] for k in ("id", "label", "primary", "variant")}
    return d


def members(db: Session, plan: Plan) -> list[Plan]:
    return [p for p in db.scalars(select(Plan).where(Plan.project_id == plan.project_id, Plan.kind == "analysis"))
            if (p.data or {}).get("variant_of") == plan.id and (p.data or {}).get("sweep_choice")]


def run_sweep(db: Session, plan: Plan, profile: dict) -> list[str]:
    """Create, approve and run a variant for every settled choice not tried yet. Returns the new run ids."""
    from ..common import clip
    from ..plans import PlanError, approve, start_run

    if plan.kind != "analysis" or plan.data.get("variant_of"):
        raise PlanError("A robustness sweep starts from an analysis plan of your own, not from a variant.")
    if plan.status != "approved":
        raise PlanError("Approve the plan before sweeping its choices.")
    if not db.scalar(select(Run.id).where(Run.plan_id == plan.id, Run.status == "succeeded").limit(1)):
        raise PlanError("Run the plan first: the variants are compared with its result.")
    with _guard:
        lock = _locks.setdefault(plan.id, threading.Lock())
    with lock:  # two simultaneous requests must not create the same variants twice
        db.expire_all()
        tried = {(p.data.get("sweep_choice") or {}).get("id") for p in members(db, plan)}
        run_ids = []
        for ch in choices(plan.data, profile):
            if ch["id"] in tried:
                continue
            data = variant_data(plan.data, ch, profile)
            data["variant_of"] = plan.id
            # Not a version of the primary (no parent): the variant is its own plan, linked by data["variant_of"].
            q = (plan.data.get("question") or "").strip()  # which analysis it varies, in run lists
            p = Plan(project_id=plan.project_id, kind="analysis",
                     title=clip(f"Variant · {ch['label']}: {ch['variant']}" + (f" — {q}" if q else "")),
                     status="draft", data=data)
            db.add(p)
            db.flush()
            approve(db, p)
            db.commit()
            run_ids.append(start_run(db, p).id)
        return run_ids


def key_values(run: Run | None) -> dict:
    """The quantities each method is judged on: {name: (value, p or None)}."""
    if run is None or run.status != "succeeded":
        return {}
    vals = (run.outputs or {}).get("values") or {}
    method = ((run.plan_snapshot or {}).get("method"))
    out: dict[str, tuple] = {}
    if method == "regression":
        for k, v in vals.items():
            if k.startswith("coef:") and k != "coef:Intercept":
                out[k[5:]] = (v, vals.get("p:" + k[5:]))
    elif method == "correlation":
        for k, v in vals.items():
            if k.startswith("r:"):
                out[" × ".join(k[2:].split(":"))] = (v, None)
    elif method == "group_comparison":
        if vals.get("diff") is not None:
            out["difference in means"] = (vals["diff"], vals.get("p"))
        elif vals.get("effect_size") is not None:
            out[vals.get("effect_name") or "effect size"] = (vals["effect_size"], vals.get("p"))
    elif method == "time_trend":
        if vals.get("slope") is not None:
            out["average change per period"] = (vals["slope"], None)
    elif method == "descriptive":
        for k, v in vals.items():
            if k.startswith("mean:"):
                out["mean of " + k[5:]] = (v, None)
    elif method == "prediction":
        for m in (run.outputs or {}).get("metrics") or []:
            if m.get("name") in {"R² (test set)", "Balanced accuracy (test set)"}:
                out[m["name"]] = (m.get("value"), None)
    return out


def _signed(method: str | None, key: str) -> bool:
    """Whether a quantity has a direction a variant can keep or reverse: coefficients, correlations, slopes and a
    two-group difference in means. Effect sizes (eta², Cramér's V), means and fit statistics have none."""
    if method in {"regression", "correlation", "time_trend"}:
        return True
    return method == "group_comparison" and key == "difference in means"


def _holds(primary: tuple, other: tuple, signed: bool) -> bool | None:
    """Same sign (and side of p = 0.05 where there is a p-value); None where no direction is judged."""
    a, pa = primary
    b, pb = other
    if a is None or b is None or not signed:
        return None
    same_sign = (a > 0) == (b > 0) if a != 0 and b != 0 else True
    same_sig = (pa < 0.05) == (pb < 0.05) if pa is not None and pb is not None else True
    return same_sign and same_sig


def _change(primary: tuple, other: tuple) -> dict | None:
    a, b = primary[0], other[0]
    if a is None or b is None:
        return None
    return {"diff": b - a, "relative": (b - a) / abs(a) if a else None}


def summary(db: Session, plan: Plan, profile: dict | None) -> dict:
    """The primary result and each variant's, with whether the primary's conclusion holds (same sign and, where a
    p-value exists, the same side of 0.05)."""
    def latest(p: Plan) -> tuple[Run | None, bool]:
        runs = list(db.scalars(select(Run).where(Run.plan_id == p.id).order_by(Run.created_at.desc())))
        busy = any(r.status in {"queued", "running"} for r in runs)
        return next((r for r in runs if r.status not in {"queued", "running"}), None), busy
    primary_run, primary_busy = latest(plan)
    base = key_values(primary_run)
    method = plan.data.get("method")
    signed_keys = {k for k in base if _signed(method, k)}
    rows = []
    for p in sorted(members(db, plan), key=lambda x: x.created_at):
        r, busy = latest(p)
        kv = key_values(r)
        checks = {k: _holds(base[k], kv[k], k in signed_keys) for k in base if k in kv}
        n_new = ((r.outputs or {}).get("values") or {}).get("n_used") if r else None
        n_old = ((primary_run.outputs or {}).get("values") or {}).get("n_used") if primary_run else None
        # A variant that changed nothing (trimming a 1–5 outcome at its own minimum and maximum): not evidence that
        # the result is robust, so nothing is judged.
        noop = bool(kv) and n_new == n_old and all(k in kv and kv[k][0] == base[k][0] and kv[k][1] == base[k][1]
                                                   for k in base)
        if noop:
            checks = {k: None for k in checks}
        rows.append({"plan_id": p.id, "choice": p.data.get("sweep_choice"), "run": r.to_dict(full=False) if r else None,
                     "running": busy, "n_used": n_new, "unchanged": noop,
                     "error": ((r.error or {}).get("message") if r and r.status == "failed" else None),
                     "values": {k: {"value": v[0], "p": v[1]} for k, v in kv.items()}, "holds": checks,
                     "change": {k: _change(base[k], kv[k]) for k in base if k in kv}})
    proposed = []
    if profile is not None and not plan.data.get("variant_of") and plan.status == "approved" and primary_run:
        tried = {(r["choice"] or {}).get("id") for r in rows}
        proposed = [c for c in choices(plan.data, profile) if c["id"] not in tried]
    return {"primary": {"plan_id": plan.id, "run": primary_run.to_dict(full=False) if primary_run else None,
                        "running": primary_busy,
                        "n_used": ((primary_run.outputs or {}).get("values") or {}).get("n_used") if primary_run else None,
                        "values": {k: {"value": v[0], "p": v[1]} for k, v in base.items()}},
            "variants": rows, "proposed": proposed, "max": MAX_VARIANTS,
            "rule": ("Holds: the same sign" + (" and the same side of p = 0.05" if any(base[k][1] is not None
                                                                                   for k in signed_keys) else "")
                     + " as the primary result." + (" Effect sizes such as eta² have no direction: their change is "
                                                    "shown, not judged." if len(signed_keys) < len(base) else ""))
            if signed_keys else "Values are shown side by side with the size of the change; no direction is judged, "
                                + {"descriptive": "since a mean or another summary has no direction to keep.",
                                   "prediction": "since a fit statistic such as R² or accuracy has no direction to keep."
                                   }.get(method, "since an effect size such as eta² has no direction to keep.")}
