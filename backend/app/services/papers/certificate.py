"""Reproducibility exports: a paper study's run records in three formats that reproducers, data editors and code
checkers use. Every field is filled from what the project recorded (targets, plans, runs, comparisons, variants);
what only a person can supply is left empty and marked, and each export says what was checked and what was not.

  ssrp/          A record for the ACRe Guide / Social Science Reproduction Platform: scoping (the display items
                 detected in the paper, the declared estimates with their location: page, table, row, column), an
                 assessment per display item (what ran, on which data, with what result), and the robustness log in
                 the guide's fields (entry_id, file_name, line_number, choice_type, choice_value, choice_range,
                 source) with the result of every variant that ran. The ACRe reproducibility level (L1-L10) is not
                 assigned: it grades the authors' reproduction package, which the app does not assess when it
                 rebuilds an analysis from the paper's description.
  data-editors/  The "List of tables and programs" of the Social Science Data Editors' template README (Figure/
                 Table #, Program, Line Number, Output file, Note) and its computational requirements, as measured.
  codecheck/     A draft codecheck.yml (configuration spec 2.0) and check record. It is not a CODECHECK certificate:
                 a certificate is written by a codechecker and its identifier is assigned in the CODECHECK register,
                 so those fields are left empty.

The programs and outputs that the lists name are copied into the bundle (runs/<run id>/...); the input data are not
(they are named with their SHA-256 checksums).
"""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import settings
from ...models import Plan, Project, Run, iso, utcnow
from ..common import files_by_role, latest_artifact
from .coverage import coverage

VERDICT = {"matched": "Matched", "partial": "Partly matched", "not_matched": "Did not match",
           "could_not_check": "Could not be checked"}
CODECHECK_SPEC = "https://codecheck.org.uk/spec/config/2.0/"
ACRE_LEVELS = "https://bitss.github.io/ACRE/assessment.html"
# The ACRe Guide's choice types (robustness chapter) for the decisions a reproduction plan can leave open.
CHOICE_TYPE = {"log_zero": "Variable definition", "se_type": "Adjustment of standard errors",
               "weights": "Choice of weights", "filter": "Data sub-setting", "missing": "Treatment of missing values"}
SAMPLE_NOTE = ("Sample project: it uses simulated data and a fictional paper. The computations are real; the results "
               "are not research findings.")
FILES = {
    "ssrp.md": ("ssrp/ssrp_record.md", "text/markdown"),
    "ssrp.json": ("ssrp/ssrp_record.json", "application/json"),
    "robustness_log.csv": ("ssrp/robustness_log.csv", "text/csv"),
    "robustness_results.csv": ("ssrp/robustness_results.csv", "text/csv"),
    "tables_and_programs.md": ("data-editors/tables_and_programs.md", "text/markdown"),
    "tables_and_programs.csv": ("data-editors/tables_and_programs.csv", "text/csv"),
    "codecheck.md": ("codecheck/check_record.md", "text/markdown"),
    "codecheck.yml": ("codecheck/codecheck.yml", "application/yaml"),
}


# ---- facts from the records -----------------------------------------------------------------------------------

def _program(run: Run) -> str | None:
    """Where the run's program sits in the bundle."""
    if run.code_origin == "uploaded":
        m = re.search(r"(code/\S+\.(?:py|R|r|do|jl|m|sh))\b", run.command or "")
        return f"runs/{run.id}/{m.group(1)}" if m else None
    return f"runs/{run.id}/reproduction.py" if run.code else None


def _output_files(run: Run) -> list[str]:
    from ..execution.runner import run_output_dir

    d = run_output_dir(run.project_id, run.id)
    if not d.exists():
        return []
    return [f"runs/{run.id}/outputs/{p.relative_to(d)}" for p in sorted(d.rglob("*"))
            if p.is_file() and not p.is_symlink()]


def _table_line(run: Run) -> tuple[int | None, str | None]:
    """The line of the program that writes the result table, and the table's id (its file is outputs/<id>.csv)."""
    if run.code_origin == "uploaded" or not run.code:
        return None, None
    for n, line in enumerate(run.code.splitlines(), 1):
        m = re.match(r"\s*add_table\('(\w+)'", line)
        if m:
            return n, m.group(1)
    return None, None


def _decision_line(code: str | None, d: dict) -> int | None:
    """The line of a generated program where an open decision takes effect."""
    lines = (code or "").splitlines()
    kind = d.get("kind")

    def find(pattern: str, start: int = 0) -> int | None:
        return next((i + 1 for i in range(start, len(lines)) if re.search(pattern, lines[i])), None)

    if kind == "log_zero":
        at = find(r"^# Natural log of " + re.escape(str(d.get("column", ""))) + r"\b")
        return find(r"^# Decision:", at) if at else None
    if kind == "se_type":
        return find(r"^# Standard errors:")
    if kind == "weights":
        return find(r"^# Weights:") or find(r"^fit = smf\.")
    return None


def _executed(run: Run) -> bool:
    return run.mode == "executed" and (run.sandbox or {}).get("name") not in {None, "none"}


def _run_facts(run: Run) -> dict:
    sb = run.sandbox or {}
    return {"id": run.id, "title": run.title, "status": run.status, "created_at": iso(run.created_at),
            "finished_at": iso(run.finished_at), "duration_s": run.duration_s,
            "plan_version": ((run.plan_snapshot or {}).get("_plan") or {}).get("version"),
            "code_origin": run.code_origin, "executed": _executed(run), "sandbox": sb.get("label"),
            "network_blocked": sb.get("network_blocked"), "limits": sb.get("limits") or {},
            "command": run.command, "program": _program(run),
            "inputs": [{"path": i.get("path"), "role": i.get("role"), "sha256": i.get("sha256"),
                        "size_bytes": i.get("size_bytes")} for i in run.inputs or []],
            "environment": run.environment or {}, "error": (run.error or {}).get("message"),
            "outputs": _output_files(run), "has_logs": bool(run.logs)}


def _estimates(t: dict, cmp: dict) -> list[dict]:
    """The declared estimates (ACRe scoping): each coefficient printed in the table, its standard error and location."""
    rows = cmp.get("rows") or []
    se = {r["key"].split(":", 1)[1]: r for r in rows if r.get("kind") == "se"}
    out = []
    for r in rows:
        if r.get("kind") != "coef":
            continue
        src = r.get("source") or {}
        s = se.get(r["key"].split(":", 1)[1])
        model = r["key"].split(":")[1]
        out.append({"key": r["key"], "label": r.get("label"), "magnitude": r.get("reported_raw", r.get("reported")),
                    "standard_error": (s or {}).get("reported_raw"), "stars": r.get("stars"),
                    "location": {"page": src.get("page", t.get("page")), "table": src.get("label", t.get("label")),
                                 "row": src.get("row"), "column": model},
                    "reproduced": r.get("computed"), "reproduced_se": (s or {}).get("computed"),
                    "status": r.get("status"), "conclusion": (r.get("checks") or {}).get("conclusion")})
    return out


def _robustness(db: Session, run: Run) -> dict | None:
    """The open decisions of the run's family as an ACRe robustness log, and the result of every variant that ran."""
    from ..variants import _open_decisions, base_of, summary
    from .verdicts import robustness

    plan = db.get(Plan, run.plan_id) if run.plan_id else None
    if plan is None or plan.data.get("approach") == "authors_code":
        return None
    base, _members = base_of(db, plan)
    decs = _open_decisions(base.data)
    if not decs:
        return None
    base_run = db.scalars(select(Run).where(Run.plan_id == base.id, Run.status == "succeeded")
                          .order_by(Run.created_at.desc())).first() or run
    entries = []
    for n, d in enumerate(decs, 1):
        choice = next((o["label"] for o in d["options"] if o["value"] == d["choice"]), str(d["choice"]))
        entries.append({"entry_id": n, "decision_id": d["id"], "question": d.get("question"),
                        "file_name": _program(base_run), "line_number": _decision_line(base_run.code, d),
                        "choice_type": CHOICE_TYPE.get(d.get("kind"), "methods - other"), "choice_value": choice,
                        "choice_range": ", ".join(o["label"] for o in d["options"]), "source": "original",
                        "evidence": d.get("evidence_original", d.get("evidence"))})
    v = summary(db, plan)
    ids = {e["decision_id"]: e["entry_id"] for e in entries}
    results = []
    for row in v["rows"]:
        r = db.get(Run, row["run"]["id"]) if row.get("run") else None
        base_row = {"plan_id": row["plan_id"], "is_base": row["is_base"],
                    "entries_changed": [ids[c] for c in row["changed"] if c in ids],
                    "choices": {f"entry {ids[k]}": v for k, v in row["choices"].items() if k in ids},
                    "run_id": r.id if r else None, "run_status": r.status if r else ("running" if row["running"] else None),
                    "n_matched": row.get("n_matched"), "n_checked": row.get("n_checked"), "coefficients": []}
        if r is not None and r.status == "succeeded":
            values = (r.outputs or {}).get("values") or {}
            for c in (r.comparison or {}).get("rows", []):
                if c.get("kind") != "coef":
                    continue
                k = c["key"].split(":", 1)[1]
                ch = c.get("checks") or {}
                base_row["coefficients"].append({
                    "key": c["key"], "label": c.get("label"), "estimate": c.get("computed"),
                    "standard_error": values.get("se:" + k), "paper": c.get("reported_raw", c.get("reported")),
                    "sign": ch.get("sign"), "band": ch.get("band"), "conclusion": ch.get("conclusion")})
        results.append(base_row)
    return {"base_plan_id": base.id, "base_title": base.title, "base_run_id": base_run.id, "entries": entries,
            "results": results, "summary": robustness(db, run)}


def _item(db: Session, t: dict, st: dict, by_id: dict, code_files: int) -> dict:
    run = by_id.get(st["run_id"]) if st.get("run_id") else None
    authors = by_id.get(st["authors_run_id"]) if st.get("authors_run_id") else None
    item = {"target_id": t["id"], "label": t["label"], "title": t.get("title", ""), "kind": t.get("kind"),
            "page": t.get("page"), "verdict": st["verdict"], "in_progress": st["in_progress"],
            "n_runs": st["n_runs"], "n_variants": st["n_variants"],
            "run": _run_facts(run) if run else None, "authors_run": _run_facts(authors) if authors else None,
            "line_number": None, "output_file": None, "outputs": [], "estimates": [], "robustness": None,
            "conclusion": None, "legend": None, "sample_flow": None, "n_checked": None, "n_matched": None,
            "checked": [], "not_checked": []}
    checked, not_checked = item["checked"], item["not_checked"]
    if run is not None:
        cmp = run.comparison or {}
        line, table_id = _table_line(run)
        outs = _output_files(run)
        table_file = f"runs/{run.id}/outputs/{table_id}.csv" if table_id else None
        item.update(line_number=line, outputs=outs, output_file=table_file if table_file in outs else None,
                    estimates=_estimates(t, cmp), conclusion=cmp.get("conclusion"), legend=cmp.get("legend"),
                    robustness=_robustness(db, run))
        from .sample_flow import ledger_for

        flow = ledger_for(db, run)
        if flow and flow.get("n_stated"):
            e = flow.get("explanation")
            item["sample_flow"] = {"n_stated": flow["n_stated"],
                                   "text": (f"first differs at “{e['step']}” ({e['difference']:+,} rows against the "
                                            "paper's stated count)") if e else
                                   f"row counts match all {flow['n_stated']} sample sizes the paper states"}
        where = (f"in the sandbox ({run.sandbox.get('label')}"
                 + (", network off)" if run.sandbox.get("network_blocked") else ")") if _executed(run) else "")
        if _executed(run):
            checked.append(f"The analysis was rebuilt from the paper's description (plan v{item['run']['plan_version']}) "
                           f"and run {where} on {', '.join(i['path'] for i in item['run']['inputs'] if i['role'] == 'data') or 'the data file'} "
                           "(SHA-256 recorded).")
        else:
            not_checked.append("The run shown was not executed: its numbers are not results.")
        n_checked, n_matched = cmp.get("n_checked") or 0, cmp.get("n_matched") or 0
        item.update(n_checked=n_checked, n_matched=n_matched)
        if n_checked:
            checked.append(f"{n_checked} printed value{'s' if n_checked != 1 else ''} compared within the printed "
                           f"precision: {n_matched} match.")
            if "n_verified" in cmp:
                nv = cmp.get("n_verified") or 0
                (checked if nv else not_checked).append(
                    f"{nv} of the printed values were checked against the PDF by the researcher." if nv else
                    "The printed values were read from the PDF's text and not checked against the PDF by a person.")
        unchecked = [r for r in cmp.get("rows") or [] if r.get("status") == "not_checked"]
        if unchecked:
            not_checked.append(f"{len(unchecked)} printed value{'s' if len(unchecked) != 1 else ''} could not be "
                               "compared (" + "; ".join(sorted({r.get("reason") or "no value" for r in unchecked})) + ").")
        if item["conclusion"]:
            leg = item["legend"] or {}
            checked.append(f"Sign and significance band compared for {item['conclusion']['n']} coefficient"
                           f"{'s' if item['conclusion']['n'] != 1 else ''}, with "
                           + ("the conventional * p<0.10, ** p<0.05, *** p<0.01 (the paper's legend was not found)."
                              if leg.get("assumed") else "the star legend printed in the paper."))
        if item["sample_flow"]:
            checked.append(f"Row counts compared with the {item['sample_flow']['n_stated']} sample size"
                           f"{'s' if item['sample_flow']['n_stated'] != 1 else ''} the paper states.")
        rb = item["robustness"]
        ran = [r for r in (rb or {}).get("results", []) if r["run_status"] == "succeeded"]
        if rb and len(ran) > 1:
            checked.append(f"{len(ran)} combinations of the {len(rb['entries'])} open decision"
                           f"{'s' if len(rb['entries']) != 1 else ''} ran (robustness log).")
        elif rb:
            not_checked.append(f"The {len(rb['entries'])} open decision{'s' if len(rb['entries']) != 1 else ''} "
                               "were not varied: no variants ran.")
    if authors is not None:
        if authors.status == "not_executed" or not _executed(authors):
            not_checked.append("The authors' code was not executed (it runs only in a Docker container).")
        else:
            ran = "ran to the end" if authors.status == "succeeded" else "stopped with an error"
            checked.append(f"The authors' code {ran} in the sandbox ({authors.sandbox.get('label')}; run {authors.id}).")
            not_checked.append("The authors' code's output was not compared with the paper automatically.")
    elif code_files:
        not_checked.append("The authors' code is in the project's materials but was not run for this item.")
    else:
        not_checked.append("The authors' code was not available in this project, so it was not run.")
    if run is None and authors is None:
        not_checked.insert(0, "A run is in progress; nothing is recorded yet." if st["in_progress"] else
                           "Not attempted in this project." + (" Only sensitivity variants ran, with no approved plan "
                                                               "of the researcher's own." if st["n_variants"] else ""))
    return item


def build(db: Session, project: Project) -> dict:
    """The structured record behind all three exports."""
    doc = latest_artifact(db, project.id, "paper_document")
    base = {"project_id": project.id, "title": project.title.replace("SAMPLE · ", "") if project.is_sample else project.title,
            "is_sample": project.is_sample, "generated_at": iso(utcnow()), "app": settings.app_name}
    if doc is None:
        return {**base, "ready": False, "message": "No paper PDF has been processed yet, so there is nothing to export. "
                                                   "Add the PDF under Materials."}
    tg = latest_artifact(db, project.id, "paper_targets")
    targets = (tg.data if tg else {}).get("targets", [])
    runs = list(db.scalars(select(Run).where(Run.project_id == project.id, Run.kind == "reproduction")
                           .order_by(Run.created_at.desc())))
    by_id = {r.id: r for r in runs}
    status = coverage(targets, runs)
    code_files = len(files_by_role(db, project.id, "code"))
    data_files = files_by_role(db, project.id, "data")
    items = [_item(db, t, status[t["id"]], by_id, code_files) for t in targets]
    wt = latest_artifact(db, project.id, "paper_walkthrough")
    glance = {g["label"]: g for g in (wt.data if wt else {}).get("at_a_glance", [])}
    rebuilt = [i for i in items if i["run"]]
    executed = [i for i in rebuilt if i["run"]["executed"]]
    sandboxes = sorted({i["run"]["sandbox"] for i in executed if i["run"]["sandbox"]})
    not_tried = [i["label"] for i in items if not i["run"] and not i["authors_run"]]
    checked, not_checked = [], []
    if executed:
        checked.append(f"{len(executed)} of {len(items)} display items detected in the paper "
                       f"{'was' if len(executed) == 1 else 'were'} rebuilt from its description, run, and compared "
                       "with the printed values.")
        checked.append("Each run recorded its program, the SHA-256 checksum of every input, its software environment "
                       "and its log; the programs and outputs named here are in this bundle.")
        checked.append("Where the runs executed: " + " and ".join(sandboxes) + ", with time and memory limits"
                       + (" and no network access." if all(i["run"]["network_blocked"] for i in executed) else
                          "; the network was not blocked for every run."))
    if any(i["authors_run"] and i["authors_run"]["executed"] for i in items):
        checked.append("The authors' code was run for " + ", ".join(i["label"] for i in items if i["authors_run"]
                                                                    and i["authors_run"]["executed"]) + ".")
        not_checked.append("The output of the authors' code was not compared with the paper automatically.")
    else:
        not_checked.append("The authors' reproduction package was not run" + (
            " (their code is in the materials but no run of it executed)." if code_files else
            " (no code from the authors was added to the project)."))
    not_checked += [
        "Whether the data file used is the authors' analytic data: only its checksum is recorded.",
        "Raw data and data-cleaning code: the runs start from the uploaded data file.",
        "Claims made in the paper's text, and results not detected as captioned tables or figures.",
        "Whether the paper's analysis is right or its conclusions follow: a match means that the paper's description "
        "and this data reproduce the printed numbers, nothing more.",
    ]
    if not_tried:
        not_checked.insert(0, "Display items not attempted: " + ", ".join(not_tried) + ".")
    if not items:
        not_checked.insert(0, "No tables or figures were detected in the paper's text, so no display item was "
                              "reproduced.")
    return {**base, "ready": True,
            "paper": {"title": doc.data.get("title") or "", "file_name": doc.data.get("file_name"),
                      "n_pages": doc.data.get("n_pages"), "authors": [], "reference": None},
            "claims": [{"label": k, "text": glance[k]["text"], "evidence": glance[k]["evidence"]}
                       for k in ("Question", "Main finding") if glance.get(k, {}).get("text")],
            "materials": {"code_files": code_files,
                          "data_files": [{"name": f.original_name, "version": f.version, "sha256": f.sha256}
                                         for f in data_files[:1]]},
            "items": items, "checked": checked, "not_checked": not_checked,
            "counts": {"display_items": len(items), "rebuilt": len(rebuilt), "executed": len(executed),
                       "matched": sum(1 for i in items if i["verdict"] == "matched"),
                       "not_attempted": len(not_tried)}}


# ---- renderers ----------------------------------------------------------------------------------------------------

def _md(text) -> str:
    from ..report import md

    return md("" if text is None else text)


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:.6g}"
    return str(v)


def _table(columns: list[str], rows: list[list]) -> list[str]:
    return (["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
            + ["| " + " | ".join(_md(_cell(c)) for c in r) + " |" for r in rows] + [""])


def _csv(columns: list[str], rows: list[list]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(columns)
    for r in rows:
        # A cell that a spreadsheet would read as a formula is prefixed so that it stays text.
        w.writerow(["'" + c if isinstance(c, str) and c[:1] in "=+-@\t\r" and not re.fullmatch(r"[-+]?\d[\d.e+-]*", c)
                    else _cell(c) for c in r])
    return buf.getvalue()


def _head(rec: dict, title: str, what: str) -> list[str]:
    L = [f"# {title}: {_md(rec['title'])}", "", what, "",
         f"Filled by {_md(rec['app'])} from the project's run records on {rec['generated_at'][:16].replace('T', ' ')} UTC. "
         "Fields that only a person can supply are left empty.", ""]
    if rec.get("is_sample"):
        L += [f"> **{SAMPLE_NOTE}**", ""]
    return L


def _checked_block(checked: list[str], not_checked: list[str], heading: str = "##") -> list[str]:
    L = [f"{heading} What was checked", ""] + ([f"- {_md(c)}" for c in checked] or ["- Nothing yet."]) + [""]
    L += [f"{heading} What was not checked", ""] + [f"- {_md(c)}" for c in not_checked] + [""]
    return L


def _state(i: dict) -> str:
    if i["verdict"]:
        return VERDICT.get(i["verdict"], i["verdict"])
    if i["in_progress"]:
        return "In progress"
    if i["authors_run"]:
        return "Authors' code run, not compared"
    return "Not attempted"


def robustness_log_rows(rec: dict) -> tuple[list[str], list[list]]:
    cols = ["display_item", "entry_id", "file_name", "line_number", "choice_type", "choice_value", "choice_range",
            "source"]
    rows = []
    for i in rec.get("items", []):
        for e in (i.get("robustness") or {}).get("entries", []):
            rows.append([i["label"], e["entry_id"], e["file_name"], e["line_number"], e["choice_type"],
                         e["choice_value"], e["choice_range"], e["source"]])
    return cols, rows


def robustness_result_rows(rec: dict) -> tuple[list[str], list[list]]:
    cols = ["display_item", "variant_plan", "entries_changed", "choices", "run", "run_status", "coefficient",
            "estimate", "standard_error", "paper", "same_sign", "same_significance_band", "conclusion",
            "printed_values_matched"]
    rows = []
    for i in rec.get("items", []):
        for r in (i.get("robustness") or {}).get("results", []):
            changed = "base plan" if r["is_base"] else ", ".join(str(x) for x in r["entries_changed"]) or "none"
            choices = "; ".join(f"{k}: {v}" for k, v in r["choices"].items())
            matched = f"{r['n_matched']} of {r['n_checked']}" if r.get("n_checked") else ""
            if not r["coefficients"]:
                rows.append([i["label"], r["plan_id"], changed, choices, r["run_id"], r["run_status"] or "not run",
                             "", "", "", "", "", "", "", matched])
            for c in r["coefficients"]:
                rows.append([i["label"], r["plan_id"], changed, choices, r["run_id"], r["run_status"], c["label"],
                             c["estimate"], c["standard_error"], c["paper"], c["sign"], c["band"], c["conclusion"],
                             matched])
    return cols, rows


def ssrp_markdown(rec: dict) -> str:
    L = _head(rec, "Reproduction record (ACRe / SSRP fields)",
              "Structured for the ACRe Guide (BITSS) and the Social Science Reproduction Platform: scoping, assessment "
              "per display item, and the robustness log. Copy the fields into the platform; check them first.")
    if not rec.get("ready"):
        return "\n".join(L + [rec["message"], ""])
    L += _checked_block(rec["checked"], rec["not_checked"])
    p = rec["paper"]
    L += ["## Scoping", "", f"- **Paper:** {_md(p['title'] or p['file_name'])}",
          "- **Authors and reference (DOI):** not recorded by the app; fill in.",
          f"- **Display items detected:** {rec['counts']['display_items']} (from captions in the PDF's text; items "
          "without a caption may be missing)", ""]
    if rec["claims"]:
        L += ["**Candidate claims** (from the source-labelled walkthrough; the ACRe Guide asks you to state each "
              "claim yourself, as causal or descriptive):", ""]
        L += [f"- {_md(c['label'])}: {_md(c['text'])} _({c['evidence']})_" for c in rec["claims"]] + [""]
    est = [(i, e) for i in rec["items"] for e in i["estimates"]]
    if est:
        L += ["**Declared estimates** (magnitude, standard error and location, as printed):", ""]
        L += _table(["Display item", "Estimate", "Magnitude", "Standard error", "Page", "Row", "Column"],
                    [[i["label"], e["label"], e["magnitude"], e["standard_error"], e["location"]["page"],
                      e["location"]["row"], e["location"]["column"]] for i, e in est])
    L += ["## Assessment", "",
          f"_The ACRe reproducibility level (L1-L10, see {ACRE_LEVELS}) grades the authors' reproduction package. It "
          "is left to the assessor: where the app rebuilt an analysis from the paper's description, the package was "
          "not assessed._", ""]
    for i in rec["items"]:
        L += [f"### {_md(i['label'])}: {_md(i['title'])}", "", f"- **Result:** {_state(i)}"]
        r = i["run"]
        if r:
            data = [x for x in r["inputs"] if x["role"] == "data"]
            L += [f"- **How it was reproduced:** rebuilt from the paper's description; program `{r['program']}`; run "
                  f"{r['id']} on {r['created_at'][:10]}, plan v{r['plan_version']}"
                  + (f", in {_md(r['sandbox'])}" if r["executed"] else " (not executed)"),
                  "- **Data:** " + ("; ".join(f"{_md(x['path'])} (SHA-256 {x['sha256']})" for x in data) or "none recorded")]
            if i["conclusion"]:
                L.append(f"- **Same conclusion as the paper:** {_md(i['conclusion']['text'])}")
            if i["sample_flow"]:
                L.append(f"- **Sample flow:** {_md(i['sample_flow']['text'])}")
        if i["authors_run"]:
            a = i["authors_run"]
            L.append(f"- **Authors' code:** run {a['id']} ({a['status']}" + (f", {_md(a['sandbox'])}" if a["executed"] else
                                                                              ", not executed") + "); output not compared")
        L.append("- **ACRe level:** for the assessor")
        L += [""] + _checked_block(i["checked"], i["not_checked"], "####")
    logs = [i for i in rec["items"] if i.get("robustness")]
    L += ["## Robustness", ""]
    if not logs:
        L += ["No reproduction left a decision open, so there is no robustness log.", ""]
    for i in logs:
        rb = i["robustness"]
        L += [f"### {_md(i['label'])}", "",
              f"Open decisions of the base plan “{_md(rb['base_title'])}” (plan {rb['base_plan_id']}), in the ACRe "
              "Guide's fields. A line number points into the base plan's program.", ""]
        L += _table(["entry_id", "file_name", "line_number", "choice_type", "choice_value", "choice_range", "source"],
                    [[e["entry_id"], e["file_name"], e["line_number"], e["choice_type"], e["choice_value"],
                      e["choice_range"], e["source"]] for e in rb["entries"]])
        res = []
        for r in rb["results"]:
            changed = "base plan" if r["is_base"] else "entry " + ", ".join(str(x) for x in r["entries_changed"])
            coefs = "; ".join(f"{c['label']}: {_cell(c['estimate'])} (SE {_cell(c['standard_error'])}), "
                              f"{c['conclusion'] or 'not judged'}" for c in r["coefficients"]) or (r["run_status"] or "not run")
            res.append([changed, r["run_id"] or "", coefs,
                        f"{r['n_matched']} of {r['n_checked']}" if r.get("n_checked") else ""])
        L += ["**Results of each combination that ran** (estimate, standard error, and whether the paper's conclusion "
              "holds: same sign and significance band):", ""]
        L += _table(["Choices", "Run", "Coefficients", "Printed values matched"], res)
        s = rb.get("summary")
        if s:
            L += [f"Across {s['n_runs']} runs: " + "; ".join(
                f"{_md(k['label'])} keeps the paper's conclusion in {k['same_conclusion']} of {k['n']}"
                for k in s["rows"].values()) + ".", ""]
    return "\n".join(L)


def tables_programs_rows(rec: dict) -> tuple[list[str], list[list]]:
    cols = ["Figure/Table #", "Program", "Line Number", "Output file", "Note"]
    rows = []
    for i in rec.get("items", []):
        r, a = i["run"], i["authors_run"]
        if r:
            cmp_note = _state(i) + (f": {i['n_matched']} of {i['n_checked']} printed values within the printed "
                                    "precision" if i["n_checked"] else "")
            note = (f"Rebuilt from the paper's description; run {r['id']} ({r['created_at'][:10]}); {cmp_note}"
                    + (f"; run failed: {r['error']}" if r["status"] == "failed" and r["error"] else "")
                    + ("" if r["executed"] else "; not executed"))
            rows.append([i["label"], r["program"], i["line_number"], i["output_file"], note])
        if a:
            rows.append([i["label"], a["program"] or "n.a. (authors' code)", None,
                         ", ".join(o for o in a["outputs"] if not o.endswith(".json"))
                         or (f"runs/{a['id']}/logs.txt (printed output)" if a["has_logs"] else None),
                         f"Authors' code; run {a['id']} {a['status']}; output not compared with the paper"])
        if not r and not a:
            rows.append([i["label"], "n.a. (not reproduced)", None, None,
                         "A run is in progress" if i["in_progress"] else "Not attempted in this project"])
    return cols, rows


def tables_programs_markdown(rec: dict) -> str:
    L = _head(rec, "List of tables and programs",
              "In the layout of the Social Science Data Editors' template README (section “List of tables and "
              "programs”, with its computational requirements). Paths are relative to the reproducibility bundle (.zip).")
    if not rec.get("ready"):
        return "\n".join(L + [rec["message"], ""])
    cols, rows = tables_programs_rows(rec)
    L += ["## List of tables and programs", ""]
    L += (_table(cols, rows) if rows else ["No tables or figures were detected in the paper.", ""])
    L += ["The input data are not in this bundle. Each program reads them from `inputs/`; their checksums:", ""]
    seen = set()
    for i in rec["items"]:
        for x in (i["run"] or {}).get("inputs", []):
            if x["role"] == "data" and (x["path"], x["sha256"]) not in seen:
                seen.add((x["path"], x["sha256"]))
                L.append(f"- `{x['path']}`: SHA-256 {x['sha256']}, {x['size_bytes'] or 0:,} bytes")
    if not seen:
        L.append("- none recorded")
    L += [""]
    envs = {}
    for i in rec["items"]:
        r = i["run"]
        if r and r["environment"]:
            env = r["environment"]
            envs[(env.get("python"), env.get("platform"), json.dumps(env.get("packages") or {}, sort_keys=True))] = env
    L += ["## Computational requirements", "", "### Software Requirements", ""]
    if envs:
        for env in envs.values():
            L.append(f"- Python {_md(env.get('python'))} on {_md(env.get('platform'))}: "
                     + ", ".join(f"{_md(k)} {_md(v)}" for k, v in (env.get("packages") or {}).items()))
    else:
        L.append("- Not recorded (no run finished).")
    L += ["", "### Controlled Randomness", "",
          "The rebuilt programs fit regressions or compute summary statistics and draw no random numbers, so no seed "
          "is set.", "", "### Memory, Runtime, Storage Requirements", ""]
    timed = [i["run"] for i in rec["items"] if i["run"] and i["run"]["duration_s"] is not None]
    if timed:
        lim = timed[0]["limits"]
        lo, hi = min(r["duration_s"] for r in timed), max(r["duration_s"] for r in timed)
        span = f"{lo:.1f} s" if f"{lo:.1f}" == f"{hi:.1f}" else f"{lo:.1f}-{hi:.1f} s"
        L += [f"- Measured wall-clock time per program: {span} (in {_md(timed[0]['sandbox'] or 'the sandbox')}; "
              "excluding installation)."]
        if lim:
            L.append(f"- Limits the runs were held to: {lim.get('memory_mb', '?')} MB of memory, "
                     f"{lim.get('timeout_s', '?')} s of wall-clock time.")
    else:
        L.append("- Not measured (no run finished).")
    L += ["", "### Instructions to Replicators", "",
          "1. Put the data file listed above (check its SHA-256) in `inputs/` next to the program.",
          "2. Install Python and the packages listed under Software Requirements.",
          "3. Run `python reproduction.py` from the run's folder. Outputs are written to `outputs/`. (For the "
          "authors' own code, follow that run's run_summary.md.)", ""]
    L += _checked_block(rec["checked"], rec["not_checked"])
    return "\n".join(L)


def _yaml(v) -> str:
    """A YAML scalar: JSON strings and numbers are valid YAML."""
    return json.dumps(v, ensure_ascii=False)


def codecheck_manifest(rec: dict) -> list[dict]:
    out = []
    for i in rec.get("items", []):
        r = i["run"]
        if not r or not r["executed"] or r["status"] != "succeeded":
            continue
        base = f"{i['label']}: run {r['id']}"
        if i["output_file"]:
            out.append({"file": i["output_file"], "comment": base + f"; {_state(i)}" + (
                f", {i['n_matched']} of {i['n_checked']} printed values within the printed precision"
                if i["n_checked"] else "")})
        res = f"runs/{r['id']}/outputs/result.json"
        if res in i["outputs"]:
            out.append({"file": res, "comment": base + "; every computed value"})
    return out


def codecheck_yaml(rec: dict) -> str:
    L = ["---", "# Draft filled by " + rec["app"] + " from this project's run records. NOT a CODECHECK certificate:",
         "# a certificate is written by a codechecker, and its identifier is assigned in the CODECHECK register.",
         "# Fill in the empty fields before using it."]
    if rec.get("is_sample"):
        L.append("# " + SAMPLE_NOTE)
    L += [f"version: {_yaml(CODECHECK_SPEC)}", "manifest:"]
    man = codecheck_manifest(rec) if rec.get("ready") else []
    if man:
        for m in man:
            L += [f"  - file: {_yaml(m['file'])}", f"    comment: {_yaml(m['comment'])}"]
    else:
        L += [f"  - comment: {_yaml('No output was reproduced yet.')}"]
    title = (rec.get("paper") or {}).get("title") or rec["title"]
    L += ["paper:", f"  title: {_yaml(title)}", "  authors:", '    - name: ""  # the corresponding author first',
          '      ORCID: ""', '  reference: ""  # DOI or URL of the article',
          "codechecker:", '  - name: ""', '    ORCID: ""',
          f"summary: {_yaml(_codecheck_summary(rec))}",
          f"check_time: {_yaml(rec['generated_at'][:19] + 'Z')}",
          'certificate: ""  # assigned in the CODECHECK register (YYYY-NNN)',
          'report: ""  # DOI or URL of the published certificate']
    # Additional nodes carry a prefix naming their origin, as the spec asks.
    for key, items in (("openresearchstudio_checked", rec.get("checked") or []),
                       ("openresearchstudio_not_checked", rec.get("not_checked") or [rec.get("message", "")])):
        L += [f"{key}:"] + [f"  - {_yaml(c)}" for c in items] if items else [f"{key}: []"]
    return "\n".join(L) + "\n"


def _codecheck_summary(rec: dict) -> str:
    if not rec.get("ready"):
        return rec.get("message", "")
    c = rec["counts"]
    where = sorted({i["run"]["sandbox"] for i in rec["items"] if i["run"] and i["run"]["executed"]})
    return (f"{c['executed']} of {c['display_items']} display items {'was' if c['executed'] == 1 else 'were'} rebuilt "
            "from the paper's description and run" + (f" in the sandbox ({', '.join(where)})" if where else "")
            + f"; {c['matched']} matched the printed values within the printed precision. The "
            "authors' own reproduction package was " + ("also run for some items." if any(
                i["authors_run"] and i["authors_run"]["executed"] for i in rec["items"]) else "not run."))


def codecheck_markdown(rec: dict) -> str:
    L = _head(rec, "Check record in the CODECHECK format (draft)",
              "> **Not a CODECHECK certificate.** A CODECHECK certificate is written by a codechecker and its "
              "identifier is assigned in the CODECHECK register. This draft, filled from the run records, can be the "
              "starting point for one; `codecheck.yml` next to it follows the configuration spec 2.0 with the fields "
              "only a person can supply left empty.")
    if not rec.get("ready"):
        return "\n".join(L + [rec["message"], ""])
    L += ["## Summary", "", _md(_codecheck_summary(rec)), "", "## Manifest", "",
          "The outputs that were reproduced, in this bundle:", ""]
    man = codecheck_manifest(rec)
    L += _table(["File", "Comment"], [[m["file"], m["comment"]] for m in man]) if man else ["None yet.", ""]
    L += _checked_block(rec["checked"], rec["not_checked"])
    notes = []
    for i in rec["items"]:
        for e in (i.get("robustness") or {}).get("entries", []):
            notes.append(f"{i['label']}: {e['question']} The reproduction chose “{e['choice_value']}” "
                         f"({e['evidence'] or 'inferred'}); options: {e['choice_range']}.")
    L += ["## Notes for the authors", "",
          "Decisions the paper left open, which the reproduction had to make (stating them would remove the "
          "guesswork):", ""] + ([f"- {_md(n)}" for n in notes] or ["- None recorded."]) + [""]
    L += ["## Codechecker", "", "Name, ORCID, date and the certificate's identifier: to be filled in by the "
                                 "codechecker.", ""]
    return "\n".join(L)


# ---- downloads -----------------------------------------------------------------------------------------------

def render(rec: dict, name: str) -> str:
    if name == "ssrp.md":
        return ssrp_markdown(rec)
    if name == "ssrp.json":
        return json.dumps(rec, indent=1, default=str)
    if name == "robustness_log.csv":
        return _csv(*robustness_log_rows(rec))
    if name == "robustness_results.csv":
        return _csv(*robustness_result_rows(rec))
    if name == "tables_and_programs.md":
        return tables_programs_markdown(rec)
    if name == "tables_and_programs.csv":
        return _csv(*tables_programs_rows(rec)) if rec.get("ready") else _csv(["Figure/Table #", "Program",
                                                                               "Line Number", "Output file", "Note"], [])
    if name == "codecheck.md":
        return codecheck_markdown(rec)
    if name == "codecheck.yml":
        return codecheck_yaml(rec)
    raise KeyError(name)


README = """Reproducibility exports for "{title}"
{sample}
Filled by {app} from the project's run records on {when} UTC.

  ssrp/          ACRe Guide / Social Science Reproduction Platform fields: scoping, assessment per display item,
                 robustness log (robustness_log.csv) and the result of each variant (robustness_results.csv).
  data-editors/  "List of tables and programs" in the Social Science Data Editors' template README layout.
  codecheck/     check_record.md and codecheck.yml: a draft in the CODECHECK format, NOT a CODECHECK certificate.
  runs/          the programs and outputs these files name. The input data are not included (see their checksums).

Every file says what was checked and what was not. Fields only a person can supply (authors, DOI, ACRe level,
codechecker, certificate identifier) are left empty.
"""


def bundle(db: Session, project: Project) -> bytes:
    from ..exports import run_summary

    rec = build(db, project)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", README.format(title=rec["title"], app=rec["app"],
                                               when=rec["generated_at"][:16].replace("T", " "),
                                               sample=("\n" + SAMPLE_NOTE + "\n") if rec.get("is_sample") else ""))
        for name, (path, _mime) in FILES.items():
            z.writestr(path, render(rec, name))
        run_ids = set()
        for i in rec.get("items", []):
            for r in (i["run"], i["authors_run"]):
                if r:
                    run_ids.add(r["id"])
            if i.get("robustness"):
                run_ids.add(i["robustness"]["base_run_id"])
        for rid in sorted(run_ids):
            run = db.get(Run, rid)
            if run is None:
                continue
            _write_run_files(z, db, run, project)
            z.writestr(f"runs/{rid}/run_summary.md", run_summary(run, project))
    return buf.getvalue()


def _write_run_files(z: zipfile.ZipFile, db: Session, run: Run, project: Project) -> None:
    """A run's program and outputs (never its inputs)."""
    from ...models import StoredFile
    from ...storage import file_path
    from ..execution.runner import run_output_dir

    prefix = f"runs/{run.id}/"
    if run.code_origin == "uploaded":
        for i in run.inputs or []:
            if str(i.get("path", "")).startswith("code/"):
                sf = db.get(StoredFile, i["file_id"])
                if sf and file_path(sf).exists():
                    z.write(file_path(sf), prefix + i["path"])
        if run.logs:  # the authors' code prints its numbers
            z.writestr(prefix + "logs.txt", run.logs)
    elif run.code:
        z.writestr(prefix + "reproduction.py", run.code)
    out_dir = run_output_dir(run.project_id, run.id)
    if out_dir.exists():
        for p in sorted(out_dir.rglob("*")):
            if p.is_file() and not p.is_symlink():
                z.write(p, prefix + "outputs/" + str(p.relative_to(out_dir)))
