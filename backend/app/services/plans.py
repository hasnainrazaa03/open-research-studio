"""Shared plan lifecycle (draft -> approved -> run) for both offerings."""
from __future__ import annotations

import copy
import shlex

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Plan, Project, Run, StoredFile, utcnow
from ..storage import read_text
from .common import clip, current_profile, file_ref, latest_artifact, latest_file, profile_for_file
from .datasets import codegen as ds_codegen
from .datasets.interpret import interpret
from .datasets.overrides import column_overrides, effective_profile
from .datasets.questions import validate as ds_validate
from .execution.codegen import content_hash
from .execution.runner import POSTPROCESSORS, enqueue_run, input_record
from .execution.sandbox import select_backend
from .papers import reproduction


class PlanError(ValueError):
    def __init__(self, message: str, errors: list[str] | None = None):
        super().__init__(message)
        self.errors = errors or []


def _profile(db: Session, plan: Plan) -> dict | None:
    """The profile of the data file this plan names (not the project's newest file): an old plan stays valid and
    runnable on its own file after the data is replaced. Falls back to the current profile for plans without one."""
    ref = plan_data_ref(plan) or {}
    a = profile_for_file(db, plan.project_id, ref.get("file_id")) or current_profile(db, plan.project_id)
    if a is None:
        return None
    project = db.get(Project, plan.project_id)
    if project is not None and project.kind == "dataset":
        return effective_profile(a.data, column_overrides(project))
    return a.data


def plan_data_ref(plan: Plan) -> dict | None:
    return (plan.data.get("data") if plan.kind == "analysis" else (plan.data.get("materials") or {}).get("data")) or None


def data_version_warning(db: Session, plan: Plan) -> str | None:
    """A plan made for an older data file than the project's current one (runs keep using the file it names)."""
    ref = plan_data_ref(plan)
    latest = latest_file(db, plan.project_id, "data")
    if not ref or latest is None or ref.get("file_id") == latest.id:
        return None
    return (f"This plan was made for {ref.get('name')} (version {ref.get('version', '?')}); the project's current data "
            f"is {latest.original_name} (version {latest.version}). Runs of this plan keep using the file it names. "
            "Use the new data version to review the plan against it.")


def use_latest_data(db: Session, plan: Plan) -> Plan:
    """A new draft of the plan that points at the project's current data file, for review and approval."""
    latest = latest_file(db, plan.project_id, "data")
    if latest is None:
        raise PlanError("The project has no data file.")
    # One draft per plan and data version: clicking twice (or from two tabs) returns the same draft; any other
    # newer version (e.g. edited in another tab) is opened instead of creating a diverging one.
    # A superseded version has a newer one by definition: never branch a second line of versions off it.
    newer = newer_version(db, plan) if plan.status in {"approved", "superseded"} else None
    if newer is not None:
        if newer.status == "draft" and (plan_data_ref(newer) or {}).get("file_id") == latest.id:
            return newer
        raise StaleEdit(f"A newer version of this plan already exists (version {newer.version}). Open it and use "
                        "the new data version from there.", newer.id)
    data = copy.deepcopy(plan.data)
    if plan.kind == "analysis" and plan.data.get("column_types"):
        # Remember the types the plan was approved with, so the draft can warn about columns that changed type.
        data["previous_column_types"] = dict(plan.data["column_types"])
    if plan.kind == "analysis":
        data["data"] = file_ref(latest)
    else:
        data.setdefault("materials", {})["data"] = file_ref(latest)
    return update_plan(db, plan, data)


def repairs_change(db: Session, plan: Plan) -> dict | None:
    """For an analysis plan that records its data repairs: whether the repairs the dataset's decisions give its data
    version and columns now differ from those it was drafted with (a decision changed, or the data was replaced),
    and how; plus the person's own edits to its preparation, which "Use the current repairs" would undo.
    None when nothing relevant changed (or the plan predates data repairs)."""
    from .datasets.repairs import REPAIR_FIELDS, differences, plan_preprocessing, repair_state

    pre = plan.data.get("preprocessing") or {}
    pinned = pre.get("repairs")
    if plan.kind != "analysis" or pinned is None or plan.status == "superseded":
        return None
    project = db.get(Project, plan.project_id)
    profile = _profile(db, plan)
    if project is None or profile is None:
        return None
    state = repair_state(project, profile)
    current = {f: plan_preprocessing(state, ds_codegen._used(plan.data))[f] for f in REPAIR_FIELDS}
    basis = pinned.get("basis")
    if basis is None:  # recorded before the basis existed: judge by the repair-set number
        if state["version"] == pinned.get("version"):
            return None
        diff, own = differences(pre, current), []
    else:
        # Own edits that "Use the current repairs" would undo: where the plan differs from its basis and also from
        # what the dataset gives now (an edit that the dataset's decisions have since caught up with is not undone).
        diff = differences(basis, current)
        own = [f for f in differences(pre, basis) if f in differences(pre, current)]
    if not diff:
        return None
    return {"from": pinned.get("version"), "to": state["version"], "differs_in": diff, "own_edits": own}


def _sync_repairs(db: Session, plan: Plan, data: dict) -> None:
    """When an analysis plan's columns change, its repairs follow: those for the columns it still uses are kept (with
    any edits), the dataset's current repairs are added for new columns, and those for dropped columns removed. Its
    list of preparation decisions is rebuilt from what it now applies."""
    from .datasets.questions import _decisions
    from .datasets.repairs import repair_state, resync

    pre = data.get("preprocessing")
    if plan.kind != "analysis" or not isinstance(pre, dict) or pre.get("repairs") is None:
        return
    project = db.get(Project, plan.project_id)
    ref = data.get("data") or {}
    a = profile_for_file(db, plan.project_id, ref.get("file_id")) or current_profile(db, plan.project_id)
    if project is None or a is None:
        return
    profile = effective_profile(a.data, column_overrides(project))
    old_used, new_used = ds_codegen._used(plan.data), ds_codegen._used(data)
    if set(old_used) != set(new_used):
        data["preprocessing"] = resync(pre, repair_state(project, profile), old_used, new_used)
    data["decisions"] = _decisions(data["preprocessing"], profile)


def use_current_repairs(db: Session, plan: Plan) -> Plan:
    """A new draft of the plan with the dataset's current data repairs, for review and approval."""
    from .datasets.questions import _decisions
    from .datasets.repairs import plan_preprocessing, repair_state

    if plan.kind != "analysis":
        raise PlanError("Only analysis plans use data repairs.")
    newer = newer_version(db, plan) if plan.status in {"approved", "superseded"} else None
    if newer is not None:
        raise StaleEdit(f"A newer version of this plan already exists (version {newer.version}). Open it and use "
                        "the current repairs from there.", newer.id)
    profile = _profile(db, plan)
    project = db.get(Project, plan.project_id)
    if profile is None or project is None:
        raise PlanError(_no_profile_reason(db, plan))
    data = copy.deepcopy(plan.data)
    pre = data.setdefault("preprocessing", {})
    pre.update(plan_preprocessing(repair_state(project, profile), ds_codegen._used(plan.data)))
    data["decisions"] = _decisions(pre, profile)
    return update_plan(db, plan, data)


def _no_profile_reason(db: Session, plan: Plan) -> str:
    """Why the plan's data file has no profile: still being profiled, or profiling it failed (and why)."""
    project = db.get(Project, plan.project_id)
    proc = ((project.state or {}).get("processing") or {}) if project else {}
    ref = plan_data_ref(plan) or {}
    latest = latest_file(db, plan.project_id, "data")
    if proc.get("status") == "error" and latest is not None and ref.get("file_id") == latest.id:
        err = proc.get("error") or {}
        return (f"Profiling this data version failed: {err.get('message', 'unknown error')} Replace the file with "
                "a corrected version on the project page before planning.")
    return "The dataset has not been profiled yet. Wait for profiling to finish on the project page."


def validate_plan(db: Session, plan: Plan) -> tuple[list[str], list[str]]:
    profile = _profile(db, plan)
    stale = data_version_warning(db, plan)
    if plan.kind == "analysis":
        if profile is None:
            return [_no_profile_reason(db, plan)], []
        errors, warnings = ds_validate(plan.data, profile)
        kinds = {c["name"]: c["kind"] for c in profile.get("columns", [])}
        for col, was in (plan.data.get("previous_column_types") or {}).items():
            if col in kinds and kinds[col] != was:
                warnings.append(f"'{col}' was {was} in the data version this plan was approved on; in this version it "
                                f"is {kinds[col]}. Check the values and the plan before approving.")
        change = repairs_change(db, plan)
        if change:
            warnings.append(
                "The data repairs for this plan's data and columns have changed since it was drafted"
                + (f" (repair set {change['from']} → {change['to']})" if change["from"] != change["to"] else "")
                + f": it differs in {', '.join(change['differs_in'])}."
                + (" Its runs keep the repairs it names." if plan.status == "approved" else "")
                + " Use the current repairs to review it against them"
                + (f" (this also undoes your own change to {', '.join(change['own_edits'])})." if change["own_edits"] else "."))
        return errors, ([stale] if stale else []) + warnings
    errors = reproduction.validate_plan(plan.data, profile)
    warnings = [stale] if stale else []
    if plan.data.get("approach") == "authors_code":
        sel = select_backend("uploaded")
        if sel.backend is None:
            warnings.append(sel.reason)
    for d in plan.data.get("sample", {}).get("decisions", []):
        if d.get("evidence") == "inferred":
            warnings.append(f"Unconfirmed decision: {d['question']} (current choice: {d['choice']}).")
    return errors, warnings


def generate_code(db: Session, plan: Plan) -> str:
    if plan.kind == "analysis":
        profile = _profile(db, plan)
        return ds_codegen.generate_code(plan.data, profile, plan.id, plan.version)
    if plan.data.get("approach") == "authors_code":
        ac = plan.data.get("authors_code", {})
        sf = db.get(StoredFile, ac.get("file_id", ""))
        return read_text(sf, limit=200_000) if sf else "# Code file not found."
    return reproduction.generate_code(plan.data, plan.id, plan.version)


def plan_view(db: Session, plan: Plan) -> dict:
    errors, warnings = validate_plan(db, plan)
    code = ""
    code_error = ""
    if not errors:
        try:
            code = generate_code(db, plan)
        except Exception as exc:  # surface generation problems as a plan error, not a 500
            code_error = ("Could not generate code for this plan: "
                          + (f"'{exc.args[0]}' is missing, or is not a column in the data." if isinstance(exc, KeyError)
                             else str(exc)))
    out = {**plan.to_dict(), "errors": errors + ([code_error] if code_error else []), "warnings": warnings,
           "code_preview": code, "etag": plan_etag(plan)}
    if plan.status == "superseded":
        newer = newer_version(db, plan)
        if newer is not None:
            out["newer"] = {"id": newer.id, "version": newer.version, "status": newer.status}
    from . import commitments

    c = commitments.for_plan(db, plan)
    out["commitment"] = commitments.public(c) if c else None
    out["commit_block"] = None if c else commitments.can_commit(db, plan)
    if not c and out["commit_block"] is None:  # what a commitment would record, shown before committing
        out["exposure_preview"] = commitments.exposure(db, db.get(Project, plan.project_id), plan)
    if plan.kind == "analysis":
        out["repairs_change"] = repairs_change(db, plan)
        # The columns of the data version this plan names, for the plan editor's choices.
        prof = _profile(db, plan) or {}
        out["columns"] = [{k: c.get(k) for k in ("name", "kind", "pct_missing", "n_unique", "roles", "dtype")}
                          for c in prof.get("columns", [])]
    return out


def plan_etag(plan: Plan) -> str:
    """Changes whenever the plan's content, status or title changes; sent back by editors to detect edits made
    elsewhere (another tab or window) since they loaded the plan."""
    return content_hash({"data": plan.data, "status": plan.status, "title": plan.title, "version": plan.version})[:20]


class StaleEdit(PlanError):
    def __init__(self, message: str, latest_id: str | None = None):
        super().__init__(message)
        self.latest_id = latest_id


def newer_version(db: Session, plan: Plan) -> Plan | None:
    """The newest version made from this plan (draft or approved), ignoring sensitivity variants."""
    for p in db.scalars(select(Plan).where(Plan.parent_id == plan.id, Plan.kind == plan.kind)
                        .order_by(Plan.created_at.desc())):
        if not p.data.get("variant_of") and p.status in {"draft", "approved"}:
            return newer_version(db, p) or p
    return None


def check_fresh(db: Session, plan: Plan, if_match: str | None) -> None:
    """Refuse to save or approve a plan that changed since the editor loaded it, or that has a newer version."""
    newer = newer_version(db, plan) if plan.status in {"approved", "superseded"} else None
    if newer is not None:
        raise StaleEdit(f"A newer version of this plan already exists (version {newer.version}, "
                        f"{'approved' if newer.status == 'approved' else 'draft'}). Open it to keep working, so the "
                        "two versions do not diverge.", newer.id)
    if if_match and if_match != plan_etag(plan):
        raise StaleEdit("This plan was changed elsewhere (in another tab, window or by another person) after you "
                        "opened it. Load the latest version and review it; nothing was saved here.", plan.id)


def update_plan(db: Session, plan: Plan, data: dict, title: str | None = None) -> Plan:
    """Editing an approved plan creates a new draft version; drafts are edited in place."""
    data = dict(data)
    data.pop("column_types", None)  # drafts follow the current profile; types are pinned again on approval
    _sync_repairs(db, plan, data)
    if plan.data.get("variant_of") or plan.data.get("sweep_choice"):  # an edited variant is the user's own plan
        data.pop("variant_of", None)
        data.pop("variant", None)
        data.pop("sweep_choice", None)
        if title is None and (plan.title or "").startswith("Variant · "):
            title = plan.title[len("Variant · "):] + " (edited from a sweep variant)"
    if plan.kind == "reproduction":
        old = {d["id"]: d for d in plan.data.get("sample", {}).get("decisions", [])}
        for d in data.get("sample", {}).get("decisions", []):
            prev = old.get(d.get("id"))
            if prev and prev.get("choice") != d.get("choice"):
                d["user_changed"] = True
                d["evidence_original"] = prev.get("evidence_original", prev.get("evidence"))
                d["evidence"] = "user"
                d["rationale"] = (prev.get("rationale", "") + " Changed by you from "
                                                               f"'{prev.get('choice')}' to '{d.get('choice')}'.").strip()
    if plan.status == "draft":
        plan.data = data
        if title:
            plan.title = clip(title)
        db.flush()
        return plan
    new = Plan(project_id=plan.project_id, kind=plan.kind, title=clip(title or plan.title),
               version=plan.version + 1, status="draft", data=data, parent_id=plan.id)
    db.add(new)
    db.flush()
    return new


def approve(db: Session, plan: Plan) -> Plan:
    errors, _ = validate_plan(db, plan)
    if errors:
        raise PlanError("The plan has problems that must be fixed before approval.", errors)
    if plan.kind == "analysis":
        # Pin the column types the reviewed code was generated with (see datasets.codegen).
        profile = _profile(db, plan) or {}
        kinds = {c["name"]: c["kind"] for c in profile.get("columns", [])}
        used = ds_codegen._used(plan.data)
        plan.data = {**plan.data, "column_types": {n: kinds[n] for n in used if n in kinds}}
    plan.status = "approved"
    plan.approved_at = utcnow()
    plan.content_hash = content_hash(plan.data)
    # A new version replaces the one it was made from (sensitivity variants are siblings, not replacements):
    # the older version is superseded, so nobody keeps editing or approving it alongside the new one.
    if plan.parent_id and not plan.data.get("variant_of"):
        parent = db.get(Plan, plan.parent_id)
        # A sensitivity variant stays approved: it is the record of a test, even after a copy of it is edited.
        if parent is not None and parent.status == "approved" and not parent.data.get("variant_of"):
            parent.status = "superseded"
    db.flush()
    return plan


def shape_errors(kind: str, data) -> list[str]:
    """Structural problems in an edited plan (the editor never makes them; a hand-made API request can). Refused before
    anything is saved, so code generation and validation never meet a null where an object or list belongs."""
    if not isinstance(data, dict):
        return ["The plan must be an object."]
    errs: list[str] = []

    def must(obj: dict, key: str, typ: type, where: str) -> None:
        if key in obj and not isinstance(obj[key], typ):
            errs.append(f"{where}{key} must be {'a list' if typ is list else 'an object'}.")

    def items(obj: dict, key: str, where: str, what: str) -> None:
        v = obj.get(key)
        if isinstance(v, list) and not all(isinstance(x, dict) for x in v):
            errs.append(f"Each item of {where}{key} must be an object ({what}).")
    if kind == "analysis":
        for k in ("variables", "options", "preprocessing", "data"):
            must(data, k, dict, "")
        pre = data.get("preprocessing")
        if isinstance(pre, dict):
            must(pre, "filters", list, "preprocessing.")
            items(pre, "filters", "preprocessing.", "a column, an operator and a value")
    else:
        for k in ("sample", "analysis", "materials", "target"):
            must(data, k, dict, "")
        must(data, "comparisons", list, "")
        items(data, "comparisons", "", "a reported value to compare")
        sample = data.get("sample")
        if isinstance(sample, dict):
            for k, what in (("filters", "a column, an operator and a value"), ("transforms", "a column and an operation"),
                            ("decisions", "a decision and its choice")):
                must(sample, k, list, "sample.")
                items(sample, k, "sample.", what)
            for k in ("dropna", "standard_errors"):
                must(sample, k, dict, "sample.")
        a = data.get("analysis")
        if isinstance(a, dict):
            must(a, "models", list, "analysis.")
            items(a, "models", "analysis.", "a name and its terms")
            must(a, "rows", list, "analysis.")
            items(a, "rows", "analysis.", "a variable and a statistic")
    return errs


def start_run(db: Session, plan: Plan) -> Run:
    from .commitments import for_plan

    # A committed version stays runnable after an edit supersedes it: it is the record of what was planned.
    if plan.status != "approved" and not (plan.status == "superseded" and for_plan(db, plan)):
        raise PlanError("Approve the plan before running it.")
    errors, _ = validate_plan(db, plan)
    if errors:
        raise PlanError("The plan is no longer valid for the current data.", errors)
    project = db.get(Project, plan.project_id)
    data_ref = (plan.data.get("data") if plan.kind == "analysis" else plan.data.get("materials", {}).get("data")) or {}
    data_file = db.get(StoredFile, data_ref.get("file_id", "")) if data_ref else None
    if data_file is None:
        raise PlanError("The dataset used by this plan was deleted. Upload it again and create a new plan.")
    if data_file.sha256 != data_ref.get("sha256"):
        raise PlanError("The dataset changed since this plan was created. Create a new plan for the new version.")
    code = generate_code(db, plan)
    inputs = [input_record(data_file)]
    params: dict = {}
    code_origin = "template"
    command = "python analysis.py" if plan.kind == "analysis" else "python reproduction.py"
    citations: list[dict] = []
    limitations: list[str] = list(plan.data.get("limitations", []))
    if plan.kind == "analysis":
        params = {"method": plan.data["method"], "options": plan.data.get("options", {}),
                  "seed": plan.data.get("options", {}).get("seed"),
                  "preprocessing": plan.data.get("preprocessing", {})}
        title = f"{plan.title}"
    else:
        t = plan.data["target"]
        title = plan.title or f"Reproduce {t['label']}"
        citations = [{"kind": "paper", "page": t["page"], "label": t["label"], "quote": t["title"]}]
        for d in plan.data.get("sample", {}).get("decisions", []):
            citations += [s for s in d.get("sources", [])][:1]
            if d.get("evidence") == "inferred":
                limitations.append(f"Inferred decision: {d['question']} → {d['choice']}.")
            elif d.get("variant_choice"):
                limitations.append(f"Sensitivity variant (not the paper's or the authors' choice): {d['question']} → "
                                   f"{d['choice']}.")
            elif d.get("evidence") == "user":
                limitations.append(f"Your decision: {d['question']} → {d['choice']}.")
        limitations.insert(0, plan.data.get("scope_statement", ""))
        params = {"seed": plan.data.get("seed", 0), "approach": plan.data.get("approach", "template")}
        if plan.data.get("variant_of"):
            params["variant_of"] = plan.data["variant_of"]
        if plan.data.get("approach") == "authors_code":
            ac = plan.data["authors_code"]
            code_files = [c["file_id"] for c in plan.data.get("materials", {}).get("code", [])]
            entry = ac.get("entry_name", "")
            code_origin = "uploaded"
            # What runs inside the container, from the folder that holds code/ and inputs/.
            command = f"python {shlex.quote('code/' + entry)} {shlex.quote('inputs/' + data_file.original_name)}"
            params.update({"code_files": code_files, "argv": [f"code/{entry}", f"inputs/{data_file.original_name}"]})
            for fid in code_files:
                sf = db.get(StoredFile, fid)
                if sf:
                    inputs.append(input_record(sf) | {"path": f"code/{sf.original_name}"})
            title = plan.title or f"Run authors' code for {t['label']}"
    run = Run(project_id=project.id, plan_id=plan.id, kind=plan.kind, title=clip(title), status="queued",
              code_origin=code_origin, inputs=inputs, plan_snapshot={**plan.data, "_plan": {
                  "id": plan.id, "version": plan.version, "title": plan.title}},
              plan_hash=plan.content_hash, code=code, command=command, params=params,
              provider=plan.data.get("provider", {}), citations=citations,
              limitations=[x for x in limitations if x])
    db.add(run)
    db.flush()
    rid = run.id
    db.commit()
    enqueue_run(rid)
    return run


def _post_analysis(db: Session, run: Run) -> None:
    if run.status == "succeeded":
        it = interpret(run.plan_snapshot, run.outputs)
        data = next((i for i in run.inputs or [] if i.get("role") == "data"), {})
        prof = profile_for_file(db, run.project_id, data.get("file_id"))
        structure = ((prof.data if prof else {}).get("overview") or {}).get("structure") or {}
        method = run.plan_snapshot.get("method")
        snap = run.plan_snapshot or {}
        handled = (snap.get("options") or {}).get("cluster") or (snap.get("preprocessing") or {}).get("one_per_unit")
        if structure.get("type") == "panel" and method in {"regression", "group_comparison", "correlation", "prediction"} \
                and not handled:  # (clustered errors or one row per unit already deal with it)
            units = f"{structure.get('unit_column')} × {structure.get('time_column')}"
            it.setdefault("caveats", []).append(
                f"Rows repeat the same units over time (panel data: {units}). The same units appear in both the "
                "training and the held-out rows, so the held-out score is optimistic about new units; split by "
                "unit to test that." if method == "prediction" else
                f"Rows repeat the same units over time (panel data: {units}). This analysis treats every row as "
                "independent, so its p-values and confidence intervals are too optimistic; consider one period or "
                "unit-level averages.")
        run.interpretation = it


def _post_reproduction(db: Session, run: Run) -> None:
    from .papers.verdicts import significance_legend

    snap = run.plan_snapshot or {}
    doc = latest_artifact(db, run.project_id, "paper_document")
    targets = latest_artifact(db, run.project_id, "paper_targets")
    tid = (snap.get("target") or {}).get("id")
    target = next((t for t in (targets.data.get("targets", []) if targets else []) if t.get("id") == tid), {})
    # The note printed under the table (the caption's note), then the parser's notes about it.
    notes = [target.get("note") or (snap.get("target") or {}).get("note") or ""] + list((target.get("table") or {}).get("notes") or [])
    legend = significance_legend(doc.data if doc else None, notes, (snap.get("target") or {}).get("page"),
                                 (snap.get("target") or {}).get("label"))
    cmp = reproduction.compare(snap, run.outputs, run.status, legend)
    if run.code_origin == "uploaded" and run.status == "succeeded":
        cmp["summary"] = ("The authors' code ran, but its printed output is not parsed automatically. Compare the "
                          "log output with the paper's values; no automatic match was recorded.")
        cmp["verdict"] = "could_not_check"
        for row in cmp.get("rows", []):  # the values are in the log, not missing
            row.update({"computed": None, "difference": None, "status": "not_checked",
                        "reason": "Read this value from the log: the authors' output is not parsed."})
        cmp["n_matched"] = cmp["n_checked"] = 0
    if run.status == "not_executed":
        cmp["summary"] = "Nothing was executed, so the result could not be checked. " + (run.error or {}).get("hint", "")
    if run.code_origin != "uploaded":
        from .papers.sample_flow import sample_flow

        cmp["sample_flow"] = sample_flow(snap, run.outputs, doc.data if doc else None)
    else:
        cmp["conclusion"] = None
    run.comparison = cmp


POSTPROCESSORS["analysis"] = _post_analysis
POSTPROCESSORS["reproduction"] = _post_reproduction
