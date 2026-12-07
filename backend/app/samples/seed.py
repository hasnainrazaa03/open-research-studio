"""Create the sample projects on first start (and on request).

Sample projects run through exactly the same pipeline as user projects. Their inputs are simulated data and a
fictional paper, and they are labeled as samples everywhere in the UI.
"""
from __future__ import annotations

import copy
import logging
import threading
import time
from pathlib import Path

from sqlalchemy import select

from ..db import session_scope
from ..models import Plan, Project
from ..services.common import latest_artifact, latest_file, file_ref
from ..services.datasets.questions import assess
from ..services.datasets.service import process_dataset
from ..services.papers import reproduction
from ..services.papers.service import materials, process_paper
from ..services.plans import approve, start_run
from ..storage import save_upload

log = logging.getLogger("ors.seed")
ASSETS = Path(__file__).parent / "assets"
_lock = threading.Lock()

PAPER_DESC = ("Sample project. A fictional paper with simulated survey data, a codebook and the authors' analysis "
              "script. Use it to explore the walkthrough, the replication guide and a reproduction of Table 2. "
              "The findings are not real research results.")
DATASET_DESC = ("Sample project. A simulated panel of 420 school districts (2015–2022) with realistic data problems: "
                "a missing-data code (999), inconsistent category spellings, numbers stored as text and duplicate "
                "rows. The data do not describe real districts.")


def _existing_keys() -> set[str]:
    with session_scope() as db:
        return {(p.state or {}).get("sample_key") for p in db.scalars(select(Project).where(Project.is_sample))}


def _create(kind: str, title: str, desc: str, key: str, files: list[tuple[str, str]]) -> str:
    with session_scope() as db:
        p = Project(kind=kind, title=title, description=desc, is_sample=True, state={"sample_key": key})
        db.add(p)
        db.flush()
        for role, name in files:
            with (ASSETS / name).open("rb") as fh:
                save_upload(db, p, role, name, fh)
        return p.id


def seed_paper() -> None:
    pid = _create("paper", "SAMPLE · Broadband access and employment (fictional paper)", PAPER_DESC, "paper", [
        ("paper", "rural_broadband_paper.pdf"), ("data", "rural_broadband_survey.csv"),
        ("codebook", "rural_broadband_codebook.md"), ("code", "rural_broadband_analysis.py")])
    process_paper(pid)
    with session_scope() as db:
        doc = latest_artifact(db, pid, "paper_document")
        targets = latest_artifact(db, pid, "paper_targets")
        if not doc or not targets:
            return
        target = next((t for t in targets.data["targets"] if t["id"] == "table-2"), None)
        if target is None:
            return
        wt = latest_artifact(db, pid, "paper_walkthrough")
        prof = latest_artifact(db, pid, "data_profile")
        sup = latest_artifact(db, pid, "paper_supplements")
        mats = materials(db, pid)
        base = reproduction.draft_plan(target, doc.data, wt.data, prof.data if prof else None,
                                       sup.data.get("code_hits", []), mats["data"], mats["code"])
        # Runs are created in this order so the project's latest run is the faithful reproduction.
        # 1) Running the authors' own code requires a container; without Docker it is recorded as not executed
        code = [c for c in mats["code"] if c["name"].endswith(".py")]
        if code:
            ac = copy.deepcopy(base)
            ac["approach"] = "authors_code"
            ac["authors_code"] = {"file_id": code[0]["file_id"], "entry_name": code[0]["name"],
                                  "entrypoint": code[0]["name"]}
            p3 = Plan(project_id=pid, kind="reproduction", title="Reproduce Table 2 (authors' code)",
                      status="draft", data=ac)
            db.add(p3)
            db.flush()
            approve(db, p3)
            db.commit()
            start_run(db, p3)
        # 2) A variant with a different, defensible choice for zero incomes -> shows a discrepancy
        alt = copy.deepcopy(base)
        for d in alt["sample"]["decisions"]:
            if d["kind"] == "log_zero":
                d.update({"choice": "log1p", "user_changed": True, "evidence": "inferred",
                          "rationale": "Sample variant: keeps zero incomes using log(1 + x) to show how an "
                                       "ambiguous preprocessing step changes the result."})
        p2 = Plan(project_id=pid, kind="reproduction", title="Reproduce Table 2 — variant: keep zero incomes",
                  status="draft", data=alt)
        db.add(p2)
        db.flush()
        approve(db, p2)
        db.commit()
        start_run(db, p2)
        # 3) The plan as drafted (decisions taken from the authors' code)
        p1 = Plan(project_id=pid, kind="reproduction", title="Reproduce Table 2", status="draft", data=base)
        db.add(p1)
        db.flush()
        approve(db, p1)
        db.commit()
        start_run(db, p1)


def seed_dataset() -> None:
    pid = _create("dataset", "SAMPLE · School district indicators (simulated)", DATASET_DESC, "dataset",
                  [("data", "district_indicators.csv")])
    process_dataset(pid)
    with session_scope() as db:
        prof = latest_artifact(db, pid, "data_profile")
        data = latest_file(db, pid, "data")
        if not prof or not data:
            return
        from ..services.common import save_artifact

        for q, run_it in [("How do graduation rates differ by locale?", True),
                          ("Does per pupil spending improve graduation rates?", False)]:
            out, stamp = assess(q, prof.data, file_ref(data))
            if not out["plan"]:
                continue
            out["plan"]["provider"] = stamp
            plan = Plan(project_id=pid, kind="analysis",
                        title=f"{out['assessment']['method_label']}: {q}", status="draft", data=out["plan"])
            db.add(plan)
            db.flush()
            out["assessment"]["plan_id"] = plan.id
            save_artifact(db, pid, "assessment", out["assessment"], stamp)
            if run_it:
                approve(db, plan)
                db.commit()
                start_run(db, plan)
            db.commit()


def seed_samples(only_missing: bool = True) -> list[str]:
    with _lock:
        keys = _existing_keys() if only_missing else set()
        created = []
        for key, fn in [("paper", seed_paper), ("dataset", seed_dataset)]:
            if key in keys:
                continue
            try:
                fn()
                created.append(key)
            except Exception:  # never block startup on sample creation
                log.exception("Could not create sample project %s", key)
        return created


def _seed_when_sandbox_settled(max_wait_s: float = 900) -> None:
    """On a new server the worker image may still be building: wait for it (up to 15 minutes), so the samples'
    runs use Docker, as later runs will, instead of a weaker sandbox or "not executed"."""
    from ..services.execution.sandbox import BACKENDS

    deadline = time.monotonic() + max_wait_s
    while BACKENDS["docker"].status()["state"] == "building" and time.monotonic() < deadline:
        time.sleep(5)
    seed_samples()


def seed_in_background() -> None:
    threading.Thread(target=_seed_when_sandbox_settled, daemon=True, name="ors-seed").start()
