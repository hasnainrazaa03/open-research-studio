"""Project report: one document that hands a project off (to a supervisor, a class, a lab notebook).

Built only from what the project recorded (walkthrough, plans, runs, comparisons, notes), as generic sections and
blocks, so the in-app printable page and the Markdown download say exactly the same thing. It never claims more
than the runs checked: verdicts follow the same rule as the project page (papers.coverage), unattempted results
and unfinished processing are stated, sensitivity variants are reported but never count as the reproduction, and
samples say so. All times are UTC.
"""
from __future__ import annotations

from urllib.parse import quote

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Artifact, Note, Plan, Project, Run, iso, utcnow
from .common import current_profile, latest_artifact, latest_file
from .papers.coverage import coverage

EVIDENCE = {"stated": "stated in the paper", "supplement": "from supplementary material", "inferred": "inferred",
            "missing": "missing or unclear", "user": "your decision", "background": "background"}
VERDICT = {"matched": "Matched", "partial": "Partially matched", "not_matched": "Did not match",
           "could_not_check": "Could not be checked"}
STATUS = {"match": "match", "mismatch": "mismatch", "not_checked": "not checked"}
EFFECT_WORDS = {"no_change": "makes no difference to the computed values",
                "within_rounding": "moves the values slightly; they still round to the printed numbers",
                "worse": "matters: switching away from the base plan's choice matches fewer printed values",
                "better": "matters: another option matches more printed values than the base plan's choice",
                "mixed": "matters: some options match more printed values than the base plan's choice, others fewer",
                "changes_unchecked": "changes the computed values (nothing is compared with the paper)"}


def _fmt(v, digits: int = 5) -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.{digits}g}"
    return str(v)


def _minus(text: str) -> str:
    """Typographic minus signs in a number, the exponent's included ("-7.48e-05" → "−7.48e−05")."""
    return text.replace("-", "−")


def _when(dt) -> str:
    return iso(dt)[:16].replace("T", " ") + " UTC" if dt else ""


def _plan_v(run: Run) -> str:
    return str(((run.plan_snapshot or {}).get("_plan") or {}).get("version", "?"))


def _table_block(t: dict, title: str, max_rows: int = 20) -> dict:
    rows = t.get("rows") or []
    note = t.get("note") or ""
    if len(rows) > max_rows:
        note = (note + " " if note else "") + f"First {max_rows} of {len(rows)} rows; all rows are in the run's export."
    return {"type": "table", "title": title, "columns": [str(c) for c in t.get("columns", [])],
            "rows": [[_fmt(c, 4) for c in r] for r in rows[:max_rows]], "note": note}


def _notes_section(db: Session, project: Project) -> dict | None:
    notes = list(db.scalars(select(Note).where(Note.project_id == project.id).order_by(Note.created_at)))
    if not notes:
        return None
    return {"id": "notes", "title": "Your notes", "intro": "Written by the researcher; not generated or checked by the app.",
            "blocks": [{"type": "list", "items": [
                {"text": n.body, "multiline": True,
                 "meta": _when(n.created_at) + (f" · about {n.ref_kind} {n.ref_id} (“{n.ref_label}”)" if n.ref_kind else "")}
                for n in notes]}]}


def _environment(run: Run | None) -> dict | None:
    if run is None or not run.environment:
        return None
    env = run.environment
    pk = env.get("packages") or {}
    return {"type": "facts", "items": [{"label": "Python", "value": f"{env.get('python', '')} on {env.get('platform', '')}"},
                                       {"label": "Packages", "value": ", ".join(f"{k} {v}" for k, v in pk.items())}]}


def _processing_note(project: Project, what: str) -> str | None:
    proc = (project.state or {}).get("processing") or {}
    if proc.get("status") == "running":
        return f"The {what} is still being processed ({proc.get('detail') or proc.get('stage') or 'working'}). Open the report again when it finishes."
    if proc.get("status") == "error":
        err = proc.get("error") or {}
        return f"Processing the {what} failed: {err.get('message', 'unknown error')}" + (f" {err['hint']}" if err.get("hint") else "")
    return None


def _commitments_section(db: Session, project: Project) -> dict | None:
    """Pre-committed and exploratory results (services/commitments.py), or None without a commitment."""
    from .commitments import NOT_PROOF, all_commitments, fingerprint, run_status

    cs = all_commitments(db, project.id)
    if not cs:
        return None
    runs = list(db.scalars(select(Run).where(Run.project_id == project.id, Run.status.notin_(["queued", "running"]))
                           .order_by(Run.created_at)))
    standing = {r.id: run_status(db, r) for r in runs}
    blocks: list[dict] = [{"type": "callout", "tone": "neutral", "text": NOT_PROOF}]
    for c in cs:
        e = c.get("exposure") or {}
        raw = e.get("raw_rows")
        earlier = e.get("earlier_runs") or []
        same = [x for x in earlier if x.get("same_analysis")]
        shared = sorted({v for x in earlier for v in x.get("shared_variables") or []})
        blocks.append({"type": "heading", "text": f"Commitment {c['id']}: plan “{c['plan_title']}” v{c['plan_version']}"})
        facts = [{"label": "Committed", "value": c["committed_at"][:16].replace("T", " ") + " UTC (this computer's clock)"},
                 {"label": "Fingerprint", "value": f"sha256 {c['fingerprint']}"
                  + ("" if fingerprint(c) == c.get("fingerprint") else " (the record no longer matches it: changed "
                                                                          "since it was committed)")},
                 {"label": "What you expected", "value": c.get("expectation") or "Not stated."},
                 {"label": "Data", "value": f"{(e.get('data') or {}).get('name')} · version "
                                            f"{(e.get('data') or {}).get('version')} · sha256 "
                                            f"{str((e.get('data') or {}).get('sha256') or '')[:12]}…"},
                 {"label": "Raw rows", "value": "; ".join(x for x in [
                     (f"opened in the app {raw['times']} time{'s' if raw['times'] != 1 else ''} before committing "
                      f"(first {raw['first'][:16].replace('T', ' ')} UTC)") if raw else "",
                     (f"rows behind data-quality findings shown {e['finding_rows']['times']} "
                      f"time{'s' if e['finding_rows']['times'] != 1 else ''}") if e.get("finding_rows") else ""] if x)
                  or "not opened in the app before committing (the file itself may still have been seen)"},
                 {"label": "Earlier runs", "value": (f"{len(earlier)} run{'s' if len(earlier) != 1 else ''} already "
                                                     f"existed" + (f", {len(same)} of this analysis" if same else "")
                                                     + (f"; {'it' if len(earlier) == 1 else 'they'} used "
                                                        f"{', '.join(shared)}, also in this plan" if shared else ""))
                  if earlier else "none"},
                 {"label": "Questions asked before", "value": str(len(e.get("questions") or [])) if e.get("questions")
                  else "none"}]
        if e.get("profile_shown"):
            facts.append({"label": "Profile", "value": "shown (it is computed when the data is added)"})
        blocks.append({"type": "facts", "items": facts})
        if earlier:
            blocks.append({"type": "list", "title": "Runs that already existed when it was committed",
                           "items": [{"text": f"{x['title']} (run {x['id']}, {x['status']}): {x['result']}",
                                      "meta": ("this analysis" if x.get("same_analysis") else "another analysis")
                                      + (f"; shared variables: {', '.join(x['shared_variables'])}"
                                         if x.get("shared_variables") else "")} for x in earlier[:30]]
                           + ([{"text": f"and {len(earlier) - 30} more"}] if len(earlier) > 30 else [])})
        if e.get("questions"):
            blocks.append({"type": "list", "title": "Questions asked before it was committed",
                           "items": [{"text": q} for q in e["questions"][:30]]
                           + ([{"text": f"and {len(e['questions']) - 30} more"}] if len(e["questions"]) > 30 else [])})
        mine = [r for r in runs if (standing.get(r.id) or {}).get("commitment", {}) and
                standing[r.id]["commitment"]["id"] == c["id"]]
        if mine:
            word = {"pre_committed": "Pre-committed", "exploratory": "Exploratory", "before": "Before the commitment"}
            blocks.append({"type": "table", "title": "Results under this commitment",
                           "columns": ["Run", "Date (UTC)", "Standing", "Result"],
                           "rows": [[f"{r.title} ({r.id})", _when(r.created_at), word[standing[r.id]["status"]]
                                     + (f" ({len(standing[r.id]['deviations'])} deviation"
                                        f"{'s' if len(standing[r.id]['deviations']) != 1 else ''})"
                                        if standing[r.id]["deviations"] else ""),
                                     (r.comparison or {}).get("summary") or (r.interpretation or {}).get("headline")
                                     or r.status] for r in mine],
                           "note": "Pre-committed: runs of the committed plan version. Exploratory: other runs of the "
                                   "same analysis, made after the commitment. Before the commitment: runs that "
                                   "already existed, listed in what had been seen."})
            for r in mine:
                devs = standing[r.id]["deviations"]
                if devs:
                    blocks.append({"type": "table", "title": f"How run {r.id} deviates from the commitment",
                                   "columns": ["Field", "Committed", "This run"],
                                   "rows": [[d["label"], d["a"] if d["a"] is not None else "—",
                                             d["b"] if d["b"] is not None else "—"] for d in devs]})
        else:
            blocks.append({"type": "paragraph", "text": "No run under this commitment has finished yet."})
    uncovered = [r for r in runs if (standing.get(r.id) or {}).get("status") == "exploratory"
                 and not standing[r.id].get("commitment")]
    if uncovered:
        blocks.append({"type": "paragraph", "text": f"{len(uncovered)} other run{'s' if len(uncovered) != 1 else ''} "
                       f"{'is' if len(uncovered) == 1 else 'are'} not covered by any commitment and "
                       f"{'is' if len(uncovered) == 1 else 'are'} exploratory: "
                       + ", ".join(f"{r.id} ({r.title})" for r in uncovered[:20])
                       + (f", and {len(uncovered) - 20} more" if len(uncovered) > 20 else "") + "."})
    return {"id": "commitments", "title": "Pre-committed and exploratory results", "blocks": blocks}


def _crosscheck_fact(run: Run) -> dict | None:
    """7.1: whether the run's headline numbers came out the same when computed a second way."""
    cc = (run.outputs or {}).get("crosscheck")
    if not cc:
        return None
    differ = [r["label"] for r in cc.get("rows", []) if r.get("status") == "differ"]
    parts = [cc["summary"]]
    if differ:
        parts.append("Differ: " + "; ".join(differ[:6]) + (" and more" if len(differ) > 6 else "") + ".")
    reasons = sorted({u["why"] for u in cc.get("unchecked") or []})
    if len(reasons) > 1:
        parts.append("Not recomputed: " + " ".join(reasons))
    parts += list(cc.get("notes") or [])
    return {"label": "Computed two ways", "value": " ".join(parts)}


def _decision_label(d: dict) -> str:
    return next((o["label"] for o in d.get("options", []) if o.get("value") == d.get("choice")), str(d.get("choice")))


def paper_report(db: Session, project: Project) -> dict:
    from .variants import summary as variant_summary

    doc = latest_artifact(db, project.id, "paper_document")
    if doc is None:
        status = _processing_note(project, "paper") or "No paper PDF has been processed yet. Add the PDF under Materials."
        sections = [{"id": "summary", "title": "Summary", "blocks": [{"type": "callout", "tone": "warn", "text": status}]}]
        notes = _notes_section(db, project)
        return _wrap(project, "", status, sections + ([notes] if notes else []))

    wt = latest_artifact(db, project.id, "paper_walkthrough")
    tg = latest_artifact(db, project.id, "paper_targets")
    targets = (tg.data if tg else {}).get("targets", [])
    plans = {p.id: p for p in db.scalars(select(Plan).where(Plan.project_id == project.id))}
    runs = list(db.scalars(select(Run).where(Run.project_id == project.id, Run.kind == "reproduction")
                           .order_by(Run.created_at.desc())))
    by_id = {r.id: r for r in runs}
    status = coverage(targets, runs)
    counts = {"matched": 0, "partial": 0, "not_matched": 0, "could_not_check": 0, "not_attempted": 0, "in_progress": 0}
    blocks: list[dict] = []
    shown_runs: list[Run] = []
    from .papers.consistency import table_checks

    prof = current_profile(db, project.id)
    for t in targets:
        st = status[t["id"]]
        blocks.append({"type": "heading", "text": f"{t['label']}: {t.get('title', '')}".strip()})
        from .papers.consistency import apply_dismissals

        cons = apply_dismissals(table_checks(t, doc.data, wt.data if wt else None, prof.data if prof else None),
                                t["id"], (project.state or {}).get("consistency_dismissed") or {})
        if cons is not None:
            flags = [f for f in cons["flags"] if f["severity"] == "flag" and not f.get("dismissed")]
            cnotes = [f for f in cons["flags"] if f["severity"] == "note" and not f.get("dismissed")]
            gone = [f for f in cons["flags"] if f.get("dismissed")]
            if not cons["n_checked"]:
                value = "Nothing could be checked in this table." + (" " + " ".join(cons["skipped"]) if cons["skipped"] else "")
            else:
                value = ((f"{len(flags)} flag{'s' if len(flags) != 1 else ''}" if flags else
                          "No open flags" if gone else "No flags")
                         + (f" and {len(cnotes)} note{'s' if len(cnotes) != 1 else ''}" if cnotes else "")
                         + (f" ({len(gone)} finding{'s' if len(gone) != 1 else ''} marked not applicable by the "
                            "researcher, listed below)" if gone else "")
                         + f" on the printed numbers ({cons['n_checked']} value{'s' if cons['n_checked'] != 1 else ''} "
                         "checked: " + "; ".join(cons["checks"]) + ")."
                         + (" Not checked: " + " ".join(cons["skipped"]) if cons["skipped"] else ""))
            blocks.append({"type": "facts", "items": [{"label": "Consistency checks", "value": value}]})
            for title, items in (("Consistency flags (arithmetic on the printed numbers; not a verdict on the paper)",
                                  flags),
                                 ("Consistency notes (possible, but worth a look)", cnotes),
                                 ("Marked not applicable by the researcher", gone)):
                if items:
                    blocks.append({"type": "list", "title": title,
                                   "items": [{"text": f"{f['row']}, {f['column']} ({f['raw']}): {f['text']}",
                                              "meta": f["arithmetic"] + (f" — Not applicable, as marked: "
                                                                         f"{f['dismissed'].get('reason') or 'no reason given'}"
                                                                         if f.get("dismissed") else "")}
                                             for f in items]})
        authors_note = ""
        authors_ran = st.get("authors_run_id") and st.get("authors_run_status") != "not_executed"
        if st.get("authors_run_id"):
            if authors_ran:
                ran = "ran to the end" if st["authors_run_status"] == "succeeded" else "stopped with an error"
                authors_note = (f"The authors' own code was also run for this result (run {st['authors_run_id']}) "
                                f"and {ran}; its printed output is not compared automatically.")
            else:
                authors_note = (f"A run of the authors' own code was requested for this result (run "
                                f"{st['authors_run_id']}) but not executed: such code runs only in a Docker container.")
        if st["verdict"] is None:
            if st["in_progress"]:
                counts["in_progress"] += 1
                blocks.append({"type": "paragraph", "text": "A run of this result is in progress."})
            elif authors_ran:
                counts["could_not_check"] += 1
                blocks.append({"type": "paragraph", "text": authors_note.replace(" also run", " run") + " Rebuild the "
                               "analysis from the paper's description to compare it with the paper automatically."})
            elif st.get("authors_run_id"):
                counts["not_attempted"] += 1
                blocks.append({"type": "paragraph", "text": authors_note + " Nothing else was attempted yet."})
            else:
                counts["not_attempted"] += 1
                why = "Only sensitivity variants were run, with no approved plan of your own." if st["n_variants"] else "Not attempted yet."
                blocks.append({"type": "paragraph", "text": why + ("" if t.get("supported") else " " + (t.get("support_note") or ""))})
            continue
        run = by_id[st["run_id"]]
        shown_runs.append(run)
        if authors_note:
            blocks.append({"type": "paragraph", "text": authors_note})
        counts[st["verdict"]] = counts.get(st["verdict"], 0) + 1
        cmp = run.comparison or {}
        facts = [{"label": "Verdict", "value": VERDICT.get(st["verdict"], st["verdict"]), "tone": st["verdict"]},
                 {"label": "Run shown", "value": f"{run.id} · {_when(run.created_at)} · plan v{_plan_v(run)} "
                                                 "(your best attempt; sensitivity variants are not counted)"}]
        if st["latest_run_id"] and st["latest_run_id"] != run.id:
            lr = by_id[st["latest_run_id"]]
            facts.append({"label": "Latest attempt", "value": f"{lr.id} · {_when(lr.created_at)} · plan v{_plan_v(lr)} · "
                                                              f"{VERDICT.get(st['latest_verdict'], st['latest_verdict'])}"})
        facts.append({"label": "Runs of this result",
                      "value": f"{st['n_runs']}" + (f", of which {st['n_variants']} sensitivity variants" if st["n_variants"] else "")
                      + ("; another run is in progress" if st["in_progress"] else "")})
        facts.append({"label": "Ran in", "value": (run.sandbox or {}).get("label") or "—"})
        if _crosscheck_fact(run):
            facts.append(_crosscheck_fact(run))
        from .papers.sample_flow import paper_of

        paper = paper_of(db, run)
        if paper and not paper["current"]:
            facts.append({"label": "Compared with", "value": f"{paper['name'] or 'an earlier paper file'}: an earlier paper "
                          f"file than the project's current one ({paper['current_name']}). The values and counts for this "
                          "result are that file's, not the current paper's."})
        concl = cmp.get("conclusion")
        if concl:
            from .papers.verdicts import legend_sentence, robustness, robustness_sentence

            facts.append({"label": "Same conclusion?", "value": concl["text"] + " " + legend_sentence(cmp.get("legend"))})
            rob = robustness_sentence(robustness(db, run)) if run.code_origin == "template" else ""
            if rob:
                facts.append({"label": "Robustness", "value": rob})
        from .papers.sample_flow import ledger_for

        flow = ledger_for(db, run)
        if flow and flow.get("n_stated"):
            e = flow.get("explanation")
            facts.append({"label": "Sample flow", "value": (
                f"first differs at “{e['step']}” ({e['difference']:+,} rows against the paper's stated count)"
                if e else f"row counts match all {flow['n_stated']} counts the paper states")})
        blocks.append({"type": "facts", "items": facts})
        if cmp.get("summary"):
            blocks.append({"type": "paragraph", "text": cmp["summary"]})
        decisions = (run.plan_snapshot or {}).get("sample", {}).get("decisions", [])
        if decisions:
            blocks.append({"type": "list", "title": "Researcher decisions in the run shown", "items": [
                {"text": f"{d.get('question', d.get('id'))} → {_decision_label(d)}", "evidence": d.get("evidence")}
                for d in decisions]})
        rows = cmp.get("rows") or []
        if rows:
            blocks.append({"type": "table", "title": "Values compared with the paper",
                           "columns": ["Value", "Paper", "Reproduced", "Difference", "Tolerance", "Status"],
                           "rows": [[r.get("label"), _fmt(r.get("reported_raw", r.get("reported"))), _fmt(r.get("computed")),
                                     _fmt(r.get("difference"), 3), (r.get("tolerance") or {}).get("label", ""),
                                     STATUS.get(r.get("status"), r.get("status")) + (" (checked against the PDF)" if r.get("verified") else "")
                                     + (" (estimate not reliable)" if r.get("unreliable") else " (computations differ)"
                                        if r.get("disputed") else " (not computed a second way)"
                                        if r.get("not_recomputed") else "")]
                                    for r in rows],
                           # 7.2: each reproduced value opens where it came from on the run page
                           "link_col": 2, "links": [f"/runs/{run.id}?explain={quote(r['key'], safe='')}"
                                                    if r.get("computed") is not None and r.get("key") else None for r in rows],
                           "note": cmp.get("provenance") or ""})
        elif (run.outputs or {}).get("tables"):
            blocks.append(_table_block(run.outputs["tables"][0], "Recomputed values (nothing to compare them with)"))
        # Sensitivity studies run for this result (usually one family), stated relative to their named base plan.
        seen: set[str] = set()
        for r in runs:
            plan = plans.get(r.plan_id)
            if (r.code_origin != "template" or ((r.plan_snapshot or {}).get("target") or {}).get("id") != t["id"]
                    or plan is None or plan.status not in {"approved", "superseded"}):
                continue
            v = variant_summary(db, plan)
            if v["base_id"] in seen or len(v["rows"]) < 2:
                continue
            seen.add(v["base_id"])
            base_choice = {d["id"]: next((o["label"] for o in d["options"] if o["value"] == d["choice"]), d["choice"])
                           for d in v["decisions"]}
            items = [{"text": f"{e['short']} (base plan: {base_choice.get(e['id'], '?')}) {EFFECT_WORDS[e['effect']]}."}
                     for e in v["sensitivity"] if e["effect"] != "untested"]
            if v.get("best"):
                b = v["best"]
                items.append({"text": f"{b['n_combinations']} combination{'s' if b['n_combinations'] != 1 else ''} of choices "
                                      f"matched the most printed values ({b['n_matched']} of {b['n_checked']})."})
            if items:
                blocks.append({"type": "list", "items": items,
                               "title": f"Sensitivity to researcher decisions: {len(v['rows'])} combinations run from the "
                                        f"base plan “{v['base_title']}” (plan {v['base_id']})"})

    n = len(targets)
    parts = [f"{counts['matched']} of {n} detected result{'s' if n != 1 else ''} reproduced within tolerance"]
    for key, words in (("partial", "partly matched"), ("not_matched", "did not match"),
                       ("could_not_check", "could not be checked"), ("in_progress", "in progress"),
                       ("not_attempted", "not attempted")):
        if counts[key]:
            parts.append(f"{counts[key]} {words}")
    headline = "; ".join(parts) + "."
    if not targets:
        headline = "No tables or figures were detected in the paper's text, so no result could be reproduced automatically."
    sections: list[dict] = [{"id": "summary", "title": "Summary", "blocks": [
        {"type": "paragraph", "text": headline},
        {"type": "callout", "tone": "neutral", "text": "A result counts as reproduced only when one of your own approved "
                                                       "plans matched it. Runs created to test other researcher decisions "
                                                       "are reported separately. Claims made in the text, and results not "
                                                       "detected as tables or figures, were not checked."}]}]
    if wt:
        sections.append({"id": "study", "title": "What the study did", "intro": "From the source-linked walkthrough. "
                         "Each statement is labelled with where it comes from.", "blocks": [
            {"type": "facts", "items": [{"label": g["label"], "value": g.get("text") or "Not found in the paper",
                                         "evidence": g.get("evidence") if g.get("text") else "missing"}
                                        for g in wt.data.get("at_a_glance", [])]}]})
        unclear = next((t for t in wt.data.get("topics", []) if t["key"] == "unclear"), None)
        if unclear and unclear["items"]:
            sections.append({"id": "unclear", "title": "Details the paper leaves unclear", "blocks": [
                {"type": "list", "items": [{"text": i["text"], "evidence": "supplement" if i.get("resolution") else i.get("evidence"),
                                            "meta": ("Resolved by supplementary material: " + i["resolution"]["text"])
                                            if i.get("resolution") else ""}
                                           for i in unclear["items"]]}]})
    if targets:
        sections.append({"id": "results", "title": "Results checked against the paper", "blocks": blocks})
    commit_sec = _commitments_section(db, project)
    if commit_sec:
        sections.append(commit_sec)
    from .extensions import extensions_of

    exts = extensions_of(db, project.id)
    if exts:
        sections.append({"id": "extensions", "title": "Extensions (not part of the reproduction)", "blocks": [
            {"type": "paragraph", "text": "Analyses that start from a reproduced result and go beyond the paper, in "
                                          "their own dataset projects. They do not count toward the verdicts above."},
            {"type": "list", "items": [{"text": f"{e['title']} (from run {e['run_id']} of {e['target_label']})",
                                        "meta": f"created {str(e['created_at'])[:16].replace('T', ' ')} UTC"}
                                       for e in exts]}]})
    notes = _notes_section(db, project)
    if notes:
        sections.append(notes)
    env = _environment(shown_runs[0] if shown_runs else None)
    sections.append({"id": "rerun", "title": "Reproducing these runs", "blocks": [
        {"type": "paragraph", "text": "Every run keeps its approved plan, exact code, inputs with SHA-256 checksums, "
                                      "environment and logs. Export a run (Everything .zip): its run_summary.md "
                                      "says how to run it again."}] + ([env] if env else [])})
    return _wrap(project, doc.data.get("title") or "", headline, sections)


def _lineage_root(plan: Plan, plans: dict[str, Plan]) -> str:
    seen = set()
    while plan.parent_id and plan.parent_id in plans and plan.id not in seen:
        seen.add(plan.id)
        plan = plans[plan.parent_id]
    return plan.id


def dataset_report(db: Session, project: Project) -> dict:
    from .datasets.overrides import column_overrides, effective_profile, override_notes

    prof = current_profile(db, project.id)
    if prof is None:
        status = _processing_note(project, "dataset") or "No dataset has been profiled yet. Upload a data file to begin."
        sections = [{"id": "summary", "title": "Summary", "blocks": [{"type": "callout", "tone": "warn", "text": status}]}]
        notes = _notes_section(db, project)
        return _wrap(project, "", status, sections + ([notes] if notes else []))
    profile = effective_profile(prof.data, column_overrides(project), override_notes(project))
    plans = {p.id: p for p in db.scalars(select(Plan).where(Plan.project_id == project.id))}
    runs = list(db.scalars(select(Run).where(Run.project_id == project.id).order_by(Run.created_at.desc())))
    assessments = list(db.scalars(select(Artifact).where(Artifact.project_id == project.id, Artifact.kind == "assessment")
                                  .order_by(Artifact.version.desc())))
    # One entry per plan lineage (a plan and its edited versions): the newest successful run, earlier versions noted.
    lineages: dict[str, list[Run]] = {}
    for r in runs:
        # Sweep variants are reported beside their primary result, never as a result of their own.
        if r.status == "succeeded" and r.plan_id in plans and not (plans[r.plan_id].data or {}).get("variant_of"):
            lineages.setdefault(_lineage_root(plans[r.plan_id], plans), []).append(r)
    shown = [rs[0] for rs in lineages.values()]
    shown.sort(key=lambda r: r.created_at, reverse=True)
    file_name = profile.get("file_name", "")
    o = profile["overview"]
    data = latest_file(db, project.id, "data")

    def _data_of(r: Run) -> dict:
        return next((i for i in r.inputs or [] if i.get("role") == "data"), {})
    older = [r for r in shown if data and _data_of(r).get("sha256") not in (None, data.sha256)]
    if not older:
        headline = (f"{len(shown)} analys{'es' if len(shown) != 1 else 'is'} of {file_name} "
                    f"({o['n_rows']:,} rows, {o['n_columns']} columns).")
    else:
        used = sorted({f"{_data_of(r).get('path', '').removeprefix('inputs/')} (version {_data_of(r).get('version')})"
                       for r in older})
        headline = (f"{len(shown)} analys{'es' if len(shown) != 1 else 'is'}: {len(older)} of an earlier data file "
                    f"({', '.join(used)}), {len(shown) - len(older)} of the current one, {file_name} "
                    f"({o['n_rows']:,} rows, {o['n_columns']} columns).")
    note = _processing_note(project, "dataset")
    ext = (project.state or {}).get("extension_of") or {}
    ext_blocks: list[dict] = []
    if ext:
        verdict = {"matched": "matched", "partial": "partly matched"}.get(ext.get("verdict"), ext.get("verdict"))
        ext_blocks = [{"type": "callout", "tone": "warn", "text": (
            f"An extension of the reproduction of {ext.get('target_label')} in “{ext.get('paper_title')}” (run "
            f"{ext.get('run_id')}, {verdict}"
            + (f": {ext.get('n_matched')} of {ext.get('n_checked')} printed values" if ext.get("n_checked") else "")
            + "). Its results go beyond the paper and are not part of the reproduction.")}]
        if ext.get("differences"):
            ext_blocks.append({"type": "list", "title": "How the extension's starting plan differs from the reproduced one",
                               "items": [{"text": d} for d in ext["differences"]]})
    sections: list[dict] = [{"id": "summary", "title": "Summary", "blocks": ext_blocks + [
        {"type": "paragraph", "text": headline}] + ([{"type": "callout", "tone": "warn", "text": note}] if note else []) + [
        {"type": "callout", "tone": "neutral", "text": "Results describe associations in this dataset. None of them "
                                                       "establishes cause and effect."}]}]
    st = o.get("structure", {})
    facts = [{"label": "File", "value": file_name + (f" · version {data.version} · sha256 {data.sha256[:12]}…" if data else "")},
             {"label": "Rows", "value": f"{o['n_rows']:,} ({o['n_complete_rows']:,} complete)"},
             {"label": "Columns", "value": ", ".join(f"{v} {k}" for k, v in o.get("kinds", {}).items())},
             {"label": "Structure", "value": f"Panel ({st.get('unit_column')} × {st.get('time_column')})" if st.get("type") == "panel" else "Cross-section"},
             {"label": "Duplicate rows", "value": f"{o['n_duplicate_rows']:,}"}]
    data_blocks: list[dict] = [{"type": "facts", "items": facts}]
    corrected = [c for c in profile["columns"] if c.get("kind_source") == "user" and not c.get("kind_note")]
    by_app = [c for c in profile["columns"] if c.get("kind_source") == "user" and c.get("kind_note")]
    if corrected:
        data_blocks.append({"type": "list", "title": "Column types you corrected", "items": [
            {"text": f"{c['name']}: {c['kind_inferred']} → {c['kind']}", "evidence": "user"} for c in corrected]})
    if by_app:
        data_blocks.append({"type": "list", "title": "Column types the app set", "items": [
            {"text": f"{c['name']}: {c['kind_inferred']} → {c['kind']}. {c['kind_note']}", "evidence": "inferred"}
            for c in by_app]})
    from .datasets.repairs import repair_state

    repairs = repair_state(project, profile)
    if repairs["items"]:
        word = {"approved": "approved", "declined": "declined", "proposed": "proposed, not decided"}
        data_blocks.append({"type": "list", "title": f"Data repairs (repair set {repairs['version']})", "items": [
            {"text": f"{i['label']}: {word[i['status']]}" + ("" if i["applied"] else " (not applied)"),
             "evidence": "user" if i["status"] != "proposed" else "inferred"} for i in repairs["items"]]})
    sections.append({"id": "data", "title": "The data", "blocks": data_blocks})
    if profile.get("warnings"):
        sev = {"critical": "Important", "warning": "Warning", "info": "Note"}
        sections.append({"id": "quality", "title": "Data-quality findings", "blocks": [
            {"type": "list", "items": [{"text": f"{sev.get(w['severity'], w['severity'])}: {w['message']}",
                                        "meta": " ".join(x for x in (w.get("why"), w.get("suggestion")) if x)}
                                       for w in profile["warnings"]]}]})
    res: list[dict] = []
    for r in shown:
        snap = r.plan_snapshot or {}
        it = r.interpretation or {}
        asked = snap.get("question") or r.title
        reframed = snap.get("reframed_question")
        res.append({"type": "heading", "text": reframed or asked})
        earlier = [x for x in lineages[_lineage_root(plans[r.plan_id], plans)][1:]]
        d_in = _data_of(r)
        from .datasets.questions import METHODS

        facts = [{"label": "Method", "value": _method_text(r, snap, METHODS, profile)},
                 {"label": "Run", "value": f"{r.id} · {_when(r.created_at)} · plan v{_plan_v(r)}"},
                 {"label": "Data", "value": (f"{d_in.get('path', '').removeprefix('inputs/')} · version {d_in.get('version')}"
                                             f" · sha256 {str(d_in.get('sha256', ''))[:12]}…"
                                             + (" (an earlier data file than the current one)" if r in older else ""))
                  if d_in else "—"},
                 {"label": "Result type", "value": {"associational": "Association, not a causal effect", "predictive": "Predictive",
                                                    "exploratory": "Exploratory", "descriptive": "Descriptive"}.get(it.get("result_type") or "", it.get("result_type") or "—")}]
        if reframed:
            facts.insert(0, {"label": "Asked as", "value": asked})
        if earlier:
            facts.append({"label": "Earlier versions", "value": "; ".join(f"plan v{_plan_v(x)} (run {x.id})" for x in earlier[:5])
                          + " — replaced by the version shown"})
        if _crosscheck_fact(r):
            facts.append(_crosscheck_fact(r))
        res.append({"type": "facts", "items": facts})
        from .datasets.sweep import summary as sweep_summary

        sw = sweep_summary(db, plans[r.plan_id], profile)
        done = [v for v in sw["variants"] if v["run"] and v["run"]["status"] == "succeeded"]
        if done:
            names = list(sw["primary"]["values"])[:3]

            def fmt(vals: dict) -> str:
                return "; ".join(f"{k}: {_minus(_fmt(vals[k]['value'], 4))}" + (
                    (" (p < 0.001)" if vals[k]["p"] < 0.001 else f" (p = {vals[k]['p']:.3f})")
                    if vals[k].get("p") is not None else "")
                                 for k in names if k in vals) or "—"
            def n_fmt(n) -> str:
                return f"{n:,}" if isinstance(n, int) else _fmt(n)
            rows = [["Primary (as planned)", "", n_fmt(sw["primary"]["n_used"]), fmt(sw["primary"]["values"]), ""]]
            all_unchanged = bool(done) and all(v.get("unchanged") for v in done)
            for v in done:
                held = [x for x in v["holds"].values() if x is not None]
                chs = [(k, c) for k, c in (v.get("change") or {}).items() if c]
                # The largest change, named, in words: "sign reversed" across zero, a relative change for fit
                # statistics, otherwise the change in magnitude (−0.190 → −0.173 is 9% weaker). An SE-only variant says so.
                key, ch = max(chs, key=lambda kc: abs(kc[1].get("relative") or 0), default=(None, None))
                a = (sw["primary"]["values"].get(key) or {}).get("value") if key else None
                b = (v["values"].get(key) or {}).get("value") if key else None
                words = None
                if a not in (None, 0) and b is not None:
                    fit = bool(re.search(r"R²|accuracy|AUC|R2\b", key or "", re.I))
                    if a * b < 0 and not fit:  # (a fit statistic below 0 is worse, not reversed)
                        words = "sign reversed"
                    else:
                        r_ = (b - a) / abs(a) if fit else (abs(b) - abs(a)) / abs(a)
                        pct = round(r_ * 100)
                        words = f"{'relative change' if fit else 'magnitude'} " + ("0%" if pct == 0 else
                                                                                   f"{'+' if pct > 0 else '−'}{abs(pct)}%")
                if v.get("unchanged"):  # (said once, above the table, when every variant changed nothing)
                    change = "changed nothing" if all_unchanged else ("changed nothing: the same rows, estimates and "
                                                                      "p-values, so it says nothing about robustness")
                elif chs and all(c["diff"] == 0 for _, c in chs):
                    change = "estimates unchanged (only the standard errors differ)"
                else:
                    change = ((f"{key}: " if len(chs) > 1 else "") + f"change {_minus(_fmt(ch['diff'], 3))}"
                              + (f" ({words})" if words else "")) if ch else ""
                if ch and ch.get("relative") is not None and abs(ch["relative"]) >= 0.5 and not v.get("unchanged"):
                    change += " — a large change"
                rows.append([f"{v['choice']['label']}: {v['choice']['variant']} (run {v['run']['id']})",
                             v["choice"]["primary"], n_fmt(v["n_used"]), fmt(v["values"]),
                             (("yes" if all(held) else f"no ({sum(1 for x in held if not x)} of {len(held)})")
                              if held else "not judged") + (f"; {change}" if change else "")])
            if all_unchanged:
                res.append({"type": "paragraph", "text": "No variant of the robustness sweep changed the data or the "
                                                        "result, so the sweep says nothing about how robust it is."})
            res.append({"type": "table", "title": "Robustness sweep (exploratory: variants of choices the plan settled)",
                        "columns": ["Analysis", "As planned", "Rows used", "Result", "Same conclusion"],
                        "rows": rows, "note": sw["rule"] + " The variants were not planned; they show how much the "
                                                           "result depends on these choices."})
        pinned = (snap.get("preprocessing") or {}).get("repairs")
        if pinned is not None:
            from .datasets.repairs import applied_items

            # What the run's plan actually applied (after any edit to it), not what the dataset proposed.
            word = {"approved": " (approved)", "proposed": " (proposed)", "declined": " (declined for the dataset, "
                    "applied in this plan)", "plan": ""}
            used_repairs = [i["label"] + word.get(i["status"], "") for i in applied_items(snap.get("preprocessing") or {})]
            facts.append({"label": "Data repairs", "value": f"repair set {pinned.get('version')}: "
                          + ("; ".join(used_repairs) if used_repairs else "none applied")})
        if snap.get("causal_language") and not reframed:
            res.append({"type": "callout", "tone": "warn", "text": "This question asks about cause and effect. The result "
                                                                   "below only describes associations in the data."})
        if it.get("headline"):
            res.append({"type": "paragraph", "text": it["headline"]})
        if it.get("findings"):
            res.append({"type": "list", "items": [{"text": f} for f in it["findings"]]})
        if it.get("not_shown"):
            res.append({"type": "callout", "tone": "neutral", "text": "What this does not show: " + " ".join(it["not_shown"])})
        if it.get("caveats"):
            res.append({"type": "list", "title": "Caveats", "items": [{"text": c} for c in it["caveats"]]})
        tables = (r.outputs or {}).get("tables") or []
        if tables:
            res.append(_table_block(tables[0], tables[0].get("title") or "Main result table", max_rows=15))
        metrics = (r.outputs or {}).get("metrics") or []
        if metrics:
            res.append({"type": "table", "title": "Measures", "columns": ["Measure", "Value"],
                        "rows": [[m["name"], _fmt(m.get("value"), 4)] for m in metrics[:12]]})
    sections.append({"id": "results", "title": "Questions and results", "blocks": res or [
        {"type": "paragraph", "text": "No analysis has been run yet."}]})
    unanswered = [a.data for a in assessments if a.data.get("answerable") == "no"]
    if unanswered:
        sections.append({"id": "unanswered", "title": "Questions this data could not answer", "blocks": [
            {"type": "list", "items": [{"text": f"“{a['question']}”", "meta": " ".join(x["text"] for x in a.get("reasons", [])[:2])}
                                       for a in unanswered[:10]]}]})
    commit_sec = _commitments_section(db, project)
    if commit_sec:
        sections.append(commit_sec)
    notes = _notes_section(db, project)
    if notes:
        sections.append(notes)
    env = _environment(shown[0] if shown else None)
    sections.append({"id": "rerun", "title": "Reproducing these analyses", "blocks": [
        {"type": "paragraph", "text": "Every run keeps its approved plan, exact code, the data file's SHA-256, the "
                                      "environment and logs. Export a run (Everything .zip) and run python analysis.py "
                                      "with the data in the inputs folder. The uploaded file is never modified."}] + ([env] if env else [])})
    return _wrap(project, file_name, headline, sections)


def _method_text(r: Run, snap: dict, methods: dict, profile: dict | None = None) -> str:
    """The method as run: which regression estimator, and how its standard errors were computed."""
    label = (methods.get(snap.get("method")) or {}).get("label") or r.title.split(":")[0]
    if snap.get("method") != "regression":
        return label
    vals = (r.outputs or {}).get("values") or {}
    model = vals.get("model")
    cluster = (snap.get("options") or {}).get("cluster")
    se = f"standard errors clustered by {cluster}" if cluster else "robust (HC1) standard errors"
    if model == "logit":
        return f"Logistic regression, {se}"
    if model == "ols":
        y = (snap.get("variables") or {}).get("outcome")
        col = next((c for c in (profile or {}).get("columns", []) if c["name"] == y), {})
        # OLS on a 0/1 outcome, as the run itself recorded it (older runs: the profile's two values)
        lpm = bool(vals["outcome_01"]) if "outcome_01" in vals else col.get("n_unique") == 2
        return f"OLS regression{' (a linear probability model)' if lpm else ''}, {se}"
    return label


def _wrap(project: Project, subtitle: str, headline: str, sections: list[dict]) -> dict:
    title = project.title.replace("SAMPLE · ", "") if project.is_sample else project.title
    return {"kind": project.kind, "project_id": project.id, "title": title, "subtitle": subtitle,
            "is_extension": bool((project.state or {}).get("extension_of")),
            "description": project.description, "headline": headline, "is_sample": project.is_sample,
            "generated_at": iso(utcnow()), "app": settings.app_name, "sections": sections}


def build_report(db: Session, project: Project) -> dict:
    return paper_report(db, project) if project.kind == "paper" else dataset_report(db, project)


# ---- Markdown ---------------------------------------------------------------------------------------------------

_SPECIAL = re.compile(r"([\\`*_\[\]<>#|~])")
_LINE_START = re.compile(r"^(\s*)(?:([-+])|(\d+)([.)]))(\s)")


def _no_list(line: str) -> str:
    """Escape a leading list marker: "- x" -> "\\- x", "1. x" -> "1\\. x" (CommonMark escapes)."""
    return _LINE_START.sub(lambda m: m.group(1) + ("\\" + m.group(2) if m.group(2) else m.group(3) + "\\" + m.group(4))
                           + m.group(5), line)


def md(text, multiline: bool = False, indent: str = "") -> str:
    """Researcher and paper text as literal Markdown: no accidental emphasis, headings, lists or HTML."""
    lines = str(text).split("\n") if multiline else [str(text).replace("\n", " ")]
    out = [_no_list(_SPECIAL.sub(r"\\\1", ln)) for ln in lines]
    return ("  \n" + indent).join(out)


def report_markdown(rep: dict) -> str:
    L = [f"# {md(rep['title'])}", ""]
    if rep.get("subtitle") and rep["subtitle"] != rep["title"]:
        L += [f"_{md(rep['subtitle'])}_", ""]
    if rep.get("description"):
        L += [md(rep["description"], multiline=True), ""]
    L += [f"Project report generated by {md(rep['app'])} on {rep['generated_at'][:16].replace('T', ' ')} UTC.", ""]
    if rep.get("is_sample"):
        L += ["> **Sample project.** It uses simulated data" + (" and a fictional paper" if rep["kind"] == "paper"
                                                                  or rep.get("is_extension") else "")
              + ". The computations are real; the results are not research findings.", ""]
    for s in rep["sections"]:
        L += [f"## {md(s['title'])}", ""]
        if s.get("intro"):
            L += [f"_{md(s['intro'])}_", ""]
        for b in s["blocks"]:
            t = b["type"]
            if t == "heading":
                L += [f"### {md(b['text'])}", ""]
            elif t == "paragraph":
                L += [md(b["text"]), ""]
            elif t == "callout":
                L += [f"> {md(b['text'])}", ""]
            elif t == "facts":
                L += [f"- **{md(i['label'])}:** {md(i['value'])}"
                      + (f" _({EVIDENCE.get(i['evidence'], i['evidence'])})_" if i.get("evidence") else "") for i in b["items"]] + [""]
            elif t == "list":
                if b.get("title"):
                    L += [f"**{md(b['title'])}**", ""]
                for i in b["items"]:
                    ev = f" _({EVIDENCE.get(i['evidence'], i['evidence'])})_" if i.get("evidence") else ""
                    head = f"- {md(i['meta'])}  \n  " if i.get("meta") and i.get("multiline") else "- "
                    tail = f"  \n  {md(i['meta'])}" if i.get("meta") and not i.get("multiline") else ""
                    L.append(head + md(i["text"], multiline=bool(i.get("multiline")), indent="  ") + ev + tail)
                L.append("")
            elif t == "table":
                if b.get("title"):
                    L += [f"**{md(b['title'])}**", ""]
                L += ["| " + " | ".join(md(c) for c in b["columns"]) + " |", "|" + "---|" * len(b["columns"])]
                L += ["| " + " | ".join(md(c) for c in row) + " |" for row in b["rows"]]
                L += [""] + ([f"_{md(b['note'])}_", ""] if b.get("note") else [])
    return "\n".join(L)
