"""Exports: notebook, script, run summary, results, and zip bundles."""
from __future__ import annotations

import io
import json
import re
import zipfile

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Note, Artifact, Plan, Project, Run, StoredFile, iso, utcnow
from .papers.reproduction import provenance_sentence
from ..storage import file_path
from .execution.runner import run_output_dir
from .papers.guide import guide_markdown

VERDICT_LABEL = {"matched": "Matched", "partial": "Partially matched", "not_matched": "Did not match",
                 "could_not_check": "Could not be checked"}
EVIDENCE_LABEL = {"stated": "Stated in the paper", "supplement": "Found in supplementary materials or code",
                  "inferred": "Inferred by the system", "missing": "Missing or unclear"}


def script_name(run: Run) -> str:
    return "analysis.py" if run.kind == "analysis" else "reproduction.py"


def notebook(run: Run) -> dict:
    """Split the generated script on '# %%' markers into notebook cells."""
    cells = []
    intro = [f"# {run.title}\n", "\n",
             f"Run `{run.id}` · status **{run.status}** · mode **{run.mode}** · "
             f"sandbox: {run.sandbox.get('label', 'n/a')}\n", "\n",
             "Exported from " + settings.app_name + ". Put the input files listed below in an `inputs/` folder next "
             "to this notebook, then run all cells.\n", "\n"]
    for i in run.inputs or []:
        intro.append(f"- `{i['path']}` (sha256 `{i['sha256'][:16]}…`)\n")
    cells.append({"cell_type": "markdown", "metadata": {}, "source": intro})
    chunks = re.split(r"^# %%(.*)$", run.code, flags=re.M)
    # chunks: [before, marker1, body1, marker2, body2, ...]
    pairs = list(zip(chunks[1::2], chunks[2::2]))
    for marker, body in pairs:
        body = body.strip("\n")
        if not body:
            continue
        if "[markdown]" in marker:
            md = "\n".join(re.sub(r"^# ?", "", ln) for ln in body.splitlines())
            cells.append({"cell_type": "markdown", "metadata": {}, "source": md.splitlines(keepends=True)})
        else:
            cells.append({"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
                          "source": body.splitlines(keepends=True)})
    if run.code_origin == "uploaded":
        cells = [cells[0], {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
                            "source": run.code.splitlines(keepends=True)}]
    else:
        cells.append({"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [], "source": [
            "# Show the tables produced above\n",
            "for t in RESULT['tables']:\n",
            "    print(t['title'])\n",
            "    display(pd.DataFrame(t['rows'], columns=t['columns']))\n"]})
    return {"cells": cells, "metadata": {"kernelspec": {"name": "python3", "display_name": "Python 3",
                                                        "language": "python"},
                                         "language_info": {"name": "python"}},
            "nbformat": 4, "nbformat_minor": 5}


def _md_table(columns: list, rows: list, limit: int = 40) -> str:
    def cell(x):
        if isinstance(x, float):
            return f"{x:.4g}"
        return str(x).replace("|", "\\|") if x is not None else ""

    out = ["| " + " | ".join(str(c) for c in columns) + " |", "|" + "---|" * len(columns)]
    for r in rows[:limit]:
        out.append("| " + " | ".join(cell(x) for x in r) + " |")
    if len(rows) > limit:
        out.append(f"\n_{len(rows) - limit} more rows in the CSV export._")
    return "\n".join(out)


def run_summary(run: Run, project: Project) -> str:
    L = [f"# Run summary — {run.title}", "",
         f"- **Project:** {project.title}" + (" (sample project; simulated data)" if project.is_sample else ""),
         f"- **Run ID:** {run.id}", f"- **Status:** {run.status}",
         f"- **Mode:** {'Executed in sandbox' if run.mode == 'executed' else 'Not executed (demo)'}",
         f"- **Sandbox:** {run.sandbox.get('label', 'n/a')} — {run.sandbox.get('description', '')}",
         f"- **Code origin:** {run.code_origin}",
         f"- **Started / finished:** {iso(run.started_at)} / {iso(run.finished_at)} ({run.duration_s or 0:.1f} s)",
         f"- **Plan:** {run.plan_snapshot.get('_plan', {}).get('title', '')} v"
         f"{run.plan_snapshot.get('_plan', {}).get('version', '')} (sha256 {run.plan_hash[:16]}…)",
         f"- **Command:** `{run.command}`", ""]
    ex = (run.plan_snapshot or {}).get("extension_of")
    if ex:
        L += [f"> **An extension** of the reproduction of {ex.get('target_label')} in “{ex.get('paper_title')}” (run "
              f"{ex.get('run_id')}): it goes beyond the paper and is not part of the reproduction.", ""]
    sc = (run.plan_snapshot or {}).get("sweep_choice")
    if sc:
        L += [f"> **Exploratory variant** of plan {run.plan_snapshot.get('variant_of')}: {sc['label']}: {sc['variant']} "
              f"(as planned: {sc['primary']}). It is not the planned analysis.", ""]
    L += ["## Inputs", ""] + [f"- `{i['path']}` — {i['role']}, v{i['version']}, {i['size_bytes']:,} bytes, sha256 "
                              f"`{i['sha256']}`" for i in run.inputs or []] + [""]
    env = run.environment or {}
    if env:
        L += ["## Environment", "", f"- Python {env.get('python')} on {env.get('platform')}"] + [
            f"- {'scikit-learn' if k == 'sklearn' else k} {v}" for k, v in (env.get("packages") or {}).items()] + [""]
    if run.params:
        L += ["## Parameters", "", "```json", json.dumps(run.params, indent=2, default=str), "```", ""]
    if run.provider:
        L += ["## Language model", "", f"- {run.provider.get('name')} / {run.provider.get('model')}", ""]
    if run.error:
        L += ["## Problem", "", f"**{run.error.get('message', '')}**", "", run.error.get("hint", ""), ""]
    cmp = run.comparison or {}
    if cmp:
        L += ["## Comparison with the paper", "", f"**Verdict: {VERDICT_LABEL.get(cmp.get('verdict'), '')}** — "
                                                    f"{cmp.get('summary', '')}", "", cmp.get("scope", ""), ""]
        tracked = "n_verified" in cmp  # runs made before checked values were recorded have no such column
        origin = {"entered": "entered by reviewer", "pdf": "read from PDF"}
        rows = [[r["label"], r.get("reported_raw", r.get("reported")),
                 None if r.get("computed") is None else round(r["computed"], 6),
                 None if r.get("difference") is None else round(r["difference"], 6),
                 r["tolerance"].get("label", ""), r["status"]]
                + ([origin.get(r.get("origin", "pdf"), ""), "yes" if r.get("verified") else "no"] if tracked else [])
                for r in cmp.get("rows", [])]
        if rows:
            L += [_md_table(["Value", "Reported", "Reproduced", "Difference", "Tolerance", "Status"]
                            + (["Reported value", "Checked against PDF"] if tracked else []), rows), ""]
            if provenance_sentence(cmp):
                L += [provenance_sentence(cmp), ""]
        concl = cmp.get("conclusion")
        if concl:
            from .papers.verdicts import legend_sentence, star_text

            L += ["### Second verdict: the same conclusion as the paper?", "", concl["text"], "",
                  legend_sentence(cmp.get("legend")), ""]
            crow = [[r["label"], r.get("reported_raw", r.get("reported")),
                     None if r.get("computed") is None else round(r["computed"], 6), r["checks"]["sign"],
                     star_text(r["checks"]["reported_stars"]) if r["checks"]["reported_stars"] is not None else "n/a",
                     star_text(r["checks"]["computed_stars"]) if r["checks"]["computed_stars"] is not None else "n/a",
                     None if r["checks"].get("p") is None else f"{r['checks']['p']:.3g}", r["checks"]["conclusion"]]
                    for r in cmp.get("rows", []) if r.get("checks")]
            L += [_md_table(["Coefficient", "Paper", "Reproduced", "Sign", "Stars in the paper", "Stars in this run",
                             "p", "Conclusion"], crow), ""]
        if cmp.get("causes"):
            L += ["### Possible causes of discrepancies (inferred)", ""] + [
                f"- **{c['title']}** — {c['detail']}" for c in cmp["causes"]] + [""]
    interp = run.interpretation or {}
    if interp.get("headline"):
        L += ["## Summary of results (generated from the numbers below)", "", interp["headline"], ""] + [
            f"- {f}" for f in interp.get("findings", [])] + [""]
        if interp.get("not_shown"):
            L += ["**What this does not show:** " + " ".join(interp["not_shown"]), ""]
    outs = run.outputs or {}
    for m in outs.get("metrics", []):
        if not any(line.startswith("## Metrics") for line in L):
            L += ["## Metrics", ""]
        val = m["value"]
        L.append(f"- {m['name']}: {val:.4g}" if isinstance(val, float) else f"- {m['name']}: {val}")
    if outs.get("metrics"):
        L.append("")
    for t in outs.get("tables", []):
        L += [f"## {t['title']}", "", _md_table(t["columns"], t["rows"]), ""]
        if t.get("note"):
            L += [f"_{t['note']}_", ""]
    if outs.get("steps"):
        L += ["## Data preparation steps", ""] + [f"- {s['step']} → {s['rows']:,} rows" for s in outs["steps"]] + [""]
    warns = (outs.get("warnings") or []) + (interp.get("caveats") or [])
    if warns or run.limitations:
        L += ["## Limitations and warnings", ""] + [f"- {w}" for w in dict.fromkeys(list(run.limitations or []) +
                                                                                   warns)] + [""]
    if run.citations:
        L += ["## Sources", ""] + [
            f"- {('p. ' + str(c['page'])) if c.get('page') else c.get('file_name', '')}"
            f"{(' line ' + str(c['line'])) if c.get('line') else ''}: “{c.get('quote', '')[:200]}”"
            for c in run.citations] + [""]
    if run.code_origin == "uploaded":
        L += ["## How to rerun the authors' code", "",
              "1. Use a folder with `code/` (the authors' files, included in the zip) and `inputs/` holding the data "
              "file listed above (included when you export with inputs; check its sha256 hash).",
              "2. Install Python with the package versions listed under Environment.",
              f"3. From that folder, run `{run.command}`. In the app it ran in a container with no network, where "
              "only `outputs/` was writable.", ""]
        return "\n".join(L)
    L += ["## How to reproduce this run", "",
          f"1. Create a folder with `{script_name(run)}` (included) and an `inputs/` folder containing the input files "
          "listed above (check the sha256 hashes).",
          "2. Install Python with the package versions listed under Environment.",
          f"3. Run `python {script_name(run)}`. Outputs are written to `outputs/`.", ""]
    return "\n".join(L)


def run_bundle(db: Session, run: Run, include_inputs: bool = False) -> bytes:
    project = db.get(Project, run.project_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        _write_run(z, db, run, project, prefix="", include_inputs=include_inputs)
    return buf.getvalue()


VERIFY_FINGERPRINT = '''"""Recompute the fingerprint of every commitment record in this folder."""
import glob
import hashlib
import json

for path in sorted(glob.glob("commitment_*.json")):
    with open(path, encoding="utf-8") as f:
        record = json.load(f)["record"]
    body = {k: v for k, v in record.items() if k != "fingerprint"}
    got = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=True, separators=(", ", ": "),
                                    default=str).encode()).hexdigest()
    print(path, "unchanged" if got == record.get("fingerprint") else "CHANGED since it was committed")
'''


def _write_run(z: zipfile.ZipFile, db: Session, run: Run, project: Project, prefix: str,
               include_inputs: bool) -> None:
    if run.code_origin == "uploaded":
        z.writestr(prefix + "README.txt", "This run used code supplied with the paper: the authors' files are in "
                   f"code/. To rerun it, see run_summary.md (command: {run.command}).\n")
        for i in run.inputs or []:  # the authors' code files are part of what ran, so they are always included
            sf = db.get(StoredFile, i["file_id"]) if str(i.get("path", "")).startswith("code/") else None
            if sf and file_path(sf).exists():
                z.write(file_path(sf), prefix + i["path"])
    else:
        z.writestr(prefix + script_name(run), run.code)
        z.writestr(prefix + "notebook.ipynb", json.dumps(notebook(run), indent=1))
    z.writestr(prefix + "run_summary.md", run_summary(run, project))
    if run.logs:  # for the authors' own code, the printed output is where the numbers are
        z.writestr(prefix + "logs.txt", run.logs)
    record = run.to_dict(full=True)
    record.pop("code", None)
    z.writestr(prefix + "run_record.json", json.dumps(record, indent=1, default=str))
    out_dir = run_output_dir(run.project_id, run.id)
    if out_dir.exists():
        for p in sorted(out_dir.rglob("*")):
            if p.is_file() and not p.is_symlink():  # outputs are copied without links; never follow one here either
                z.write(p, prefix + "outputs/" + str(p.relative_to(out_dir)))
    if include_inputs:
        for i in run.inputs or []:
            if run.code_origin == "uploaded" and str(i.get("path", "")).startswith("code/"):
                continue  # already written above
            sf = db.get(StoredFile, i["file_id"])
            if sf and file_path(sf).exists():
                z.write(file_path(sf), prefix + i["path"])


def project_bundle(db: Session, project: Project, include_files: bool = True) -> bytes:
    buf = io.BytesIO()
    files = list(db.scalars(select(StoredFile).where(StoredFile.project_id == project.id)))
    plans = list(db.scalars(select(Plan).where(Plan.project_id == project.id)))
    runs = list(db.scalars(select(Run).where(Run.project_id == project.id)))
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        manifest = {"exported_at": iso(utcnow()), "app": settings.app_name, "project": project.to_dict(),
                    "files": [f.to_dict() for f in files], "plans": [p.to_dict() for p in plans],
                    "runs": [r.to_dict(full=False) for r in runs]}
        z.writestr("manifest.json", json.dumps(manifest, indent=1, default=str))
        if include_files:
            for f in files:
                if f.stored_path and file_path(f).exists():
                    z.write(file_path(f), f"files/{f.role}/v{f.version}_{f.original_name}")
        for kind, name in [("paper_walkthrough", "walkthrough.json"), ("data_profile", "data_profile.json")]:
            a = db.scalar(select(Artifact).where(Artifact.project_id == project.id, Artifact.kind == kind)
                          .order_by(Artifact.version.desc()).limit(1))
            if a:
                z.writestr(name, json.dumps(a.data, indent=1, default=str))
        g = db.scalar(select(Artifact).where(Artifact.project_id == project.id, Artifact.kind == "paper_guide")
                      .order_by(Artifact.version.desc()).limit(1))
        if g:
            z.writestr("replication_guide.md", guide_markdown(g.data, project.title))
        wt = db.scalar(select(Artifact).where(Artifact.project_id == project.id, Artifact.kind == "paper_walkthrough")
                       .order_by(Artifact.version.desc()).limit(1))
        if wt:
            z.writestr("walkthrough.md", walkthrough_markdown(wt.data))
        for p in plans:
            z.writestr(f"plans/{p.id}_v{p.version}.json", json.dumps(p.to_dict(), indent=1, default=str))
        for r in runs:
            _write_run(z, db, r, project, prefix=f"runs/{r.id}/", include_inputs=False)
        from .report import build_report, report_markdown  # local import: report reads plans and runs too

        z.writestr("report.md", report_markdown(build_report(db, project)))
        from .commitments import FINGERPRINT_HOW, NOT_PROOF, all_commitments, full_record

        cs = all_commitments(db, project.id)
        for c in cs:  # whole records, so their fingerprints can be checked outside the app
            z.writestr(f"commitments/commitment_{c['id']}.json", json.dumps(full_record(c), indent=1, default=str))
        if cs:
            z.writestr("commitments/README.txt", "Pre-commitment records of this project. Each fingerprint is the "
                       + FINGERPRINT_HOW + ", taken over the \"record\" object. To check them all: "
                       "python verify_fingerprint.py (in this folder).\n\n" + NOT_PROOF + "\n")
            z.writestr("commitments/verify_fingerprint.py", VERIFY_FINGERPRINT)
        notes = list(db.scalars(select(Note).where(Note.project_id == project.id).order_by(Note.created_at)))
        if notes:
            z.writestr("notes.md", notes_markdown(notes, project.title))
    return buf.getvalue()


def notes_markdown(notes: list, title: str) -> str:
    """The researcher's notes, oldest first, with what each one is about."""
    L = [f"# Research notes — {title}", "", "Written by the researcher. Not generated, and not checked by the app.", ""]
    for n in notes:
        about = f" — about {n.ref_kind} “{n.ref_label}” ({n.ref_id})" if n.ref_kind else ""
        edited = (n.updated_at and n.created_at and (n.updated_at - n.created_at).total_seconds() > 2)
        when = iso(n.created_at)[:16].replace("T", " ") + " UTC"
        if edited:
            when += f" (edited {iso(n.updated_at)[:16].replace('T', ' ')} UTC)"
        # Quote the body so a line starting with "#" in a note can't pose as a heading.
        L += [f"## {when}{about}", ""] + [f"> {line}" if line else ">" for line in n.body.split("\n")] + [""]
    return "\n".join(L)


def walkthrough_markdown(wt: dict) -> str:
    L = [f"# Research walkthrough — {wt.get('title', '')}", "",
         "Evidence labels: " + "; ".join(f"**{v}**" for v in EVIDENCE_LABEL.values()), ""]
    for t in wt.get("topics", []):
        L += [f"## {t['title']}", "", f"_{t['description']}_", ""]
        if not t["items"]:
            L += ["- (nothing found in the paper)", ""]
        for it in t["items"]:
            L.append(f"- [{EVIDENCE_LABEL.get(it['evidence'], it['evidence'])}] {it['text']}")
            for s in it.get("sources", [])[:2]:
                where = f"p. {s['page']}" if s.get("page") else f"{s.get('file_name')} line {s.get('line')}"
                L.append(f"  - {where}: “{s.get('quote', '')[:240]}”")
            if it.get("note"):
                L.append(f"  - Note: {it['note']}")
            if it.get("resolution"):
                L.append(f"  - Resolved by supplementary material: {it['resolution']['text']}")
        L.append("")
    if wt.get("variables"):
        L += ["## Variables", "", _md_table(["Name", "Label", "Role", "Evidence"],
                                            [[v["name"], v["label"], v["role"], EVIDENCE_LABEL.get(v["evidence"])]
                                             for v in wt["variables"]]), ""]
    return "\n".join(L)
