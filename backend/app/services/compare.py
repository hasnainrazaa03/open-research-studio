"""Side-by-side comparison of two runs of the same project: what changed in the plan, and how results moved.

Used to answer "why did this run match and that one not?" and "what did changing this option do?". Only the
recorded run snapshots are compared (the plan as approved for each run and its stored outputs), so a
comparison never depends on plans edited later.
"""
from __future__ import annotations

import math
from typing import Any

# Plan fields that describe provenance or presentation, not what the code does.
_IGNORE = {"sources", "rationale", "evidence", "description", "notes", "provider", "scope_statement",
           "assumptions", "limitations", "comparisons_note", "blockers", "_plan", "evidence_original",
           "user_changed", "from_guide", "outcome_evidence", "controls_source", "key_terms", "question_text",
           "materials", "target", "data", "reframed_question", "result_type", "verified", "source", "stars",
           "label", "reported_raw", "group_labels", "scope", "options_label", "codebook", "why", "variant",
           "variant_of"}

_LABELS = {
    "method": "Method", "approach": "Approach", "seed": "Random seed", "question": "Question",
    "variables.outcome": "Outcome", "variables.group": "Groups", "variables.time": "Time column",
    "variables.value": "Value", "variables.target": "Target", "variables.predictors": "Predictors",
    "variables.features": "Features", "variables.variables": "Variables",
    "options.model": "Model", "options.test_size": "Test share", "options.seed": "Random seed",
    "options.k": "Number of clusters", "options.period": "Period", "options.agg": "Summary per period",
    "options.standardize": "Standardize predictors",
    "preprocessing.drop_duplicates": "Remove duplicate rows", "preprocessing.sentinels": "Missing-data codes",
    "preprocessing.normalize_categories": "Standardize category spelling", "preprocessing.filters": "Row filters",
    "column_types": "Column types",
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
            val = f"{val[0]}–{val[1]}" if isinstance(val, list) and len(val) == 2 else val
            return f"{v['column']} {'between' if v['op'] == 'between' else v['op']} {val}"
        return "; ".join(f"{k}: {_short(x)}" for k, x in v.items() if k not in _IGNORE)
    return str(v)


def _flatten(plan: dict) -> dict[str, tuple[str, Any]]:
    """path -> (label, value) for the settings that change what a run computes."""
    out: dict[str, tuple[str, Any]] = {}

    def walk(prefix: str, v: Any) -> None:
        if isinstance(v, dict) and prefix not in _LABELS:
            for k, x in v.items():
                if k in _IGNORE:
                    continue
                walk(f"{prefix}.{k}" if prefix else k, x)
            return
        out[prefix] = (_LABELS.get(prefix, prefix.replace("_", " ").replace(".", " › ")), v)

    p = {k: v for k, v in plan.items() if k not in _IGNORE}
    sample = dict(p.get("sample") or {})
    decisions = sample.pop("decisions", []) or []
    if sample:
        p["sample"] = sample
    analysis = dict(p.get("analysis") or {})
    models = analysis.pop("models", None)
    if analysis:
        p["analysis"] = analysis
    walk("", p)
    for d in decisions:  # researcher decisions, by id, labelled with their question
        label = next((o.get("label") for o in d.get("options", []) if o.get("value") == d.get("choice")), None)
        out[f"decision.{d.get('id')}"] = (f"Decision: {d.get('question', d.get('id'))}", label or d.get("choice"))
    for m in models or []:
        name = m.get("name", "")
        terms = list(m.get("terms") or [])
        out[f"model.{name}.terms"] = (f"Model {name} terms", terms)
        if m.get("categorical"):
            out[f"model.{name}.categorical"] = (f"Model {name} categorical terms", list(m["categorical"]))
        if m.get("squared"):
            out[f"model.{name}.squared"] = (f"Model {name} squared terms", list(m["squared"]))
    return out


def plan_diff(a: dict, b: dict) -> list[dict]:
    fa, fb = _flatten(a or {}), _flatten(b or {})
    rows = []
    for path in list(dict.fromkeys([*fa, *fb])):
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
                         "reported": (y or x).get("reported_raw", (y or x).get("reported")),
                         "a": a, "b": b, "change": None if a is None or b is None else b - a,
                         "status_a": x.get("status"), "status_b": y.get("status")})
        return rows
    ma = {m["name"]: m.get("value") for m in (ra.outputs or {}).get("metrics", []) or []}
    mb = {m["name"]: m.get("value") for m in (rb.outputs or {}).get("metrics", []) or []}
    for name in list(dict.fromkeys([*ma, *mb])):
        a, b = _num(ma.get(name)), _num(mb.get(name))
        rows.append({"key": name, "label": name, "a": a, "b": b, "change": None if a is None or b is None else b - a})
    va = (ra.outputs or {}).get("values", {}) or {}
    vb = (rb.outputs or {}).get("values", {}) or {}
    if "n_used" in va or "n_used" in vb:
        rows.insert(0, {"key": "n_used", "label": "Rows used", "a": _num(va.get("n_used")),
                        "b": _num(vb.get("n_used")), "change": None if _num(va.get("n_used")) is None
                        or _num(vb.get("n_used")) is None else vb["n_used"] - va["n_used"]})
    return rows


def _side(run) -> dict:
    snap = (run.plan_snapshot or {}).get("_plan", {})
    return {"id": run.id, "title": run.title, "status": run.status, "verdict": (run.comparison or {}).get("verdict"),
            "created_at": run.to_dict(full=False)["created_at"], "plan_id": run.plan_id,
            "plan_version": snap.get("version"), "summary": (run.comparison or {}).get("summary")
            or (run.interpretation or {}).get("headline") or "",
            "data_sha256": next((i.get("sha256") for i in run.inputs or [] if i.get("role") == "data"), None)}


def compare_runs(ra, rb) -> dict:
    """``ra`` is the earlier run (A), ``rb`` the later one (B)."""
    diff = plan_diff(ra.plan_snapshot or {}, rb.plan_snapshot or {})
    values = value_changes(ra, rb)
    flips = [v for v in values if v.get("status_a") != v.get("status_b")]
    sa, sb = _side(ra), _side(rb)
    summary = []
    summary.append(f"{len(diff)} setting{'s' if len(diff) != 1 else ''} changed in the plan." if diff
                   else "The two runs used the same plan settings.")
    if sa["data_sha256"] != sb["data_sha256"]:
        summary.append("They used different versions of the data file.")
    if ra.kind == "reproduction" and values:
        now_match = sum(1 for v in flips if v.get("status_b") == "match")
        lost = sum(1 for v in flips if v.get("status_a") == "match")
        if flips:
            summary.append(f"{len(flips)} compared value{'s' if len(flips) != 1 else ''} changed status "
                           f"({now_match} now match, {lost} no longer match).")
        else:
            summary.append("No compared value changed status.")
    return {"kind": ra.kind, "a": sa, "b": sb, "plan_diff": diff, "values": values, "summary": " ".join(summary),
            "same_data": sa["data_sha256"] == sb["data_sha256"]}
