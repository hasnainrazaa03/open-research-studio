"""One rule for "was this result reproduced?", used by the project page and the project report alike.

A result's verdict comes from the researcher's own attempts (runs of plans they approved), taking the best one;
sensitivity variants created by the decision-variant tool never count toward it (otherwise trying options until
one matches would read as a reproduction), but they are counted and reported. Authors'-code runs are not compared
automatically and do not count either.
"""
from __future__ import annotations

RANK = {"matched": 3, "partial": 2, "not_matched": 1, "could_not_check": 0}


def _verdict(run) -> str:
    return (run.comparison or {}).get("verdict") or "could_not_check"


def result_status(runs: list) -> dict:
    """``runs`` are the template-approach runs of one result, newest first."""
    active = [r for r in runs if r.status in {"queued", "running"}]
    finished = [r for r in runs if r.status not in {"queued", "running"}]
    own = [r for r in finished if not (r.plan_snapshot or {}).get("variant_of")]
    variants = [r for r in finished if (r.plan_snapshot or {}).get("variant_of")]
    if not own:
        return {"verdict": None, "run_id": None, "latest_run_id": None, "latest_verdict": None,
                "n_runs": len(finished), "n_variants": len(variants), "in_progress": bool(active)}
    best = max(own, key=lambda r: (RANK.get(_verdict(r), 0), (r.comparison or {}).get("n_matched") or 0, r.created_at))
    latest = own[0]
    return {"verdict": _verdict(best), "run_id": best.id, "latest_run_id": latest.id, "latest_verdict": _verdict(latest),
            "n_runs": len(finished), "n_variants": len(variants), "in_progress": bool(active)}


def coverage(targets: list[dict], runs: list) -> dict[str, dict]:
    """Status per detected result. ``runs`` are all of the project's reproduction runs, newest first. The latest
    finished run of the authors' own code is reported alongside (``authors_run_id``/``authors_run_status``), so a
    result whose only attempt was the authors' code reads as "ran, not compared" rather than "not attempted"."""
    by_target: dict[str, list] = {}
    authors: dict[str, list] = {}
    for r in runs:
        tid = ((r.plan_snapshot or {}).get("target") or {}).get("id")
        if not tid:
            continue
        if r.code_origin == "uploaded":
            if r.status not in {"queued", "running"}:
                authors.setdefault(tid, []).append(r)
        elif r.code_origin == "template":
            by_target.setdefault(tid, []).append(r)
    out = {}
    for t in targets:
        st = result_status(by_target.get(t["id"], []))
        a = authors.get(t["id"], [])
        st["authors_run_id"] = a[0].id if a else None
        st["authors_run_status"] = a[0].status if a else None
        out[t["id"]] = st
    return out
