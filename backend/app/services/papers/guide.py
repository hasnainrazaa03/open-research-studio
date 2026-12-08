"""Ordered, editable replication guide.

Each step distinguishes where its instructions come from (stated / supplement / inferred / missing),
has a status (ready / needs_decision / blocked), optional code, an expected output and a check.
Users can edit, reorder, add, delete and mark steps as reviewed; edits are saved as new guide versions.
"""
from __future__ import annotations

import re

from .document import source_for_sentence
from .reproduction import draft_sample

STAGES = [
    {"key": "materials", "title": "Gather materials"},
    {"key": "environment", "title": "Set up the environment"},
    {"key": "data_prep", "title": "Prepare the data"},
    {"key": "analysis", "title": "Run the analyses"},
    {"key": "outputs", "title": "Check the outputs"},
]


def _find(document: dict, pattern: str) -> list[dict]:
    return [s for s in document["sentences"] if re.search(pattern, s["text"], re.I)]


def _expected_n(sent: dict | None) -> str | None:
    if not sent:
        return None
    m = re.search(r"(leaves|leaving|remain(?:ing|s)?|resulting in|includes|final[^.]{0,40}?)\s+(\d[\d,]*)\s+"
                  r"(respondents|observations|participants|individuals|households|students|cases|rows)", sent["text"], re.I)
    return f"{m.group(2)} {m.group(3)}" if m else None


def build_guide(document: dict, walkthrough: dict, profile: dict | None, code_hits: list[dict],
                materials: dict, targets: list[dict]) -> dict:
    steps: list[dict] = []

    def add(stage: str, title: str, instructions: str, evidence: str, sources: list[dict] | None = None, *,
            code: str = "", code_evidence: str = "", expected: str = "", check: str = "", status: str = "ready",
            decision: dict | None = None, note: str = "") -> None:
        steps.append({"id": f"g{len(steps) + 1}", "stage": stage, "title": title, "instructions": instructions,
                      "evidence": evidence, "sources": sources or [], "code": code, "code_evidence": code_evidence,
                      "expected_output": expected, "check": check, "status": status, "decision": decision,
                      "note": note, "reviewed": False, "origin": "system", "edited": False})

    paper_src = {"kind": "paper", "file_id": document["file_id"], "file_name": document["file_name"], "page": 1,
                 "section": "", "quote": document["title"]}
    # ---- Materials ----
    add("materials", "Obtain the paper", f"Use the uploaded PDF “{document['title']}” ({document['n_pages']} pages).",
        "stated", [paper_src], check="You can open the PDF and find every table and figure you plan to reproduce.")
    data_sents = _find(document, r"data (come|are drawn|were collected|are from)|dataset|survey extract|"
                                 r"public(ly)? (available|extract)")
    avail = _find(document, r"(data|code).{0,40}(available|provided|supplementary|repository|replication)")
    data = materials.get("data")
    if data:
        ov = (profile or {}).get("overview", {})
        add("materials", "Obtain the data",
            f"Use the uploaded file {data['name']} ({ov.get('n_rows', '?'):,} rows × {ov.get('n_columns', '?')} columns; "
            f"sha256 {data.get('sha256', '')[:12]}…). " + (f"The paper describes the source: “{data_sents[0]['text']}”"
                                                         if data_sents else ""),
            "stated" if data_sents else "supplement",
            [source_for_sentence(document, s) for s in (data_sents[:1] + avail[:1])],
            check="Row counts and variable names match the paper's description (see the data profile).")
    else:
        add("materials", "Obtain the data",
            ("The paper describes the data as: “" + data_sents[0]["text"] + "” " if data_sents else
             "The paper does not clearly say where the data come from. ") +
            "No dataset has been uploaded to this project. Download the data from the source named in the paper and "
            "add it under Materials.", "missing" if not data_sents else "stated",
            [source_for_sentence(document, s) for s in (data_sents[:1] + avail[:1])], status="blocked",
            check="The file contains the variables named in the paper.")
    code_files = materials.get("code", [])
    if code_files:
        names = ", ".join(c["name"] for c in code_files)
        add("materials", "Obtain the analysis code",
            f"Supplementary code is available: {names}. It is shown for reference; uploaded code is only executed "
            "inside an isolated container.", "supplement",
            [{"kind": "code", "file_id": c["file_id"], "file_name": c["name"], "line": 1, "quote": c["name"]}
             for c in code_files[:3]])
    else:
        add("materials", "Obtain the analysis code",
            "No analysis code is attached. " + ("The paper says code is available: “" + avail[0]["text"] + "” Obtain "
                                                "it and add it under Materials. " if avail else "") +
            "Without code, the steps below are rebuilt from the paper's text and include inferred choices.",
            "missing", [source_for_sentence(document, s) for s in avail[:1]],
            status="blocked" if avail else "ready")
    if materials.get("codebook"):
        cb = materials["codebook"]
        add("materials", "Use the codebook", f"Variable definitions are taken from {cb['name']} where the paper is "
                                             "silent.", "supplement",
            [{"kind": "supplement", "file_id": cb["file_id"], "file_name": cb["name"], "line": 1, "quote": cb["name"]}])

    # ---- Environment ----
    sw = _find(document, r"\b(python|stata|spss|sas|matlab|statsmodels|R version|in R\b|lme4|tidyverse)\b")
    imports = sorted({re.sub(r"^\s*(import|from)\s+([\w]+).*$", r"\2", h["code"]) for h in code_hits
                      if h["kind"] == "software" and re.match(r"^\s*(import|from)", h["code"])})
    lang = "Python"
    if sw and re.search(r"\bstata\b", sw[0]["text"], re.I):
        lang = "Stata"
    elif sw and re.search(r"\bR\b", sw[0]["text"]):
        lang = "R"
    pkgs = [p for p in imports if p not in {"sys", "os", "json", "pathlib", "re", "math"}] or ["pandas", "numpy",
                                                                                             "statsmodels"]
    pip = " ".join("scikit-learn" if p == "sklearn" else p for p in pkgs)
    instr = (f"The paper reports using {lang}: “{sw[0]['text']}” " if sw else
             "The paper does not report its software. ")
    if lang != "Python":
        instr += ("This workbench reproduces analyses in Python; small numerical differences from "
                  f"{lang} are possible (inferred). ")
    instr += "Create an isolated Python environment and install the packages below."
    add("environment", "Install software", instr, "stated" if sw else ("supplement" if imports else "inferred"),
        [source_for_sentence(document, s) for s in sw[:1]] +
        [{"kind": "code", "file_id": h["file_id"], "file_name": h["file_name"], "line": h["line"], "quote": h["code"]}
         for h in code_hits if h["kind"] == "software"][:2],
        code=f"python -m venv .venv\nsource .venv/bin/activate\npip install {pip}",
        code_evidence="supplement" if imports else "inferred",
        expected="The packages import without errors.",
        check="Run: python -c \"import " + ", ".join(pkgs[:4]) + "\"",
        note="Package versions are not reported in the paper; record the versions you use." if sw else "")
    size_mb = (profile or {}).get("overview", {}).get("memory_mb")
    add("environment", "Hardware and access",
        "The paper does not mention special hardware, compute time or credentials. "
        + (f"The dataset uses about {size_mb} MB in memory, so a standard laptop is sufficient." if size_mb else
           "For tabular survey analyses a standard laptop is usually sufficient."),
        "inferred", [], note="Inferred from the data size and the methods described.")

    # ---- Data preparation ----
    sample = draft_sample(document, walkthrough, profile, code_hits)
    final_sent = next((s for s in _find(document, r"final (analytic )?sample|analytic sample (includes|of|contains)")),
                      None)
    for f in sample["filters"]:
        src = f["sources"][0] if f["sources"] else None
        sent = next((s for s in document["sentences"] if src and s["text"] == src.get("quote")), None)
        exp = _expected_n(sent)
        add("data_prep", f.get("description", ""), f"The paper states: “{src['quote']}”" if src else f.get("description", ""),
            f["evidence"], f["sources"],
            code=f"df = df[df[{f['column']!r}].between({f['value'][0]}, {f['value'][1]})]" if f["op"] == "between"
            else "", code_evidence="inferred",
            expected=f"{exp} remain (stated in the paper)." if exp else "",
            check=f"len(df) == {exp.split()[0]}" if exp else "Record the number of rows remaining.")
    dn = sample["dropna"]
    add("data_prep", "Handle missing values",
        (f"The paper states: “{dn['sources'][0]['quote']}”" if dn["sources"] else
         "The paper does not describe missing-data handling; dropping incomplete rows is assumed."),
        dn["evidence"], dn["sources"],
        code="model_vars = [...]  # outcome, key variables and controls\ndf = df.dropna(subset=model_vars)",
        code_evidence="inferred",
        expected=(f"{_expected_n(final_sent)} in the final analytic sample (stated)." if _expected_n(final_sent)
                  else ""),
        check="Compare the row count with the paper's reported sample size.",
        status="ready" if dn["sources"] else "needs_decision")
    for t in sample["transforms"]:
        add("data_prep", f"Transform {t['column']}", f"The paper states: “{t['sources'][0]['quote']}”"
            if t["sources"] else t["description"], t["evidence"], t["sources"],
            code=f"df[{t['new_column']!r}] = np.log(df[{t['column']!r}])", code_evidence="inferred",
            check=f"No missing or infinite values in {t['new_column']}.")
    for d in sample["decisions"]:
        resolved = d["evidence"] in {"supplement", "stated"}
        chosen = next((o["label"] for o in d["options"] if o["value"] == d["choice"]), d["choice"])
        add("data_prep" if d["kind"] in {"log_zero", "weights"} else "analysis",
            ("Confirm: " if resolved else "Decision needed: ") + d["question"],
            d["rationale"] + f" Current choice: {chosen}.", d["evidence"], d["sources"],
            status="ready" if resolved else "needs_decision",
            decision={"id": d["id"], "options": d["options"], "choice": d["choice"]},
            note="Resolved by the supplementary code." if d["evidence"] == "supplement" else
            ("The paper does not settle this; the choice affects the results." if not resolved else ""))

    # ---- Analyses (one per detected target) ----
    methods = _find(document, r"regress|OLS|least squares|logit|probit|linear probability|t-test|compare mean")
    for t in targets:
        if t["kind"] == "table" and t.get("classification") == "regression":
            rows = t["table"]["rows"]
            vals = "; ".join(f"{r['label']}: " + ", ".join(v["raw"] for v in r["values"]) for r in rows
                             if r["kind"] == "value")[:400]
            add("analysis", f"Reproduce {t['label']}: {t['title']}",
                "Estimate the models described in the methods section: " +
                (" ".join(f"“{s['text']}”" for s in methods[:2]) if methods else "(the paper does not describe the "
                                                                                 "model clearly)"),
                "stated" if methods else "missing", [source_for_sentence(document, s) for s in methods[:2]],
                code="import statsmodels.formula.api as smf\nfit = smf.ols('outcome ~ key_variable + controls', "
                     "data=df).fit(cov_type='HC1')\nprint(fit.summary())",
                code_evidence="inferred",
                expected=f"Values printed in {t['label']} (p. {t['page']}): {vals}",
                check="Coefficients, standard errors, N and R² round to the printed values. Use the Reproduce tab "
                      "to generate the full specification and compare automatically.")
        elif t["kind"] == "table" and t.get("classification") == "descriptive":
            add("analysis", f"Reproduce {t['label']}: {t['title']}",
                f"Recompute the group statistics shown in {t['label']} for the analytic sample.",
                "stated", [{"kind": "paper", "file_id": document["file_id"], "file_name": document["file_name"],
                            "page": t["page"], "section": "", "quote": f"{t['label']}. {t['title']}"}],
                code="df.groupby(group_column)[variables].agg(['mean', 'median', 'count'])", code_evidence="inferred",
                expected=f"{t.get('n_reported_values', 0)} values printed in {t['label']} (p. {t['page']}).",
                check="Each cell rounds to the printed value.")
        elif t["kind"] == "figure":
            add("analysis", f"Recreate {t['label']}: {t['title']}",
                "Recompute the summary plotted in the figure and draw the same chart.", "stated",
                [{"kind": "paper", "file_id": document["file_id"], "file_name": document["file_name"],
                  "page": t["page"], "section": "", "quote": f"{t['label']}. {t['title']}"}],
                code_evidence="inferred", expected="A chart matching the figure's groups and approximate values.",
                check="Exact plotted values are not printed; compare visually or with values quoted in the text.",
                note="Figures can only be checked approximately unless the values are printed.")
    if not targets:
        add("analysis", "Identify the results to reproduce",
            "No tables or figures were detected in the PDF text. Identify the key results manually.", "missing",
            status="needs_decision")

    # ---- Outputs ----
    add("outputs", "Compare with the paper",
        "For every reproduced number, compare it with the printed value. A value matches when it rounds to the "
        "printed value at the paper's precision; sample sizes must match exactly. Record every mismatch together "
        "with the decisions you made.", "inferred", [],
        check="A results table listing reported value, reproduced value, difference and match status.",
        note="Tolerance rule chosen by the system; you can tighten or loosen it in a reproduction plan.")
    handled = {"standard_errors", "log_zero", "weights", "data_not_uploaded"}
    for t in walkthrough.get("topics", []):
        if t["key"] != "unclear":
            continue
        for it in t["items"]:
            if it.get("check") in handled:
                continue
            short = it["text"].split(". ")[0].rstrip(".")
            add("outputs", f"Unresolved: {short[:110]}", it["text"] + (" " + it["note"] if it.get("note") else ""),
                "missing", it.get("sources", []), status="assumption" if not it.get("resolution") else "ready")

    order = {s["key"]: i for i, s in enumerate(STAGES)}
    steps.sort(key=lambda s: order[s["stage"]])
    for i, s in enumerate(steps, start=1):
        s["id"] = f"g{i}"
    return summarize({"stages": STAGES, "steps": steps})


def summarize(guide: dict) -> dict:
    steps = guide["steps"]
    guide["summary"] = {
        "n_steps": len(steps),
        "by_evidence": {e: sum(1 for s in steps if s["evidence"] == e) for e in
                        ("stated", "supplement", "inferred", "missing", "user")},
        "needs_decision": sum(1 for s in steps if s["status"] == "needs_decision"),
        "assumptions": sum(1 for s in steps if s["status"] == "assumption"),
        "blocked": sum(1 for s in steps if s["status"] == "blocked"),
        "reviewed": sum(1 for s in steps if s.get("reviewed")),
    }
    guide["blockers"] = [{"step_id": s["id"], "title": s["title"], "instructions": s["instructions"]}
                         for s in steps if s["status"] == "blocked"]
    return guide


ALLOWED_STEP_FIELDS = {"title", "instructions", "code", "expected_output", "check", "status", "reviewed", "stage",
                       "note", "evidence", "sources", "code_evidence", "decision", "id", "origin", "edited"}


def apply_edits(old: dict, new_steps: list[dict]) -> dict:
    """Validate user-edited steps. User-authored or edited text is labeled as such."""
    old_by_id = {s["id"]: s for s in old.get("steps", [])}
    stages = {s["key"] for s in STAGES}
    out = []
    for raw in new_steps[:300]:
        s = {k: v for k, v in raw.items() if k in ALLOWED_STEP_FIELDS}
        prev = old_by_id.get(s.get("id"))
        if s.get("stage") not in stages:
            s["stage"] = "analysis"
        if s.get("status") not in {"ready", "needs_decision", "blocked", "assumption"}:
            s["status"] = "ready"
        for f in ("title", "instructions", "code", "expected_output", "check", "note"):
            s[f] = str(s.get(f, "") or "")[:8000]
        if prev is None:
            s.update({"origin": "user", "evidence": "user", "sources": [], "code_evidence": "user", "edited": True})
        else:
            changed = any(s.get(f) != prev.get(f) for f in ("title", "instructions", "code", "expected_output",
                                                            "check"))
            s["origin"] = prev.get("origin", "system")
            s["evidence"] = prev.get("evidence")
            s["sources"] = prev.get("sources", [])
            s["code_evidence"] = "user" if s["code"] != prev.get("code") else prev.get("code_evidence", "")
            s["edited"] = prev.get("edited", False) or changed
        # Decisions: options come from the system's version, never the client; a changed choice is the user's.
        pd = (prev or {}).get("decision")
        if pd:
            nd = s.get("decision") or {}
            values = {o["value"] for o in pd.get("options", [])}
            choice = nd.get("choice") if nd.get("choice") in values else pd.get("choice")
            s["decision"] = {"id": pd["id"], "options": pd.get("options", []), "choice": choice,
                             "user_set": bool(pd.get("user_set")) or choice != pd.get("choice")}
        else:
            s["decision"] = None
        s["reviewed"] = bool(s.get("reviewed"))
        out.append(s)
    seen = set()
    for i, s in enumerate(out, start=1):
        if not s.get("id") or s["id"] in seen:
            s["id"] = f"u{i}"
        seen.add(s["id"])
    return summarize({"stages": STAGES, "steps": out})


def guide_markdown(guide: dict, title: str) -> str:
    label = {"stated": "Stated in paper", "supplement": "From supplementary materials/code", "inferred": "Inferred",
             "missing": "Missing/unclear", "user": "Written by you"}
    lines = [f"# Replication guide — {title}", "",
             "Generated by Open Research Studio. Evidence labels show where each instruction comes from.", ""]
    for st in STAGES:
        steps = [s for s in guide["steps"] if s["stage"] == st["key"]]
        if not steps:
            continue
        lines += [f"## {st['title']}", ""]
        for s in steps:
            flag = {"needs_decision": " — DECISION NEEDED", "blocked": " — BLOCKED",
                    "assumption": " — ASSUMPTION TO RECORD"}.get(s["status"], "")
            lines += [f"### {s['title']}{flag}", f"*{label.get(s['evidence'], s['evidence'])}*"
                      + (" · edited" if s.get("edited") else "") + (" · reviewed" if s.get("reviewed") else ""), "",
                      s["instructions"], ""]
            if s.get("code"):
                lines += ["```", s["code"], "```", ""]
            if s.get("expected_output"):
                lines += [f"**Expected output:** {s['expected_output']}", ""]
            if s.get("check"):
                lines += [f"**Check:** {s['check']}", ""]
            for src in s.get("sources", [])[:3]:
                where = f"p. {src['page']}" if src.get("page") else f"{src.get('file_name')} line {src.get('line')}"
                lines.append(f"> {where}: “{src.get('quote', '')[:300]}”")
            lines.append("")
    return "\n".join(lines)
