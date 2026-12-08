"""Replicate, then extend: a reproduction that matched (or partly matched) the paper becomes the starting point of a
new Explore a Dataset project, labelled as an extension of the paper and never counted as part of the reproduction.

The extension gets its own copy of the data file the reproduction ran on, and a draft analysis plan built from the
reproduced plan: the same outcome, explanatory variables and sample filters. What Explore a Dataset cannot express is
listed as a difference, not silently dropped (log transforms, squared terms, weights, another standard-error
estimator). Data repairs are not applied at first, so the first run starts from the reproduction's own preparation.
The paper project is never changed: its coverage and verdicts ignore extensions, and its report lists them separately.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Plan, Project, Run, StoredFile, iso, utcnow
from ..storage import file_path, save_upload

VERDICT_WORD = {"matched": "matched", "partial": "partly matched"}


class ExtendError(ValueError):
    pass


def spec_from_run(run: Run) -> tuple[dict, list[str]]:
    """The analysis an extension starts from, and how it differs from the reproduced plan."""
    snap = run.plan_snapshot or {}
    a, sample = snap.get("analysis") or {}, snap.get("sample") or {}
    diffs: list[str] = []
    logged = {t["column"] for t in sample.get("transforms", []) if t.get("op") == "log"}
    filters = [{"column": f["column"], "op": f["op"], "value": f.get("value"), "source": None}
               for f in sample.get("filters", []) if f.get("column") and f.get("op")]
    if a.get("type") == "regression":
        models = a.get("models") or []
        if not models or not a.get("outcome"):
            raise ExtendError("This reproduction has no model to start from.")
        full = max(models, key=lambda m: len(m.get("terms") or []))
        terms = list(dict.fromkeys(full.get("terms") or []))
        if len(models) > 1:
            diffs.append(f"The reproduction estimated {len(models)} models; the extension starts from the fullest one "
                         f"(model {full.get('name')}).")
        for t in terms:
            if t in logged:
                diffs.append(f"The reproduction used the logarithm of {t}; the extension uses {t} as it is (Explore a "
                             "Dataset has no log transform yet).")
        if a.get("outcome") in logged:
            diffs.append(f"The reproduction modelled the logarithm of {a['outcome']}; the extension models "
                         f"{a['outcome']} as it is.")
        if full.get("squared"):
            diffs.append("Squared terms (" + ", ".join(full["squared"]) + ") are left out.")
        w = (sample.get("weights") or {}).get("column")
        if w or any(d.get("id") == "weights" and d.get("choice") not in (None, "none")
                    for d in sample.get("decisions", [])):
            diffs.append("The reproduction was weighted; the extension is unweighted.")
        se = (sample.get("standard_errors") or {})
        se_type = next((d.get("choice") for d in sample.get("decisions", []) if d.get("id") == "se_type"),
                       se.get("type"))
        if se_type not in (None, "HC1", "nonrobust") or se.get("cluster"):
            diffs.append(f"The reproduction used {('standard errors clustered by ' + se['cluster']) if se.get('cluster') else se_type} "
                         "standard errors; the extension uses robust (HC1) ones.")
        elif se_type == "nonrobust":
            diffs.append("The reproduction used classical standard errors; the extension uses robust (HC1) ones.")
        variables = {"outcome": a["outcome"], "predictors": [t for t in terms if t != a["outcome"]]}
        method = "regression"
        question = (f"How is {a['outcome']} associated with {', '.join(variables['predictors'][:4])}"
                    f"{' and other variables' if len(variables['predictors']) > 4 else ''}?")
    elif a.get("type") == "group_summary":
        vars_ = [r["variable"] for r in a.get("rows") or [] if r.get("variable")]
        vars_ = list(dict.fromkeys(vars_))
        if not vars_:
            raise ExtendError("This reproduction has no variables to start from.")
        variables = {"variables": vars_, "group": a.get("group")}
        method = "descriptive"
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
    return {"method": method, "variables": variables, "filters": filters, "question": question}, diffs


def extend(db: Session, run: Run) -> Project:
    """Create the extension project (its data copied, profiling started); its plan is drafted once the profile is
    ready (create_pending_plan)."""
    from .common import latest_artifact, submit_job
    from .datasets.service import process_dataset

    if run.kind != "reproduction" or run.code_origin != "template" or run.status != "succeeded":
        raise ExtendError("Only a reproduction rebuilt from the paper that ran to the end can be extended.")
    verdict = (run.comparison or {}).get("verdict")
    if verdict not in VERDICT_WORD:
        raise ExtendError("Only a reproduction that matched, or partly matched, the paper can be extended: an "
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
    provenance = {"project_id": run.project_id, "run_id": run.id, "paper_title": paper_title,
                  "target_label": target.get("label"), "target_title": target.get("title"), "verdict": verdict,
                  "n_matched": (run.comparison or {}).get("n_matched"), "n_checked": (run.comparison or {}).get("n_checked"),
                  "created_at": iso(utcnow()), "is_sample": bool(paper and paper.is_sample)}
    title = f"Extension of {target.get('label') or 'a result'}: {paper_title}"[:200]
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
    from .common import current_profile, file_ref, latest_file, set_state
    from .datasets.overrides import column_overrides, effective_profile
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
            ext.update(pending_plan=None, plan_error=f"Columns not found in the copied data: {', '.join(missing)}.")
        else:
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
