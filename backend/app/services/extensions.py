"""Replicate, then extend: a reproduction that matched (or partly matched) the paper becomes the starting point of a
new Explore a Dataset project, labelled as an extension of the paper and never counted as part of the reproduction.

The extension gets its own copy of the data file the reproduction ran on, and a draft analysis plan built from the
reproduced plan: the same outcome, explanatory variables and sample filters. What Explore a Dataset cannot express is
listed as a difference, not silently dropped (log transforms, squared terms, weights, another standard-error
estimator). Data repairs are not applied at first, so the first run starts from the reproduction's own preparation.
The paper project is never changed: its coverage and verdicts ignore extensions, and its report lists them separately.
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Plan, Project, Run, StoredFile, iso, utcnow
from ..storage import file_path, save_upload

VERDICT_WORD = {"matched": "matched", "partial": "partly matched"}


class ExtendError(ValueError):
    pass


def spec_from_run(run: Run) -> tuple[dict, list[str]]:
    """The analysis an extension starts from, and how it differs from the reproduced plan."""
    from .papers.reproduction import weight_column

    snap = run.plan_snapshot or {}
    a, sample = snap.get("analysis") or {}, snap.get("sample") or {}
    decisions = {d.get("id"): d for d in sample.get("decisions", [])}
    diffs: list[str] = []
    filters = [{"column": f["column"], "op": f["op"], "value": f.get("value"), "source": None}
               for f in sample.get("filters", []) if f.get("column") and f.get("op")]
    logged = []
    for t in sample.get("transforms", []):
        if t.get("op") != "log":
            continue
        col = t["column"]
        logged.append(col)
        if (decisions.get(f"zero_{col}") or {}).get("choice") == "log1p":
            diffs.append(f"The reproduction used log(1 + {col}); the extension uses {col} as it is (Explore a Dataset "
                         "has no log transform yet).")
        else:
            # The reproduction dropped rows with values ≤ 0 before taking the log: the same rows are kept out here.
            filters.append({"column": col, "op": ">", "value": 0, "source": None})
            diffs.append(f"The reproduction used the logarithm of {col}; the extension uses {col} as it is (Explore a "
                         f"Dataset has no log transform yet), keeping the same rows ({col} above 0).")
    options: dict = {}
    if a.get("type") == "regression":
        models = a.get("models") or []
        if not models or not a.get("outcome"):
            raise ExtendError("This reproduction has no model to start from.")
        full = max(models, key=lambda m: len(m.get("terms") or []))
        terms = list(dict.fromkeys(full.get("terms") or []))
        if len(models) > 1:
            diffs.append(f"The reproduction estimated {len(models)} models; the extension starts from the fullest one "
                         f"(model {full.get('name')}).")
        if full.get("squared"):
            diffs.append("Squared terms (" + ", ".join(full["squared"]) + ") are left out.")
        w = weight_column(sample)
        if w:
            diffs.append(f"The reproduction was weighted by {w}; the extension is unweighted.")
        se = sample.get("standard_errors") or {}
        se_type = (decisions.get("se_type") or {}).get("choice") or se.get("type")
        if se.get("type") == "cluster" and se.get("cluster") and not decisions.get("se_type"):
            options["cluster"] = se["cluster"]  # carried over: Explore a Dataset can cluster too
        elif se_type == "nonrobust":
            diffs.append("The reproduction used classical standard errors; the extension uses robust (HC1) ones.")
        elif se_type not in (None, "HC1"):
            diffs.append(f"The reproduction used {se_type} standard errors; the extension uses robust (HC1) ones.")
        variables = {"outcome": a["outcome"], "predictors": [t for t in terms if t != a["outcome"]]}
        method = "regression"
        question = (f"How is {a['outcome']} associated with {', '.join(variables['predictors'][:4])}"
                    f"{' and other variables' if len(variables['predictors']) > 4 else ''}?")
        model = a.get("model") or "ols"
    elif a.get("type") == "group_summary":
        vars_ = list(dict.fromkeys(r["variable"] for r in a.get("rows") or [] if r.get("variable")))
        if not vars_:
            raise ExtendError("This reproduction has no variables to start from.")
        variables = {"variables": vars_, "group": a.get("group")}
        method, model = "descriptive", None
        question = (f"How do {', '.join(vars_[:4])} differ by {a['group']}?" if a.get("group")
                    else f"What are the distributions of {', '.join(vars_[:4])}?")
        if any(r.get("level") for r in a.get("rows") or []):
            diffs.append("Rows for one category of a variable (shares) are described through the whole variable.")
    else:
        raise ExtendError("Only regression and summary-statistics reproductions can be extended for now.")
    if sample.get("dropna", {}).get("enabled") is False:
        diffs.append("The reproduction kept rows with missing values; the extension drops them, as every analysis "
                     "here does.")
    diffs.append("Data repairs proposed for this data are not applied at first, so the first run starts from the "
                 "reproduction's own preparation; review them in the Profile.")
    return {"method": method, "variables": variables, "filters": filters, "question": question, "options": options,
            "model": model}, diffs


def _footing(run: Run) -> bool:
    """A reproduction worth extending matched what the paper reports about its main quantities: a coefficient (for a
    regression) or a group statistic (for a summary), not only the number of observations."""
    rows = (run.comparison or {}).get("rows") or []
    main = [r for r in rows if r.get("kind") not in {"n", "r2", "se"}]
    return any(r.get("status") == "match" for r in main)


def extend(db: Session, run: Run) -> Project:
    """Create the extension project (its data copied, profiling started); its plan is drafted once the profile is
    ready (create_pending_plan)."""
    from .common import latest_artifact, submit_job
    from .datasets.service import process_dataset

    if run.kind != "reproduction" or run.code_origin != "template" or run.status != "succeeded":
        raise ExtendError("Only a reproduction rebuilt from the paper that ran to the end can be extended.")
    verdict = (run.comparison or {}).get("verdict")
    if verdict not in VERDICT_WORD or not _footing(run):
        raise ExtendError("Only a reproduction that matched, or partly matched, the paper on its main estimates (a "
                          "coefficient or a group statistic, not only the number of observations) can be extended: an "
                          "extension of an analysis that did not reproduce would have no footing.")
    spec, diffs = spec_from_run(run)
    paper = db.get(Project, run.project_id)
    doc = latest_artifact(db, run.project_id, "paper_document")
    paper_title = ((doc.data if doc else {}) or {}).get("title") or (paper.title if paper else "the paper")
    target = (run.plan_snapshot or {}).get("target") or {}
    data_in = next((i for i in run.inputs or [] if i.get("role") == "data"), None)
    sf = db.get(StoredFile, data_in["file_id"]) if data_in else None
    if sf is None or not file_path(sf).exists():
        raise ExtendError("The data file this reproduction ran on is no longer stored.")
    rows = (run.comparison or {}).get("rows") or []
    # Extensions of the same result of the paper are numbered, never reusing the number of one that still exists.
    # (the number is kept with the extension, so renaming one does not free it)
    nums = []
    for p in db.scalars(select(Project).where(Project.kind == "dataset")):
        e = (p.state or {}).get("extension_of") or {}
        if e.get("project_id") == run.project_id and e.get("target_label") == target.get("label"):
            m = re.match(r"Extension (\d+) of", p.title or "")
            nums.append(e.get("number") or (int(m.group(1)) if m else 1))
    k = max(nums) + 1 if nums else 1
    provenance = {"project_id": run.project_id, "run_id": run.id, "run_created_at": iso(run.created_at), "number": k,
                  "run_title": run.title, "paper_title": paper_title, "n_rows": len(rows),
                  "target_label": target.get("label"), "target_title": target.get("title"), "verdict": verdict,
                  "n_matched": (run.comparison or {}).get("n_matched"), "n_checked": (run.comparison or {}).get("n_checked"),
                  "created_at": iso(utcnow()), "is_sample": bool(paper and paper.is_sample)}
    title = f"Extension{f' {k}' if k > 1 else ''} of {target.get('label') or 'a result'}: {paper_title}"[:200]
    proj = Project(kind="dataset", title=title, is_sample=bool(paper and paper.is_sample),
                   description=(f"An extension of the reproduction of {target.get('label')} in “{paper_title}” "
                                f"(run {run.id}, {VERDICT_WORD[verdict]}). Results here go beyond the paper and are "
                                "not part of the reproduction."),
                   state={"extension_of": {**provenance, "pending_plan": spec, "differences": diffs}})
    db.add(proj)
    db.flush()
    with file_path(sf).open("rb") as f:
        save_upload(db, proj, "data", sf.original_name, f)
    db.commit()
    submit_job(proj.id, process_dataset, "profiling")
    return proj


def create_pending_plan(project_id: str) -> None:
    """After an extension's data is profiled: its draft plan, built from the reproduced plan."""
    from ..db import session_scope
    from .common import current_profile, file_ref, latest_file, set_state, update_state
    from .datasets.overrides import column_overrides, effective_profile, override_notes
    from .datasets.questions import draft_plan

    with session_scope() as db:
        proj = db.get(Project, project_id)
        ext = dict(((proj.state or {}) if proj else {}).get("extension_of") or {})
        spec = ext.get("pending_plan")
        if not spec:
            return
        prof = current_profile(db, project_id)
        data = latest_file(db, project_id, "data")
        if prof is None or data is None:
            return
        profile = effective_profile(prof.data, column_overrides(proj))
        names = {c["name"] for c in profile.get("columns", [])}
        v = spec["variables"]
        missing = [c for c in ([v.get("outcome"), v.get("group")] + (v.get("predictors") or [])
                               + (v.get("variables") or [])) if c and c not in names]
        if missing:
            # Kept pending: drafted as soon as a data version with these columns is profiled.
            ext.update(plan_error=f"Columns not found in the current data: {', '.join(missing)}. The starting plan is "
                                  "drafted once a data version with them is profiled.")
        else:
            ext.pop("plan_error", None)
            out_col = (profile and next((c for c in profile.get("columns", []) if c["name"] == v.get("outcome")), None))
            if spec.get("model") == "ols" and out_col and out_col.get("kind") == "binary":
                # The reproduction fitted a linear probability model (OLS); a 0/1 outcome would be fitted as a logit
                # here, so it is analysed as a number to keep the same estimator.
                why = ("Set by the app when this extension was made: analysed as a number so that the model stays a "
                       "linear probability model (OLS), as in the reproduction.")
                y = v["outcome"]
                # Merged under the state lock with whatever the researcher changed meanwhile.
                update_state(project_id, lambda st: {
                    "column_overrides": {**(st.get("column_overrides") or {}), y: "numeric"},
                    "column_override_notes": {**(st.get("column_override_notes") or {}), y: why}})
                profile = effective_profile(prof.data, {**column_overrides(proj), y: "numeric"})
                ext["differences"] = (ext.get("differences") or []) + [
                    f"{v['outcome']} is 0/1; it is analysed as a number so that the model stays a linear "
                    "probability model (OLS), as in the reproduction (its type is set in the Profile)."]
            assessment = {"question": spec["question"], "reframed_question": None, "result_type": "associational",
                          "causal_language": False, "unused_columns": [], "method": spec["method"], "variables": v,
                          "assumptions": ["Starts from the reproduced plan: the same outcome, variables and sample "
                                          "filters."],
                          "limitations": ["An extension of the paper's analysis: its results are not part of the "
                                          "reproduction and were not reported by the paper."],
                          "improvements": [], "coverage": {}}
            plan_data = draft_plan(assessment, profile, file_ref(data))
            pre = plan_data["preprocessing"]
            pre.update({"drop_duplicates": False, "sentinels": {}, "placeholders": [], "normalize_categories": [],
                        "out_of_range": {}, "filters": spec["filters"]})
            pre.pop("repairs", None)  # not drafted from the dataset's repair decisions: see the differences
            plan_data["options"] = {**plan_data.get("options", {}), **(spec.get("options") or {})}
            plan_data["decisions"] = []
            plan_data["extension_of"] = {k: ext.get(k) for k in ("project_id", "run_id", "paper_title",
                                                                  "target_label", "verdict")}
            plan_data["extension_differences"] = ext.get("differences") or []
            plan = Plan(project_id=project_id, kind="analysis", title=f"Extension: {spec['question']}"[:300],
                        status="draft", data=plan_data)
            db.add(plan)
            db.flush()
            ext.update(pending_plan=None, plan_id=plan.id)
    set_state(project_id, extension_of=ext)  # under the lock every write to project.state takes


def extensions_of(db: Session, project_id: str, run_id: str | None = None) -> list[dict]:
    """Dataset projects that extend a reproduction of this paper project (or of one run)."""
    out = []
    for p in db.scalars(select(Project).where(Project.kind == "dataset")):
        ext = (p.state or {}).get("extension_of") or {}
        if ext.get("project_id") == project_id and (run_id is None or ext.get("run_id") == run_id):
            out.append({"project_id": p.id, "title": p.title, "run_id": ext.get("run_id"),
                        "target_label": ext.get("target_label"), "created_at": ext.get("created_at")})
    return out
