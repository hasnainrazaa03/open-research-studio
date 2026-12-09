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
    target = (plan.data.get("target") or {}).get("id")
    key = analysis_key(plan.data) if plan.kind == "analysis" else None
    earlier = []
    for r in runs:
        rp = db.get(Plan, r.plan_id) if r.plan_id else None
        snap = r.plan_snapshot or {}
        shared = sorted(mine & _variables(snap)) if snap else []
        earlier.append({"id": r.id, "title": r.title, "created_at": iso(r.created_at), "status": r.status,
                        "result": _summary(r),
                        "same_analysis": bool(rp and (lineage_root(db, rp) == root
                                                      or (target and (snap.get("target") or {}).get("id") == target)
                                                      or (key and snap.get("method") and analysis_key(snap) == key))),
                        "shared_variables": shared})
    own_q = (plan.data.get("question") or "").strip()
    ext = (project.state or {}).get("extension_of") or {}
    if ext.get("run_id"):
        # An extension starts from a reproduction on the same data: that run was seen before anything here. It is
        # the same analysis for the extension's starting plan (and plans asking the same thing), not for every plan.
        start = db.get(Plan, ext["plan_id"]) if ext.get("plan_id") else None
        same = bool(start and (lineage_root(db, start) == root
                               or (key and analysis_key(start.data or {}) == key)))
        src = db.get(Run, ext["run_id"])
        if src is not None:
            earlier.insert(0, {"id": src.id, "title": f"{src.title} (the reproduction this extends)",
                               "created_at": iso(src.created_at), "status": src.status, "result": _summary(src),
                               "same_analysis": same,
                               "shared_variables": sorted(mine & _variables(src.plan_snapshot or {}))})
        else:
            # The paper project was deleted since: what the extension recorded about the run when it was made.
            word = {"matched": "matched the paper", "partial": "partly matched"}.get(ext.get("verdict"), ext.get("verdict"))
            counts = (f" ({ext['n_matched']} of {ext['n_checked']} values)" if ext.get("n_checked") else "")
            earlier.insert(0, {"id": ext["run_id"],
                               "title": f"Reproduction of {ext.get('target_label') or 'a result'} in "
                                        f"“{ext.get('paper_title') or 'the paper'}” (the reproduction this extends; its "
                                        "paper project has since been deleted)",
                               "created_at": ext.get("run_created_at"), "status": "succeeded",
                               "result": f"{word}{counts}", "same_analysis": same,
                               "shared_variables": sorted(mine & _variables(start.data if start else {}))})
    questions = [a.data.get("question") for a in db.scalars(
        select(Artifact).where(Artifact.project_id == project.id, Artifact.kind == "assessment")
        .order_by(Artifact.version)) if (a.data or {}).get("question") and a.data["question"].strip() != own_q]
    return {"data": {"name": data_ref.get("name"), "version": data_ref.get("version"),
                     "sha256": data_ref.get("sha256")},
            "profile_shown": plan.kind == "analysis",  # the profile is computed and shown when the data is added
            "raw_rows": seen.get("raw_rows"), "finding_rows": seen.get("finding_rows"),
            "earlier_runs": earlier, "questions": list(dict.fromkeys(questions))[:50]}


FINGERPRINT_HOW = ("SHA-256 of the UTF-8 bytes of the record without its \"fingerprint\" field, written as JSON with "
                   "sorted keys, non-ASCII characters escaped as \\uXXXX, and the separators \", \" and \": \" (Python: "
                   "hashlib.sha256(json.dumps(record_without_fingerprint, sort_keys=True, ensure_ascii=True, "
                   "separators=(', ', ': '), default=str).encode()).hexdigest())")


def fingerprint(record: dict) -> str:
    """Every field of the record counts (what was committed, and what decides how runs are classified)."""
    body = {k: v for k, v in record.items() if k != "fingerprint"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def _norm_q(q: str | None) -> str:
    return " ".join((q or "").lower().split()).rstrip("?")


def analysis_key(data: dict) -> list:
    """What makes two dataset plans the same analysis: the method and the variable it is about."""
    v = data.get("variables") or {}
    main = v.get("outcome") or v.get("value") or v.get("target") or sorted(v.get("variables") or [None])[0]
    return [data.get("method"), main, v.get("group")]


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
    if any((p.data or {}).get("variant_of") == plan.id for p in db.scalars(
            select(Plan).where(Plan.project_id == plan.project_id))):
        return ("Variants of this plan already exist, so their results may have been seen: committing it now would "
                "not be a pre-commitment.")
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
              "question": plan.data.get("question"),
              "analysis_key": analysis_key(plan.data) if plan.kind == "analysis" else None,
              "expectation": (expectation or "").strip()[:4000], "exposure": exposure(db, project, plan)}
    record["fingerprint"] = fingerprint(record)
    save_artifact(db, plan.project_id, KIND, record, {"name": "local", "model": "commitment-v1"})
    return record


def public(c: dict) -> dict:
    """A commitment without the frozen plan body (for listings)."""
    return {k: v for k, v in c.items() if k != "plan_data"} | {"intact": fingerprint(c) == c.get("fingerprint")}


APPROACH = {"template": "rebuilt from the paper", "authors_code": "the authors' code"}
REPAIR_PATHS = ("preprocessing.normalize_categories", "preprocessing.placeholders", "preprocessing.sentinels",
                "preprocessing.out_of_range")


def _related(c: dict, plan: Plan | None, root: str | None, target: str | None, snap: dict) -> bool:
    if c["lineage_root"] == root or (target and c.get("target_id") == target):
        return True
    if plan is not None and plan.data.get("variant_of") == c["plan_id"]:
        return True
    if c.get("plan_kind") == "analysis" and snap.get("method"):
        return (bool(c.get("question")) and _norm_q(c.get("question")) == _norm_q(snap.get("question"))) \
            or (c.get("analysis_key") is not None and analysis_key(snap) == c["analysis_key"])
    return False


def _ordinal(n: float) -> str:
    n = int(round(n))
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _outliers_words(o) -> str:
    if not o:
        return "kept as they are"
    how = "dropped" if o.get("mode") == "trim" else "capped (winsorized)"
    return (f"extreme values of {o.get('column')} {how} outside its {_ordinal(100 * (o.get('lower') or 0))}–"
            f"{_ordinal(100 * (o.get('upper') or 1))} percentile")


def _per_unit_words(u) -> str:
    return f"one row per {u.get('unit')} (its latest {u.get('time')})" if u else "every row"


GROUPED = {"preprocessing.outliers": ("Extreme values", _outliers_words),
           "preprocessing.one_per_unit": ("Rows per unit", _per_unit_words)}


def deviations(c: dict, snap: dict, run: Run) -> list[dict]:
    """How a run's plan differs from a commitment, field by field, including the data file it used."""
    from .compare import plan_diff
    from .datasets.codegen import _used

    devs = []
    committed, mine = c["plan_data"], {k: v for k, v in snap.items() if k != "_plan"}
    try:
        both = set(_used(committed)) & set(_used(mine)) if committed.get("variables") and mine.get("variables") else None
    except (KeyError, TypeError):
        both = None
    for d in plan_diff(committed, mine):
        if d["path"].startswith(("suggested_filters", "commitment", "sweep_choice", "variant_of", "extension")):
            continue
        if both is not None and d["path"].startswith(REPAIR_PATHS):
            # A repair on a column one of the plans does not use is no choice about this analysis.
            a = (committed.get("preprocessing") or {}).get(d["path"].split(".")[1])
            b = (mine.get("preprocessing") or {}).get(d["path"].split(".")[1])
            keep = (lambda x: {k: x[k] for k in x if k in both} if isinstance(x, dict) else
                    sorted(k for k in (x or []) if k in both))
            if keep(a or ({} if isinstance(b, dict) else [])) == keep(b or ({} if isinstance(a, dict) else [])):
                continue
        if d["path"] == "approach":
            d = {**d, "a": APPROACH.get(d["a"], d["a"]), "b": APPROACH.get(d["b"], d["b"])}
        if d["path"] == "preprocessing.sentinels" or d["path"].startswith("preprocessing.sentinels."):
            # Per column, in words: codes such as 999 treated as missing, or analysed as numbers.
            ca = (committed.get("preprocessing") or {}).get("sentinels") or {}
            cb = (mine.get("preprocessing") or {}).get("sentinels") or {}

            def words(x) -> str:
                shown = [str(int(c)) if isinstance(c, float) and c.is_integer() else str(c) for c in (x or [])]
                return f"treated as missing ({', '.join(shown)})" if x else "analysed as numbers"
            for col in sorted(set(ca) | set(cb)):
                key = f"preprocessing.sentinels.{col}"
                if ca.get(col) != cb.get(col) and (both is None or col in both) and not any(x["path"] == key for x in devs):
                    devs.append({"path": key, "label": f"Missing-data codes in {col}", "a": words(ca.get(col)),
                                 "b": words(cb.get(col))})
            continue
        whole = next((k for k in GROUPED if d["path"] == k or d["path"].startswith(k + ".")), None)
        if whole:
            # One choice (extreme values, one row per unit), not one deviation per field of it.
            if any(x["path"] == whole for x in devs):
                continue
            label, words = GROUPED[whole]
            sec, key = whole.split(".")
            d = {"path": whole, "label": label, "a": words((committed.get(sec) or {}).get(key)),
                 "b": words((mine.get(sec) or {}).get(key))}
        devs.append(d)
    ref = (committed.get("data") or (committed.get("materials") or {}).get("data") or {})
    used = next((i for i in run.inputs or [] if i.get("role") == "data"), {})
    if ref.get("sha256") and used.get("sha256") and ref["sha256"] != used["sha256"]:
        devs.insert(0, {"path": "data", "label": "Data file",
                        "a": f"{ref.get('name')} (version {ref.get('version')})",
                        "b": f"{str(used.get('path', '')).removeprefix('inputs/')} (version {used.get('version')})"})
    return devs


def run_status(db: Session, run: Run) -> dict | None:
    """How a run stands against the project's commitments: pre_committed, exploratory (with deviations from the
    commitment in force when it was made), before (made before any commitment that covers it), or None when the project
    has no commitment."""
    cs = all_commitments(db, run.project_id)
    if not cs or run.plan_id is None:
        return None
    plan = db.get(Plan, run.plan_id)
    snap = run.plan_snapshot or {}
    root = lineage_root(db, plan) if plan else None
    target = (snap.get("target") or {}).get("id")
    snap_version = (snap.get("_plan") or {}).get("version")
    made = iso(run.created_at)
    own = [c for c in cs if c["plan_id"] == run.plan_id and (snap_version is None or snap_version == c["plan_version"])]
    if own:
        c = own[-1]
        if made >= c["committed_at"]:
            return {"status": "pre_committed", "commitment": public(c), "deviations": []}
        return {"status": "before", "commitment": public(c), "deviations": [],
                "note": "Started before the commitment was recorded, so it is not counted as pre-committed."}
    related = [c for c in cs if _related(c, plan, root, target, snap)]
    if not related:
        return {"status": "exploratory", "commitment": None, "deviations": [],
                "note": "No commitment covers this analysis: it is exploratory."}
    in_force = [c for c in related if c["committed_at"] <= made]
    if not in_force:
        return {"status": "before", "commitment": public(related[0]), "deviations": [],
                "note": "Made before the commitment, and listed in its record of what had been seen."}
    c = in_force[-1]  # the latest commitment already made when this run started
    devs = deviations(c, snap, run)
    n = len(devs)
    return {"status": "exploratory", "commitment": public(c), "deviations": devs,
            "note": (f"deviates from the plan committed on {c['committed_at'][:16].replace('T', ' ')} UTC in {n} "
                     f"field{'s' if n != 1 else ''}.") if devs else
                    "another plan version with the same content as the commitment."}


def record_seen(project_id: str, what: str) -> None:
    """Note that something was shown in the app (raw rows, rows behind a data-quality finding)."""
    from ..db import session_scope
    from .common import _state_lock

    if what not in {"raw_rows", "finding_rows"}:
        raise CommitError("Unknown view.")
    with _state_lock, session_scope() as db:  # the same lock as every other write to project.state
        project = db.get(Project, project_id)
        if project is None:
            return
        state = dict(project.state or {})
        exp = dict(state.get("exposure") or {})
        now = iso(utcnow())
        cur = dict(exp.get(what) or {"first": now, "times": 0})
        cur["last"], cur["times"] = now, int(cur.get("times") or 0) + 1
        exp[what] = cur
        state["exposure"] = exp
        project.state = state


def full_record(c: dict) -> dict:
    """The whole record, as committed, for anyone to check its fingerprint ("record" is exactly what was hashed,
    plus the fingerprint itself)."""
    return {"record": c, "fingerprint_how": FINGERPRINT_HOW, "not_proof_of_time": NOT_PROOF}
