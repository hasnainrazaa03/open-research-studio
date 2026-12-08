"""Side-by-side comparison of two runs of the same project: what changed in the plan, and how results moved.

Used to answer "why did this run match and that one not?" and "what did changing this option do?". Only the
recorded run snapshots are compared (the plan as approved for each run and its stored outputs), so a
comparison never depends on plans edited later.
"""
from __future__ import annotations

import math
from typing import Any

from .datasets.methods import METHODS

# Top-level plan fields that describe the plan rather than what the code computes (or are compared separately).
_TOP_IGNORE = {"target", "data", "materials", "provider", "scope_statement", "assumptions", "limitations",
               "comparisons_note", "blockers", "_plan", "notes", "result_type", "reframed_question", "scope",
               "improvements", "decisions", "variant", "variant_of", "question", "authors_code", "comparisons",
               "column_types", "previous_column_types", "suggested_filters", "sweep_choice", "variant_of",
               "extension_of", "extension_differences"}
# Fields at any depth that are provenance or presentation.
_NESTED_IGNORE = {"sources", "rationale", "evidence", "description", "evidence_original", "user_changed",
                  "from_guide", "outcome_evidence", "controls_source", "key_terms", "verified", "source", "stars",
                  "reported_raw", "printed_raw", "group_labels", "why", "text", "options_label", "codebook",
                  "repairs"}  # the record of the dataset's repair set; what it changes is compared field by field

_LABELS = {
    "method": "Method", "approach": "Approach", "seed": "Random seed",
    "variables.outcome": "Outcome", "variables.group": "Groups", "variables.time": "Time column",
    "variables.value": "Value", "variables.target": "Target", "variables.predictors": "Predictors",
    "variables.features": "Features", "variables.variables": "Variables",
    "options.model": "Model", "options.test_size": "Test share", "options.seed": "Random seed",
    "options.k": "Number of clusters", "options.period": "Period", "options.agg": "Summary per period",
    "options.standardize": "Standardize predictors", "options.cluster": "Standard errors clustered by",
    "preprocessing.outliers.mode": "Extreme values", "preprocessing.outliers.column": "Extreme values of",
    "preprocessing.outliers.lower": "Lower percentile", "preprocessing.outliers.upper": "Upper percentile",
    "preprocessing.one_per_unit.unit": "One row per", "preprocessing.one_per_unit.time": "Latest by",
    "preprocessing.one_per_unit.rule": "Row kept per unit",
    "preprocessing.drop_duplicates": "Remove duplicate rows", "preprocessing.sentinels": "Missing-data codes",
    "preprocessing.normalize_categories": "Standardize category spelling", "preprocessing.filters": "Row filters",
    "preprocessing.placeholders": "Placeholder text as missing", "preprocessing.out_of_range": "Out-of-range values as missing",
    "sample.filters": "Sample filters", "sample.dropna.enabled": "Drop rows with missing values",
    "sample.transforms": "Transformations", "sample.weights.column": "Weights (default)",
    "sample.standard_errors.type": "Standard errors (default)", "sample.standard_errors.cluster": "Clustered by",
    "analysis.outcome": "Outcome", "analysis.model": "Estimator", "analysis.group": "Group by",
    "analysis.type": "Analysis type", "analysis.rows": "Summary rows",
}


def _short(v: Any) -> str:
    if v is None or v == "" or v == [] or v == {}:
        return "—"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:.6g}"
    if isinstance(v, list):
        return ", ".join(_short(x) for x in v)
    if isinstance(v, dict):
        if {"column", "op"} <= v.keys():
            val = v.get("value")
            if v["op"] == "between" and isinstance(val, list) and len(val) == 2:
                val = f"{val[0]}–{val[1]}"
            elif v["op"] == "in" and isinstance(val, list):
                return f"{v['column']} is one of {', '.join(str(x) for x in val)}"
            return f"{v['column']} {'between' if v['op'] == 'between' else v['op']} {val}"
        return "; ".join(f"{k}: {_short(x)}" for k, x in v.items() if k not in _NESTED_IGNORE and k != "id")
    return str(v)


def _flatten(plan: dict) -> dict[str, tuple[str, Any]]:
    """path -> (label, value) for the settings that change what a run computes."""
    out: dict[str, tuple[str, Any]] = {}

    def walk(prefix: str, v: Any) -> None:
        if isinstance(v, dict) and prefix not in _LABELS:
            for k, x in v.items():
                if k in _NESTED_IGNORE or (not prefix and k in _TOP_IGNORE):
                    continue
                walk(f"{prefix}.{k}" if prefix else k, x)
            return
        out[prefix] = (_LABELS.get(prefix, prefix.replace("_", " ").replace(".", " › ")), v)

    p = dict(plan)
    if p.get("method") in METHODS:  # show the method by name, not its internal key
        p["method"] = METHODS[p["method"]]["label"]
    sample = dict(p.get("sample") or {})
    decisions = sample.pop("decisions", []) or []
    if sample:
        p["sample"] = sample
    analysis = dict(p.get("analysis") or {})
    models = analysis.pop("models", None)
    if analysis:
        p["analysis"] = analysis
    walk("", p)
    for d in decisions:  # researcher decisions, by id, labelled with their question and option
        label = next((o.get("label") for o in d.get("options", []) if o.get("value") == d.get("choice")), None)
        out[f"decision.{d.get('id')}"] = (f"Decision: {d.get('question', d.get('id'))}", label or d.get("choice"))
    for m in models or []:
        name = m.get("name", "")
        out[f"model.{name}.terms"] = (f"Model {name} terms", list(m.get("terms") or []))
        if m.get("categorical"):
            out[f"model.{name}.categorical"] = (f"Model {name} categorical terms", list(m["categorical"]))
        if m.get("squared"):
            out[f"model.{name}.squared"] = (f"Model {name} squared terms", list(m["squared"]))
    for c in plan.get("comparisons") or []:  # each compared value on its own row
        key, label = c.get("key", c.get("id")), c.get("label", c.get("key"))
        out[f"cmp.{key}.reported"] = (f"Reported value: {label}", c.get("reported"))
        out[f"cmp.{key}.tolerance"] = (f"Tolerance: {label}", (c.get("tolerance") or {}).get("value"))
    for col, kind in (plan.get("column_types") or {}).items():  # pinned types, per column
        out[f"type.{col}"] = (f"Type of {col}", kind)
    return out


def plan_diff(a: dict, b: dict) -> list[dict]:
    fa, fb = _flatten(a or {}), _flatten(b or {})
    rows = []
    for path in list(dict.fromkeys([*fa, *fb])):
        # A column's type only matters when both runs used the column; otherwise the variable change shows it.
        if path.startswith("type.") and (path not in fa or path not in fb):
            continue
        va, vb = fa.get(path, (None, None))[1], fb.get(path, (None, None))[1]
        if _short(va) == _short(vb):
            continue
        label = (fa.get(path) or fb.get(path))[0]
        rows.append({"path": path, "label": label, "a": _short(va), "b": _short(vb)})
    return rows


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return None if isinstance(v, float) and (math.isnan(v) or math.isinf(v)) else float(v)


def _rep(r: dict) -> Any:
    return r.get("reported_raw", r.get("reported")) if r else None


def _tol(r: dict) -> str | None:
    return (r.get("tolerance") or {}).get("label") if r else None


def value_changes(ra, rb) -> list[dict]:
    """Compared values (reproductions) or metrics (analyses), side by side."""
    rows: list[dict] = []
    if ra.kind == "reproduction":
        ca = {r["key"]: r for r in (ra.comparison or {}).get("rows", [])}
        cb = {r["key"]: r for r in (rb.comparison or {}).get("rows", [])}
        for key in list(dict.fromkeys([*ca, *cb])):
            x, y = ca.get(key, {}), cb.get(key, {})
            a, b = _num(x.get("computed")), _num(y.get("computed"))
            rows.append({"key": key, "label": (y or x).get("label", key),
                         "reported": _rep(y or x), "reported_a": _rep(x), "reported_b": _rep(y),
                         "tolerance_a": _tol(x), "tolerance_b": _tol(y),
                         "a": a, "b": b, "change": None if a is None or b is None else b - a,
                         "status_a": x.get("status"), "status_b": y.get("status")})
        return rows
    va = (ra.outputs or {}).get("values", {}) or {}
    vb = (rb.outputs or {}).get("values", {}) or {}
    if "n_used" in va or "n_used" in vb:
        a, b = _num(va.get("n_used")), _num(vb.get("n_used"))
        rows.append({"key": "n_used", "label": "Rows used", "a": a, "b": b,
                     "change": None if a is None or b is None else b - a})
    ma = {m["name"]: m.get("value") for m in (ra.outputs or {}).get("metrics", []) or []}
    mb = {m["name"]: m.get("value") for m in (rb.outputs or {}).get("metrics", []) or []}
    for name in list(dict.fromkeys([*ma, *mb])):
        a, b = _num(ma.get(name)), _num(mb.get(name))
        rows.append({"key": name, "label": name, "a": a, "b": b, "change": None if a is None or b is None else b - a})
    return rows


def _side(run) -> dict:
    snap = (run.plan_snapshot or {}).get("_plan", {})
    data = next((i for i in run.inputs or [] if i.get("role") == "data"), {})
    return {"id": run.id, "title": run.title, "status": run.status, "verdict": (run.comparison or {}).get("verdict"),
            "created_at": run.to_dict(full=False)["created_at"], "plan_id": run.plan_id,
            "plan_version": snap.get("version"),
            "summary": (run.comparison or {}).get("summary") or (run.interpretation or {}).get("headline") or "",
            "error": (run.error or {}).get("message") if run.status in {"failed", "not_executed"} else None,
            "data_sha256": data.get("sha256"), "data_version": data.get("version")}


def comparable(ra, rb) -> str | None:
    """Why two runs cannot be compared, or None."""
    if ra.id == rb.id:
        return "Choose two different runs to compare."
    if ra.project_id != rb.project_id or ra.kind != rb.kind:
        return "Only runs of the same kind from the same project can be compared."
    ta = ((ra.plan_snapshot or {}).get("target") or {}).get("id")
    tb = ((rb.plan_snapshot or {}).get("target") or {}).get("id")
    if ra.kind == "reproduction" and ta != tb:
        return "These runs reproduce different results of the paper. Compare runs of the same table or figure."
    return None


def compare_runs(ra, rb) -> dict:
    """``ra`` is the earlier run (A), ``rb`` the later one (B)."""
    diff = plan_diff(ra.plan_snapshot or {}, rb.plan_snapshot or {})
    values = value_changes(ra, rb)
    sa, sb = _side(ra), _side(rb)
    summary = [f"{len(diff)} setting{'s' if len(diff) != 1 else ''} changed in the plan." if diff
               else "The two runs used the same plan settings."]
    if sa["data_sha256"] != sb["data_sha256"]:
        summary.append(f"They used different versions of the data file (v{sa['data_version']} and "
                       f"v{sb['data_version']}).")
    for side, letter in ((sa, "A"), (sb, "B")):
        if side["status"] != "succeeded":
            what = "was not executed" if side["status"] == "not_executed" else "did not complete"
            summary.append(f"Run {letter} {what}, so it has no results to compare"
                           + (f" ({side['error'].rstrip('.')})." if side["error"] else "."))
    if ra.kind == "reproduction" and values and sa["status"] == sb["status"] == "succeeded":
        flips = [v for v in values if v.get("status_a") != v.get("status_b")]
        now_match = sum(1 for v in flips if v.get("status_b") == "match")
        lost = sum(1 for v in flips if v.get("status_a") == "match")
        summary.append(f"{len(flips)} compared value{'s' if len(flips) != 1 else ''} changed status "
                       f"({now_match} now match, {lost} no longer match)." if flips else
                       "No compared value changed status.")
    return {"kind": ra.kind, "a": sa, "b": sb, "plan_diff": diff, "values": values, "summary": " ".join(summary),
            "same_data": sa["data_sha256"] == sb["data_sha256"]}
