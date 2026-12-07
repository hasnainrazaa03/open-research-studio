"""Project report: one document that hands a project off (to a supervisor, a class, a lab notebook).

Built only from what the project recorded (walkthrough, guide, plans, runs, comparisons, notes), as generic
sections and blocks, so the in-app printable page and the Markdown download say exactly the same thing. It never
claims more than the runs checked: coverage is per result, unchecked results are listed, and samples say so.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Artifact, Note, Plan, Project, Run, iso, utcnow
from .common import latest_artifact, latest_file

EVIDENCE = {"stated": "stated in the paper", "supplement": "from supplementary material", "inferred": "inferred",
            "missing": "missing or unclear", "user": "your decision", "background": "background"}
VERDICT = {"matched": "Matched", "partial": "Partially matched", "not_matched": "Did not match",
           "could_not_check": "Could not be checked"}
STATUS = {"match": "match", "mismatch": "mismatch", "not_checked": "not checked"}


def _fmt(v, digits: int = 5) -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.{digits}g}"
    return str(v)


def _when(dt) -> str:
    return iso(dt)[:16].replace("T", " ") + " UTC" if dt else ""


def _notes_section(db: Session, project: Project) -> dict | None:
    notes = list(db.scalars(select(Note).where(Note.project_id == project.id).order_by(Note.created_at)))
    if not notes:
        return None
    return {"id": "notes", "title": "Your notes", "intro": "Written by the researcher; not generated or checked by the app.",
            "blocks": [{"type": "list", "items": [
                {"text": n.body, "meta": _when(n.created_at) + (f" · about {n.ref_kind} “{n.ref_label}”" if n.ref_kind else "")}
                for n in notes]}]}


def _environment(run: Run | None) -> dict | None:
    if run is None or not run.environment:
        return None
    env = run.environment
    pk = env.get("packages") or {}
    return {"type": "facts", "items": [{"label": "Python", "value": f"{env.get('python', '')} on {env.get('platform', '')}"},
                                       {"label": "Packages", "value": ", ".join(f"{k} {v}" for k, v in pk.items())}]}


def _latest_finished(runs: list[Run]) -> Run | None:
    return next((r for r in runs if r.status not in {"queued", "running"}), None)


def paper_report(db: Session, project: Project) -> dict:
    from .variants import summary as variant_summary

    doc = latest_artifact(db, project.id, "paper_document")
    wt = latest_artifact(db, project.id, "paper_walkthrough")
    tg = latest_artifact(db, project.id, "paper_targets")
    targets = (tg.data if tg else {}).get("targets", [])
    plans = {p.id: p for p in db.scalars(select(Plan).where(Plan.project_id == project.id))}
    runs = list(db.scalars(select(Run).where(Run.project_id == project.id, Run.kind == "reproduction",
                                             Run.code_origin == "template").order_by(Run.created_at.desc())))
    by_target: dict[str, list[Run]] = {}
    for r in runs:
        tid = ((r.plan_snapshot or {}).get("target") or {}).get("id")
        if tid:
            by_target.setdefault(tid, []).append(r)

    sections: list[dict] = []
    counts = {"matched": 0, "partial": 0, "not_matched": 0, "could_not_check": 0, "not_attempted": 0}
    result_blocks: list[dict] = []
    last_run = None
    for t in targets:
        tr = by_target.get(t["id"], [])
        finished = [r for r in tr if r.status not in {"queued", "running"}]
        # The result's primary run is the latest one that is not a sensitivity variant: the report shows the
        # researcher's own latest attempt, and says how many runs and variants were tried, so a match found by
        # trying options is never presented as the only attempt.
        run = next((r for r in finished if not (r.plan_snapshot or {}).get("variant_of")), None) or _latest_finished(tr)
        result_blocks.append({"type": "heading", "text": f"{t['label']}: {t.get('title', '')}".strip()})
        if run is None:
            counts["not_attempted"] += 1
            result_blocks.append({"type": "paragraph", "text": "Not attempted yet." + ("" if t.get("supported") else
                                                                                     " " + (t.get("support_note") or ""))})
            continue
        last_run = last_run or run
        cmp = run.comparison or {}
        verdict = cmp.get("verdict") or "could_not_check"
        counts[verdict] = counts.get(verdict, 0) + 1
        snap = run.plan_snapshot or {}
        decisions = snap.get("sample", {}).get("decisions", [])
        facts = [{"label": "Verdict", "value": VERDICT.get(verdict, verdict), "tone": verdict},
                 {"label": "Latest run", "value": f"{run.id} · {_when(run.created_at)} · plan v{(snap.get('_plan') or {}).get('version', '?')}"},
                 {"label": "Ran in", "value": (run.sandbox or {}).get("label") or "—"}]
        if len(finished) > 1:
            n_var = sum(1 for r in finished if (r.plan_snapshot or {}).get("variant_of"))
            facts.append({"label": "Runs of this result", "value": f"{len(finished)}" + (f" ({n_var} sensitivity variants)" if n_var else "")})
            best = max(finished, key=lambda r: ((r.comparison or {}).get("n_matched") or 0, r.created_at))
            bm, pm = (best.comparison or {}).get("n_matched") or 0, cmp.get("n_matched") or 0
            if best.id != run.id and bm > pm:
                facts.append({"label": "Most values matched", "value": f"{bm} of {(best.comparison or {}).get('n_checked')} "
                                                                       f"in run {best.id} (“{best.title}”)"})
        result_blocks.append({"type": "facts", "items": facts})
        if cmp.get("summary"):
            result_blocks.append({"type": "paragraph", "text": cmp["summary"]})
        if decisions:
            result_blocks.append({"type": "list", "title": "Researcher decisions in this run", "items": [
                {"text": f"{d.get('question', d.get('id'))} → "
                         f"{next((o['label'] for o in d.get('options', []) if o['value'] == d.get('choice')), d.get('choice'))}",
                 "evidence": "user" if d.get("variant_choice") else d.get("evidence")} for d in decisions]})
        rows = cmp.get("rows") or []
        if rows:
            result_blocks.append({"type": "table", "columns": ["Value", "Paper", "Reproduced", "Difference", "Tolerance", "Status"],
                                  "rows": [[r.get("label"), _fmt(r.get("reported_raw", r.get("reported"))), _fmt(r.get("computed")),
                                            _fmt(r.get("difference"), 3), (r.get("tolerance") or {}).get("label", ""),
                                            STATUS.get(r.get("status"), r.get("status")) + (" ✓ checked" if r.get("verified") else "")]
                                           for r in rows],
                                  "note": cmp.get("provenance") or ""})
        # Sensitivity studies: every family of decision variants run for this result (usually one).
        seen_bases: set[str] = set()
        for r in finished:
            plan = plans.get(r.plan_id)
            if plan is None or plan.status != "approved":
                continue
            v = variant_summary(db, plan)
            if v["base_id"] in seen_bases or len(v["rows"]) < 2:
                continue
            seen_bases.add(v["base_id"])
            effects = [e for e in v["sensitivity"] if e["effect"] != "untested"]
            words = {"no_change": "makes no difference to the computed values",
                     "within_rounding": "moves the values slightly; they still round to the printed numbers",
                     "worse": "matters: other options match fewer printed values",
                     "better": "matters: another option matches more printed values",
                     "mixed": "matters: some options match more printed values, others fewer",
                     "changes_unchecked": "changes the computed values (nothing compared)"}
            items = [{"text": f"{e['short']} {words[e['effect']]}."} for e in effects]
            if v.get("best"):
                b = v["best"]
                items.append({"text": f"{b['n_combinations']} combination{'s' if b['n_combinations'] != 1 else ''} of "
                                      f"choices matched the most printed values ({b['n_matched']} of {b['n_checked']})."})
            if items:
                result_blocks.append({"type": "list", "items": items,
                                      "title": f"Sensitivity to researcher decisions ({len(v['rows'])} combinations run, "
                                               f"based on plan “{v['base_title']}”)"})

    n = len(targets)
    headline = (f"{counts['matched']} of {n} detected result{'s' if n != 1 else ''} reproduced within tolerance"
                + (f"; {counts['partial']} partly matched" if counts["partial"] else "")
                + (f"; {counts['not_matched']} did not match" if counts["not_matched"] else "")
                + (f"; {counts['could_not_check']} could not be checked" if counts["could_not_check"] else "")
                + (f"; {counts['not_attempted']} not attempted" if counts["not_attempted"] else "") + ".")
    sections.append({"id": "summary", "title": "Summary", "blocks": [
        {"type": "paragraph", "text": headline},
        {"type": "callout", "tone": "neutral", "text": "Only results listed below as matched count as reproduced. "
                                                       "Claims made in the text, and results not detected as tables or "
                                                       "figures, were not checked."}]})
    if wt:
        sections.append({"id": "study", "title": "What the study did", "intro": "From the source-linked walkthrough. "
                         "Each statement is labelled with where it comes from.", "blocks": [
            {"type": "facts", "items": [{"label": g["label"], "value": g.get("text") or "Not found in the paper",
                                         "evidence": g.get("evidence") if g.get("text") else "missing"}
                                        for g in wt.data.get("at_a_glance", [])]}]})
        unclear = next((t for t in wt.data.get("topics", []) if t["key"] == "unclear"), None)
        if unclear and unclear["items"]:
            sections.append({"id": "unclear", "title": "Details the paper leaves unclear", "blocks": [
                {"type": "list", "items": [{"text": i["text"], "evidence": i.get("evidence"),
                                            "meta": (i.get("resolution") or {}).get("text", "") and
                                            "Resolved by supplementary material: " + i["resolution"]["text"]}
                                           for i in unclear["items"]]}]})
    sections.append({"id": "results", "title": "Results checked against the paper", "blocks": result_blocks or [
        {"type": "paragraph", "text": "No tables or figures were detected in the PDF text."}]})
    notes = _notes_section(db, project)
    if notes:
        sections.append(notes)
    env = _environment(last_run)
    sections.append({"id": "rerun", "title": "Reproducing these runs", "blocks": [
        {"type": "paragraph", "text": "Every run keeps its approved plan, exact code, inputs with SHA-256 checksums, "
                                      "environment and logs. Export a run (Everything .zip) and run "
                                      "`python reproduction.py` with the data in ./inputs/."}] + ([env] if env else [])})
    subtitle = (doc.data.get("title") if doc else "") or ""
    return _wrap(project, subtitle, headline, sections)


def dataset_report(db: Session, project: Project) -> dict:
    from .datasets.overrides import column_overrides, effective_profile

    prof = latest_artifact(db, project.id, "data_profile")
    profile = effective_profile(prof.data, column_overrides(project)) if prof else None
    plans = {p.id: p for p in db.scalars(select(Plan).where(Plan.project_id == project.id))}
    runs = list(db.scalars(select(Run).where(Run.project_id == project.id).order_by(Run.created_at.desc())))
    assessments = list(db.scalars(select(Artifact).where(Artifact.project_id == project.id, Artifact.kind == "assessment")
                                  .order_by(Artifact.version.desc())))
    sections: list[dict] = []
    done = [r for r in runs if r.status == "succeeded"]
    seen_plans: set[str] = set()
    latest_per_plan = []
    for r in done:  # the latest successful run of each plan version
        if r.plan_id not in seen_plans:
            seen_plans.add(r.plan_id)
            latest_per_plan.append(r)
    file_name = (profile or {}).get("file_name", "")
    if profile:
        o = profile["overview"]
        headline = (f"{len(latest_per_plan)} analys{'es' if len(latest_per_plan) != 1 else 'is'} of {file_name} "
                    f"({o['n_rows']:,} rows, {o['n_columns']} columns).")
    else:
        headline = "The dataset has not been profiled yet."
    sections.append({"id": "summary", "title": "Summary", "blocks": [
        {"type": "paragraph", "text": headline},
        {"type": "callout", "tone": "neutral", "text": "Results describe associations in this dataset. None of them "
                                                       "establishes cause and effect."}]})
    if profile:
        o = profile["overview"]
        st = o.get("structure", {})
        data = latest_file(db, project.id, "data")
        facts = [{"label": "File", "value": f"{file_name}" + (f" · version {data.version} · sha256 {data.sha256[:12]}…" if data else "")},
                 {"label": "Rows", "value": f"{o['n_rows']:,} ({o['n_complete_rows']:,} complete)"},
                 {"label": "Columns", "value": ", ".join(f"{v} {k}" for k, v in o.get("kinds", {}).items())},
                 {"label": "Structure", "value": "Panel (" + f"{st.get('unit_column')} × {st.get('time_column')})" if st.get("type") == "panel" else "Cross-section"},
                 {"label": "Duplicate rows", "value": f"{o['n_duplicate_rows']:,}"}]
        corrected = [c for c in profile["columns"] if c.get("kind_source") == "user"]
        blocks = [{"type": "facts", "items": facts}]
        if corrected:
            blocks.append({"type": "list", "title": "Column types you corrected", "items": [
                {"text": f"{c['name']}: {c['kind_inferred']} → {c['kind']}", "evidence": "user"} for c in corrected]})
        sections.append({"id": "data", "title": "The data", "blocks": blocks})
        if profile.get("warnings"):
            sev = {"critical": "Important", "warning": "Warning", "info": "Note"}
            sections.append({"id": "quality", "title": "Data-quality findings", "blocks": [
                {"type": "list", "items": [{"text": f"{sev.get(w['severity'], w['severity'])}: {w['message']}",
                                            "meta": " ".join(x for x in (w.get("why"), w.get("suggestion")) if x)}
                                           for w in profile["warnings"]]}]})
    res_blocks: list[dict] = []
    for r in latest_per_plan:
        snap = r.plan_snapshot or {}
        it = r.interpretation or {}
        res_blocks.append({"type": "heading", "text": snap.get("question") or r.title})
        res_blocks.append({"type": "facts", "items": [
            {"label": "Method", "value": r.title.split(":")[0]},
            {"label": "Run", "value": f"{r.id} · {_when(r.created_at)} · plan v{(snap.get('_plan') or {}).get('version', '?')}"},
            {"label": "Result type", "value": {"associational": "Association, not a causal effect", "predictive": "Predictive",
                                               "exploratory": "Exploratory", "descriptive": "Descriptive"}.get(it.get("result_type") or "", it.get("result_type") or "—")}]})
        if snap.get("reframed_question"):
            res_blocks.append({"type": "callout", "tone": "warn", "text": f"Reframed as an associational question: {snap['reframed_question']}"})
        if it.get("headline"):
            res_blocks.append({"type": "paragraph", "text": it["headline"]})
        if it.get("findings"):
            res_blocks.append({"type": "list", "items": [{"text": f} for f in it["findings"]]})
        if it.get("not_shown"):
            res_blocks.append({"type": "callout", "tone": "neutral", "text": "What this does not show: " + " ".join(it["not_shown"])})
        if it.get("caveats"):
            res_blocks.append({"type": "list", "title": "Caveats", "items": [{"text": c} for c in it["caveats"]]})
        metrics = (r.outputs or {}).get("metrics") or []
        if metrics:
            res_blocks.append({"type": "table", "columns": ["Measure", "Value"],
                               "rows": [[m["name"], _fmt(m.get("value"), 4)] for m in metrics[:12]]})
    sections.append({"id": "results", "title": "Questions and results", "blocks": res_blocks or [
        {"type": "paragraph", "text": "No analysis has been run yet."}]})
    unanswered = [a.data for a in assessments if a.data.get("answerable") == "no"]
    if unanswered:
        sections.append({"id": "unanswered", "title": "Questions this data could not answer", "blocks": [
            {"type": "list", "items": [{"text": f"“{a['question']}”", "meta": " ".join(x["text"] for x in a.get("reasons", [])[:2])}
                                       for a in unanswered[:10]]}]})
    notes = _notes_section(db, project)
    if notes:
        sections.append(notes)
    env = _environment(done[0] if done else None)
    sections.append({"id": "rerun", "title": "Reproducing these analyses", "blocks": [
        {"type": "paragraph", "text": "Every run keeps its approved plan, exact code, the data file's SHA-256, the "
                                      "environment and logs. Export a run (Everything .zip) and run `python analysis.py` "
                                      "with the data in ./inputs/. The uploaded file is never modified."}] + ([env] if env else [])})
    return _wrap(project, file_name, headline, sections)


def _wrap(project: Project, subtitle: str, headline: str, sections: list[dict]) -> dict:
    title = project.title.replace("SAMPLE · ", "") if project.is_sample else project.title
    return {"kind": project.kind, "project_id": project.id, "title": title, "subtitle": subtitle,
            "description": project.description, "headline": headline, "is_sample": project.is_sample,
            "generated_at": iso(utcnow()), "app": settings.app_name, "sections": sections}


def build_report(db: Session, project: Project) -> dict:
    return paper_report(db, project) if project.kind == "paper" else dataset_report(db, project)


def report_markdown(rep: dict) -> str:
    L = [f"# {rep['title']}", ""]
    if rep.get("subtitle"):
        L += [f"_{rep['subtitle']}_", ""]
    L += [f"Project report generated by {rep['app']} on {rep['generated_at'][:16].replace('T', ' ')} UTC.", ""]
    if rep.get("is_sample"):
        L += ["> **Sample project.** It uses simulated data" + (" and a fictional paper" if rep["kind"] == "paper" else "")
              + ". The computations are real; the results are not research findings.", ""]
    for s in rep["sections"]:
        L += [f"## {s['title']}", ""]
        if s.get("intro"):
            L += [f"_{s['intro']}_", ""]
        for b in s["blocks"]:
            t = b["type"]
            if t == "heading":
                L += [f"### {b['text']}", ""]
            elif t == "paragraph":
                L += [b["text"], ""]
            elif t == "callout":
                L += [f"> {b['text']}", ""]
            elif t == "facts":
                L += [f"- **{i['label']}:** {i['value']}" + (f" _({EVIDENCE.get(i['evidence'], i['evidence'])})_" if i.get("evidence") else "")
                      for i in b["items"]] + [""]
            elif t == "list":
                if b.get("title"):
                    L += [f"**{b['title']}**", ""]
                for i in b["items"]:
                    ev = f" _({EVIDENCE.get(i['evidence'], i['evidence'])})_" if i.get("evidence") else ""
                    text = i["text"].replace("\n", "\n  ")
                    L.append(f"- {text}{ev}" + (f"  \n  {i['meta']}" if i.get("meta") else ""))
                L.append("")
            elif t == "table":
                L += ["| " + " | ".join(b["columns"]) + " |", "|" + "---|" * len(b["columns"])]
                L += ["| " + " | ".join(str(c).replace("|", "\\|") for c in row) + " |" for row in b["rows"]]
                L += [""] + ([f"_{b['note']}_", ""] if b.get("note") else [])
    return "\n".join(L)
