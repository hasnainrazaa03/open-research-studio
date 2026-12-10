"""Reproduction of a single reported result (table / figure), as a reviewable plan.

Flow: detect targets from captions -> draft a spec (sample construction, model or summary, researcher
decisions, reported values to compare) -> user reviews/edits/approves -> generated code runs in the sandbox ->
reproduced values are compared with the paper's reported values using explicit tolerances.

Everything in a drafted spec carries an evidence label: stated (with page quote), supplement (code/codebook
line), inferred (system choice, with rationale) or missing.
"""
from __future__ import annotations

import math
import re
from difflib import SequenceMatcher

from ..execution.codegen import PRELUDE, comment, header, lit, safe_idents
from ..execution.second_way import call, section
from .document import source_for_sentence
from .tables import parse_table, split_panels  # table parsing lives in tables.py; re-exported for callers and tests

STOP = {"the", "a", "an", "of", "in", "on", "and", "or", "to", "for", "with", "by", "mean", "median", "years",
        "share", "percent", "rate", "number", "respondents", "household", "is", "at", "least"}


def detect_targets(document: dict) -> list[dict]:
    targets = []
    for cap in document.get("captions", []):
        parts: list[tuple[dict, dict | None]] = []
        base = {"id": cap["id"], "kind": cap["kind"], "label": cap["label"], "title": cap["title"],
                "page": cap["page"], "note": cap.get("note", ""), "file_id": document["file_id"]}
        if cap["kind"] == "table":
            parsed = parse_table(cap)
            panels = split_panels(parsed)
            if panels:
                # Panels stack different outcomes under the same column numbers: each is its own result.
                for name, sub in panels:
                    m = re.match(r"panel\s+([A-Z0-9]{1,2})\b[:.\s-]*(.*)$", name, re.I)
                    letter, rest = (m.group(1).upper(), m.group(2).strip()) if m else (name, "")
                    first_page = next((r["page"] for r in sub["rows"] if r.get("panel") == name and r.get("page")),
                                      cap["page"])
                    parts.append(({**base, "id": f"{cap['id']}-panel-{letter.lower()}",
                                   "label": f"{cap['label']}, Panel {letter}",
                                   "title": f"{cap['title']} — {rest}" if rest else cap["title"],
                                   "page": first_page}, sub))
            else:
                parts.append((base, parsed))
        else:
            parts.append((base, None))
        for t, parsed in parts:
            targets.append(_target(t, cap, parsed))
    return targets


def _target(t: dict, cap: dict, parsed: dict | None) -> dict:
    if parsed is not None:
        t["table"] = parsed
        t["classification"] = parsed["classification"]
        t["n_reported_values"] = sum(1 for r in parsed["rows"] if r["kind"] == "value"
                                     for c in r["values"] if c.get("value") is not None)
        if cap.get("continued_on"):
            t["continued_on"] = cap["continued_on"]
    else:
        t["classification"] = "figure"
        t["n_reported_values"] = 0
    t["supported"] = t["classification"] in {"regression", "descriptive", "figure"}
    stats_cols = (t.get("table") or {}).get("layout") == "statistics_in_columns"
    t["support_note"] = {
        "regression": "Regression table: models are re-estimated and coefficients, standard errors, N and "
                      "R² are compared with the printed values.",
        "descriptive": "Summary statistics table: each variable's statistics are recomputed on the whole sample "
                       "and compared cell by cell." if stats_cols else
                       "Descriptive table: group statistics are recomputed and compared cell by cell.",
        "correlation": "Correlation matrix: recomputing correlations is not supported yet. The table is shown "
                       "so you can read it next to the paper.",
        "model_output": "Model estimates (for example variance components, path coefficients or fit statistics): "
                        "this layout cannot be reproduced automatically yet. The table is shown so you can read it "
                        "next to the paper.",
        "figure": "Figure: the plotted summary is recomputed. Values read from a figure must be entered by "
                  "you, otherwise the comparison cannot be checked.",
    }.get(t["classification"], "This table's layout was not recognized; it cannot be reproduced automatically.")
    return t


# ------------------------------------------------------------------------------------------------
# Spec drafting
# ------------------------------------------------------------------------------------------------

def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", s.lower().replace("-", " ")) if w not in STOP and len(w) > 2}


def _match_variable(label: str, variables: list[dict], columns: list[str]) -> str | None:
    lw = _words(label)
    best, best_score = None, 0.0
    for v in variables:
        if v.get("in_data") is False:
            continue
        cand = _words(v["label"]) | _words(v["name"].replace("_", " "))
        if v.get("codebook"):
            cand |= _words(v["codebook"])
        overlap = len(lw & cand)
        score = overlap + SequenceMatcher(None, label.lower(), v["label"].lower()).ratio()
        if overlap and score > best_score:
            best, best_score = v["name"], score
    if best:
        return best
    for c in columns:
        if c.lower() in label.lower().replace(" ", "_"):
            return c
    return None


def _col_info(profile: dict | None, name: str) -> dict:
    for c in (profile or {}).get("columns", []):
        if c["name"] == name:
            return c
    return {}


def _src(document: dict, sent: dict | None) -> list[dict]:
    return [source_for_sentence(document, sent)] if sent else []


def _code_src(hit: dict) -> dict:
    return {"kind": "code", "file_id": hit["file_id"], "file_name": hit["file_name"], "line": hit["line"],
            "quote": hit["code"]}


def tolerance_for(decimals: int, kind: str) -> dict:
    if kind == "n":
        return {"type": "abs", "value": 0, "label": "exact match"}
    half = 0.5 * 10 ** (-decimals)
    return {"type": "abs", "value": round(half + 1e-12, 12),
            "label": f"rounds to the printed value (±{half:g})"}


def draft_sample(document: dict, walkthrough: dict, profile: dict | None, code_hits: list[dict]) -> dict:
    sentences = document["sentences"]
    cols = [c["name"] for c in (profile or {}).get("columns", [])]
    filters, transforms, decisions = [], [], []
    for s in sentences:
        m = re.search(r"aged (\d{1,3})\s*(?:to|-|–|and|through)\s*(\d{1,3})", s["text"], re.I)
        age_col = next((c for c in cols if c.lower() == "age"), None)
        if m and age_col and not any(f["column"] == age_col for f in filters):
            filters.append({"id": f"f{len(filters) + 1}", "column": age_col, "op": "between",
                            "value": [int(m.group(1)), int(m.group(2))],
                            "description": f"Keep rows with {age_col} between {m.group(1)} and {m.group(2)}",
                            "evidence": "stated", "sources": _src(document, s),
                            "note": "The filter is stated in the paper; its translation into code is the system's."})
    miss_sent = next((s for s in sentences if re.search(r"(exclude|drop|omit).{0,60}missing", s["text"], re.I)), None)
    dropna = {"enabled": True, "evidence": "stated" if miss_sent else "inferred", "sources": _src(document, miss_sent),
              "description": "Drop rows with missing values in any variable used by the model"
                             + ("" if miss_sent else " (assumed: the paper does not describe missing-data handling)")}

    # Log transformations of named variables
    variables = walkthrough.get("variables", [])
    for s in sentences:
        if not re.search(r"log-?transform|\blog(arithm)? of\b|\bnatural log\b|\blog\(", s["text"], re.I):
            continue
        for v in variables:
            if v.get("in_data") is False:
                continue
            lbl = v["label"].lower()
            if v["name"] in s["text"] or (lbl and lbl in s["text"].lower()):
                if any(t["column"] == v["name"] for t in transforms):
                    continue
                col = _col_info(profile, v["name"])
                n_zero = (col.get("stats") or {}).get("n_zero", 0) or 0
                n_neg = (col.get("stats") or {}).get("n_negative", 0) or 0
                tr = {"id": f"t{len(transforms) + 1}", "column": v["name"], "op": "log",
                      "new_column": f"log_{v['name']}", "evidence": "stated", "sources": _src(document, s),
                      "description": f"Natural log of {v['name']}"}
                transforms.append(tr)
                if n_zero or n_neg:
                    hit = next((h for h in code_hits if h["kind"] == "filter" and v["name"] in h["code"]
                                and re.search(r">\s*0\b", h["code"])), None)
                    hit1p = next((h for h in code_hits if v["name"] in h["code"] and "log1p" in h["code"]), None)
                    choice, evidence, srcs, why = "drop", "inferred", _src(document, s), (
                        "The paper does not say how zeros were handled. log(0) is undefined, and dropping "
                        "non-positive values is the most common choice when no offset is mentioned.")
                    if hit:
                        choice, evidence, srcs, why = "drop", "supplement", [_code_src(hit)], \
                            "The authors' code drops non-positive values before taking logs."
                    elif hit1p:
                        choice, evidence, srcs, why = "log1p", "supplement", [_code_src(hit1p)], \
                            "The authors' code uses log(1 + x)."
                    decisions.append({
                        "id": f"zero_{v['name']}", "kind": "log_zero", "column": v["name"],
                        "question": f"'{v['name']}' has {n_zero} zero and {n_neg} negative values in the data. "
                                    f"How should they be handled before taking logs?",
                        "options": [{"value": "drop", "label": "Drop rows with values ≤ 0"},
                                    {"value": "log1p", "label": "Use log(1 + x) and keep zeros"}],
                        "choice": choice, "evidence": evidence, "sources": srcs, "rationale": why})

    # Robust standard errors
    se_sent = next((s for s in sentences if re.search(r"standard errors?", s["text"], re.I)), None)
    se = {"type": "nonrobust", "evidence": "inferred", "sources": [],
          "description": "Classical (non-robust) standard errors (assumed: not described in the paper)"}
    if se_sent and re.search(r"robust|heterosk|heterosc|huber|white", se_sent["text"], re.I):
        m = re.search(r"\bHC([0-3])\b", " ".join(s["text"] for s in sentences))
        hit = next((h for h in code_hits if h["kind"] == "standard_errors" and re.search(r"HC[0-3]", h["code"])), None)
        if m:
            se = {"type": f"HC{m.group(1)}", "evidence": "stated", "sources": _src(document, se_sent),
                  "description": f"Robust standard errors (HC{m.group(1)})"}
        else:
            choice = re.search(r"HC[0-3]", hit["code"]).group(0) if hit else "HC1"
            se = {"type": choice, "evidence": "supplement" if hit else "inferred",
                  "sources": [_code_src(hit)] if hit else _src(document, se_sent),
                  "description": f"Robust standard errors ({choice})"}
            decisions.append({
                "id": "se_type", "kind": "se_type", "question": "Which robust standard-error estimator should be used?",
                "options": [{"value": v, "label": v + (" (Stata 'robust' default)" if v == "HC1" else "")}
                            for v in ["HC0", "HC1", "HC2", "HC3"]],
                "choice": choice, "evidence": se["evidence"], "sources": se["sources"],
                "rationale": ("The authors' code specifies this estimator." if hit else
                              "The paper says 'robust' without naming the estimator; HC1 is the most common default.")})
    cl = re.search(r"clustered (?:at the|by) (?:the )?(\w+)", " ".join(s["text"] for s in sentences), re.I)
    if cl and cl.group(1) in cols:
        se = {"type": "cluster", "cluster": cl.group(1), "evidence": "stated", "sources": [],
              "description": f"Standard errors clustered by {cl.group(1)}"}

    # Weights
    weight_col = next((c for c in cols if re.search(r"weight", c, re.I)), None)
    weights = {"column": None, "evidence": "inferred", "sources": [], "description": "Unweighted estimates"}
    if weight_col:
        full = " ".join(s["text"] for s in sentences)
        stated_w = re.search(r"\b(weighted|we (use|apply) the (sampling |survey )?weights?)\b", full, re.I)
        stated_unw = re.search(r"\bunweighted\b", full, re.I)
        code_w = next((h for h in code_hits if h["kind"] == "weights"), None)
        model_line = next((h for h in code_hits if h["kind"] == "model"), None)
        if stated_unw:
            choice, ev, srcs, why = "none", "stated", [], "The paper reports unweighted estimates."
        elif stated_w:
            choice, ev, srcs, why = weight_col, "stated", [], "The paper says estimates are weighted."
        elif code_w:
            choice, ev, srcs, why = weight_col, "supplement", [_code_src(code_w)], "The authors' code uses weights."
        elif model_line:
            choice, ev, srcs, why = "none", "supplement", [_code_src(model_line)], \
                "The authors' model code passes no weights."
        else:
            choice, ev, srcs, why = "none", "inferred", [], \
                "The paper does not say whether estimates are weighted; unweighted is assumed."
        weights = {"column": None if choice == "none" else choice, "evidence": ev, "sources": srcs,
                   "description": "Unweighted estimates" if choice == "none" else f"Weighted by {choice}"}
        decisions.append({"id": "weights", "kind": "weights", "question": f"Should estimates use the weight "
                                                                          f"'{weight_col}'?",
                          "options": [{"value": "none", "label": "Unweighted"},
                                      {"value": weight_col, "label": f"Weighted by {weight_col}"}],
                          "choice": choice, "evidence": ev, "sources": srcs, "rationale": why})
    return {"filters": filters, "transforms": transforms, "dropna": dropna, "standard_errors": se,
            "weights": weights, "decisions": decisions}


def draft_regression(target: dict, document: dict, walkthrough: dict, profile: dict | None) -> tuple[dict, list]:
    variables = walkthrough.get("variables", [])
    cols = [c["name"] for c in (profile or {}).get("columns", [])]
    table = target["table"]
    notes = []
    m = re.search(r"dependent variable is (\w+)", target.get("note", ""), re.I)
    outcome = m.group(1) if m and m.group(1) in cols else next(
        (v["name"] for v in variables if v["role"] == "outcome" and v.get("in_data") is not False), None)
    outcome_ev = "stated" if m else ("inferred" if outcome else "missing")
    controls_sent = next((s for s in document["sentences"] if re.search(r"control variables?|controls (are|include)",
                                                                       s["text"], re.I)), None)
    controls = [v["name"] for v in variables if v["role"] == "control" and v.get("in_data") is not False]
    squared = []
    for s in document["sentences"]:
        for v in controls:
            if re.search(rf"\b{re.escape(v)}\b\)?\s*(and its square|squared)|{re.escape(v)}\s*\^?2", s["text"], re.I):
                squared.append(v)
    note_text = target.get("note", "")
    for v in controls:
        if re.search(rf"\b{re.escape(v)} squared\b", note_text, re.I) and v not in squared:
            squared.append(v)

    key_terms = []
    not_compared: list[dict] = []
    for r in table["rows"]:
        if r["kind"] != "value" or re.search(r"observations|r-?squared|\bN\b|constant|intercept", r["label"], re.I):
            continue
        var = _match_variable(r["label"], variables, cols)
        if var and var != outcome:
            key_terms.append({"row_label": r["label"], "variable": var})
        elif not var:
            notes.append(f"Row '{r['label']}' could not be matched to a column in the data.")
            not_compared.append({"row": r["label"], "n_values": sum(1 for c in r["values"] if c.get("value") is not None)})
    key_vars = [k["variable"] for k in key_terms]

    ncols = len(table["columns"])
    indicator_rows = {r["label"].lower(): [v["raw"].lower() for v in r["values"]] for r in table["rows"]
                      if r["kind"] == "indicator"}
    ctrl_flags = next((v for k, v in indicator_rows.items() if "control" in k), None)
    fe_rows = {k: v for k, v in indicator_rows.items() if "fixed effect" in k}

    categorical = {c["name"] for c in (profile or {}).get("columns", []) if c["kind"] in {"categorical"}}
    models = []
    for i, col in enumerate(table["columns"]):
        with_controls = (ctrl_flags[i] in {"yes", "x", "✓", "✔", "y"}) if ctrl_flags and i < len(ctrl_flags) else True
        terms = list(key_vars)
        if with_controls:
            for v in controls:
                if v not in terms and v != outcome:
                    terms.append(v)
        for k, flags in fe_rows.items():
            fe_var = _match_variable(k.replace("fixed effects", ""), variables, cols)
            on = i < len(flags) and flags[i] in {"yes", "x", "✓", "✔", "y"}
            if fe_var and on and fe_var not in terms:
                terms.append(fe_var)
            if fe_var and not on and fe_var in terms and not with_controls:
                terms.remove(fe_var)
        models.append({"name": col if col.startswith("(") else f"({i + 1})", "terms": terms,
                       "squared": [v for v in squared if v in terms],
                       "categorical": [v for v in terms if v in categorical],
                       "description": (f"{col} · " if not re.match(r"^\(\d+\)$|^Column \d+$", col) else "")
                                      + ("Key variable only" if not with_controls else "With controls")})
    if not ctrl_flags and ncols > 1:
        notes.append("The table does not indicate which columns include controls; all columns use the full "
                     "specification. Edit the models if this is wrong.")

    model_type = "ols"
    full = " ".join(s["text"] for s in document["sentences"]) + " " + target["title"]
    if re.search(r"\blogit\b|logistic regression", full, re.I) and not re.search(r"linear probability", full, re.I):
        model_type = "logit"
    # Estimators this workbench cannot run: say so, since their coefficients will not match OLS or logit ones.
    context = f"{target.get('title', '')} {target.get('note', '')}"
    unsupported = [name for rx, name in [
        (r"\bprobit\b", "probit"), (r"\b2SLS\b|two[- ]stage least squares|instrumental variables?|\bIV\b", "two-stage least squares (IV)"),
        (r"\btobit\b", "tobit"), (r"\bpoisson\b", "Poisson"), (r"negative binomial", "negative binomial"),
        (r"random[- ]effects?|multilevel|mixed[- ]effects?|hierarchical linear", "multilevel / random effects"),
        (r"\bhazard|\bcox\b", "survival (hazard)"), (r"\bGMM\b", "GMM"), (r"quantile regression", "quantile"),
        (r"ordered (logit|probit)", "ordered logit/probit")] if re.search(rx, context, re.I)]
    if unsupported:
        notes.append(f"The table reports {', '.join(unsupported)} estimates. This workbench estimates OLS or logit only, "
                     "so these coefficients are not expected to match the printed ones; treat a run as an "
                     "approximation, or reproduce a different result.")
    subgroups = [c for c in table["columns"] if re.search(r"\b(men|women|male|female|boys|girls|urban|rural)\b", c, re.I)]
    if subgroups:
        notes.append(f"The columns are headed {', '.join(dict.fromkeys(subgroups))}: the paper estimates them on separate "
                     "samples. This plan uses the same sample for every model, so add a filter to the sample and "
                     "compare one group at a time.")

    comparisons = []
    for r in table["rows"]:
        if r["kind"] != "value":
            continue
        label = r["label"]
        is_n = re.search(r"^observations$|^N$|number of observations", label, re.I)
        is_r2 = re.search(r"r-?squared|^r2$|r²", label, re.I)
        var = next((k["variable"] for k in key_terms if k["row_label"] == label), None)
        for i, cell in enumerate(r["values"]):
            if cell["value"] is None or i >= len(models):
                continue
            mname = models[i]["name"]
            if is_n:
                key, kind, name = f"n:{mname}", "n", f"Observations, column {mname}"
            elif is_r2:
                key, kind, name = f"r2:{mname}", "r2", f"R-squared, column {mname}"
            elif var:
                key, kind, name = f"coef:{mname}:{var}", "coef", f"{label} coefficient, column {mname}"
            else:
                continue
            comparisons.append({"id": f"c{len(comparisons) + 1}", "label": name, "key": key, "kind": kind,
                                "reported": cell["value"], "reported_raw": cell["raw"], "stars": cell.get("stars", 0),
                                "tolerance": tolerance_for(cell["decimals"], kind), "evidence": "stated",
                                "source": {"page": r.get("page", target["page"]), "label": target["label"],
                                           "row": label, "col": i}})
            if var and r.get("se") and i < len(r["se"]) and r["se"][i]["value"] is not None:
                se = r["se"][i]
                comparisons.append({"id": f"c{len(comparisons) + 1}", "label": f"{label} standard error, column "
                                                                                 f"{mname}",
                                    "key": f"se:{mname}:{var}", "kind": "se", "reported": se["value"],
                                    "reported_raw": se["raw"], "tolerance": tolerance_for(se["decimals"], "se"),
                                    "evidence": "stated",
                                    "source": {"page": r.get("page", target["page"]), "label": target["label"],
                                               "row": label, "col": i, "line": "se"}})
    analysis = {
        "type": "regression", "model": model_type, "outcome": outcome, "outcome_evidence": outcome_ev,
        "models": models, "key_terms": key_terms, "controls_source": _src(document, controls_sent),
    }
    return {"analysis": analysis, "comparisons": comparisons, "not_compared": not_compared}, notes


def _stat_for_label(label: str) -> str:
    l = label.lower()
    if re.search(r"\(n\)|^n$|respondents|observations|number of", l):
        return "count"
    if "median" in l:
        return "median"
    if "%" in l or "percent" in l or "share" in l:
        return "pct"
    return "mean"


STAT_LABEL = {"mean": "mean", "sd": "standard deviation", "min": "minimum", "max": "maximum", "median": "median",
              "count": "count", "pct": "percent"}


def _variable_for_row(label: str, variables: list[dict], cols: list[str]) -> str | None:
    """The data column a row describes; a name printed in parentheses ("Family SES (ESCS)") wins."""
    for inner in re.findall(r"\(([^)]+)\)", label):
        hit = next((c for c in cols if c.lower() == inner.strip().lower()), None)
        if hit:
            return hit
    return _match_variable(re.sub(r"\(.*?\)", "", label), variables, cols)


def draft_summary_stats(target: dict, variables: list[dict], cols: list[str],
                        profile: dict | None = None) -> tuple[dict, list]:
    """A table whose columns are statistics (Mean, SD, Min, Max) of each row's variable, on the whole sample.

    A row for one category of a variable ("Major: Finance") is the statistic of a 0/1 indicator for that category,
    so its mean is a share. An "Observations" row is the sample size."""
    table = target["table"]
    stats = table["column_stats"]
    notes, rows, comparisons, skipped = [], [], [], []
    for r in table["rows"]:
        if r["kind"] != "value":
            continue
        cells = [(i, c) for i, c in enumerate(r["values"]) if c.get("value") is not None and i < len(stats)]
        if re.match(r"^(observations|n|number of observations|sample size|obs\.?)$", r["label"].strip(), re.I):
            if cells:
                i, cell = cells[0]
                rows.append({"label": r["label"], "stat": "count", "variable": None, "level": None})
                comparisons.append({"id": f"c{len(comparisons) + 1}", "label": r["label"], "key": "stat:count:_",
                                    "kind": "n", "reported": cell["value"], "reported_raw": cell["raw"],
                                    "tolerance": tolerance_for(0, "n"), "evidence": "stated",
                                    "source": {"page": r.get("page", target["page"]), "label": target["label"],
                                               "row": r["label"], "col": i}})
            continue
        label = f"{r['group']} {r['label']}" if r.get("group") else r["label"]
        shown = f"{r['group']}: {r['label']}" if r.get("group") else r["label"]  # "Industry: Finance" vs "Major: Finance"
        var = _variable_for_row(label, variables, cols)
        if not var:
            notes.append(f"Row '{r['label']}' could not be matched to a column.")
            skipped.append({"row": r["label"], "n_values": len(cells)})
            continue
        level = None
        info = _col_info(profile, var)
        if info.get("kind") == "categorical":
            levels = [t["value"] for t in (info.get("categories") or {}).get("top_values", [])]
            level = max(levels, key=lambda lv: len(_words(lv) & _words(r["label"])) +
                        SequenceMatcher(None, lv.lower(), r["label"].lower()).ratio(), default=None)
        for i, cell in cells:
            stat = stats[i]
            # N beside a category's mean or SD is the observations its share is computed on, not how many rows
            # are in the category (that is what an "n / %" table prints).
            lv = None if stat == "count" and any(st != "count" for st in stats) else level
            rows.append({"label": shown, "stat": stat, "variable": var, "level": lv})
            kind = "n" if stat == "count" else stat
            key = f"stat:{stat}:{var}" + (f":{lv}" if lv else "")
            comparisons.append({"id": f"c{len(comparisons) + 1}", "label": f"{shown} — {table['columns'][i]}",
                                "key": key, "kind": kind, "reported": cell["value"],
                                "reported_raw": cell["raw"], "tolerance": tolerance_for(cell["decimals"], kind),
                                "evidence": "stated",
                                "source": {"page": r.get("page", target["page"]), "label": target["label"],
                                           "row": r["label"], "col": i}})
    analysis = {"type": "group_summary", "group": None, "whole_sample": True, "group_values": [],
                "group_labels": [], "rows": rows}
    return {"analysis": analysis, "comparisons": comparisons, "not_compared": skipped}, notes


def draft_descriptive(target: dict, document: dict, walkthrough: dict, profile: dict | None) -> tuple[dict, list]:
    variables = walkthrough.get("variables", [])
    cols = [c["name"] for c in (profile or {}).get("columns", [])]
    table = target["table"]
    if table.get("layout") == "statistics_in_columns" and table.get("column_stats"):
        return draft_summary_stats(target, variables, cols, profile)
    notes = []
    group_col, group_values = None, []
    header = table["columns"]
    for h in header:
        var = _match_variable(h, [v for v in variables if _col_info(profile, v["name"]).get("kind") in
                                  {"binary", "categorical"}], cols)
        if var:
            group_col = var
            break
    if group_col:
        info = _col_info(profile, group_col)
        if info.get("kind") == "binary":
            for h in header:
                group_values.append(0 if re.search(r"\b(no|non|without|not)\b", h, re.I) else 1)
        else:
            levels = [t["value"] for t in (info.get("categories") or {}).get("top_values", [])]
            for h in header:
                best = max(levels, key=lambda lv: SequenceMatcher(None, lv.lower(), h.lower()).ratio(), default=None)
                group_values.append(best)
    else:
        notes.append("The grouping variable for the table columns could not be identified; select it below.")
    rows = []
    comparisons = []
    not_compared: list[dict] = []
    for r in table["rows"]:
        if r["kind"] != "value":
            continue
        stat = _stat_for_label(r["label"])
        var, level = None, None
        if stat != "count":
            # A group heading ("Employment status") names the variable its rows ("Employed", "Mean ± (SD)") describe.
            var = _variable_for_row(f"{r['group']} {r['label']}" if r.get("group") else r["label"], variables, cols)
            info = _col_info(profile, var) if var else {}
            if var and info.get("kind") == "categorical":
                levels = [t["value"] for t in (info.get("categories") or {}).get("top_values", [])]
                level = max(levels, key=lambda lv: len(_words(lv) & _words(r["label"])) +
                            SequenceMatcher(None, lv.lower(), r["label"].lower()).ratio(), default=None)
            if not var:
                notes.append(f"Row '{r['label']}' could not be matched to a column.")
                not_compared.append({"row": r["label"],
                                     "n_values": sum(1 for c in r["values"] if c.get("value") is not None)})
                continue
        rows.append({"label": r["label"], "stat": stat, "variable": var, "level": level})
        for i, cell in enumerate(r["values"]):
            if cell["value"] is None or i >= len(group_values) or not group_col:
                continue
            gv = group_values[i]
            key = f"stat:{stat}:{var or '_'}" + (f":{level}" if level else "") + f"|{group_col}={gv}"
            comparisons.append({"id": f"c{len(comparisons) + 1}", "label": f"{r['label']} — {header[i]}", "key": key,
                                "kind": "n" if stat == "count" else stat, "reported": cell["value"],
                                "reported_raw": cell["raw"],
                                "tolerance": tolerance_for(cell["decimals"], "n" if stat == "count" else stat),
                                "evidence": "stated",
                                "source": {"page": r.get("page", target["page"]), "label": target["label"],
                                           "row": r["label"], "col": i}})
    analysis = {"type": "group_summary", "group": group_col, "group_values": group_values,
                "group_labels": header, "rows": rows}
    return {"analysis": analysis, "comparisons": comparisons, "not_compared": not_compared}, notes


def draft_figure(target: dict, document: dict, walkthrough: dict, profile: dict | None) -> tuple[dict, list]:
    variables = walkthrough.get("variables", [])
    cols = [c["name"] for c in (profile or {}).get("columns", [])]
    title = target["title"]
    m = re.search(r"^(.*?)\bby\b(.*?)(,|$)", title, re.I)
    notes = ["Values plotted in a figure are not printed in the paper. Add the values you read from the figure "
             "(or from the text) to compare them; otherwise the result is marked 'could not be checked'."]
    var = _match_variable(m.group(1), variables, cols) if m else None
    group = _match_variable(m.group(2), variables, cols) if m else None
    stat = "median" if re.search(r"median", title, re.I) else "mean"
    if not (var and group):
        notes.append("The plotted variable or grouping could not be identified from the caption; select them below.")
    analysis = {"type": "group_summary", "group": group, "group_values": [], "group_labels": [],
                "rows": [{"label": title[:80], "stat": stat, "variable": var, "level": None}] if var else [],
                "chart": True}
    return {"analysis": analysis, "comparisons": []}, notes


def draft_plan(target: dict, document: dict, walkthrough: dict, profile: dict | None, code_hits: list[dict],
               data_file: dict | None, code_files: list[dict]) -> dict:
    sample = draft_sample(document, walkthrough, profile, code_hits)
    if target["classification"] == "regression":
        body, notes = draft_regression(target, document, walkthrough, profile)
    elif target["classification"] == "descriptive":
        body, notes = draft_descriptive(target, document, walkthrough, profile)
    else:
        body, notes = draft_figure(target, document, walkthrough, profile)
    notes = list((target.get("table") or {}).get("notes", [])) + notes
    if body["analysis"].get("whole_sample") and not sample["dropna"].get("evidence") == "stated":
        # A summary-statistics table usually reports each variable on the rows where it is present; dropping every
        # row that misses any variable in the table would change all the other statistics.
        sample["dropna"] = {**sample["dropna"], "enabled": False, "evidence": "inferred",
                            "description": "Use only rows complete on every variable in the table (unticked: each "
                                           "statistic uses the rows where its own variable is present)"}
    if not data_file:
        # Without data no row can be matched to a column; one note says so instead of one per row.
        unmatched = [n for n in notes if "could not be matched to a column" in n]
        notes = [n for n in notes if n not in unmatched]
        if unmatched:
            notes.append(f"{len(unmatched)} rows of the table could not be matched to data columns yet, because no "
                         "dataset is attached. Attach the data under Materials and plan this result again.")
    if body["analysis"].get("type") != "regression":
        # The summary templates compute unweighted statistics with no standard errors, so these decisions would
        # change nothing; offering them would suggest the result was tested against them.
        if any(d["kind"] == "weights" for d in sample["decisions"]):
            notes.append("This result is computed unweighted: weighted summaries are not supported yet, so the "
                         "weights decision does not apply here.")
        sample["decisions"] = [d for d in sample["decisions"] if d["kind"] not in {"se_type", "weights"}]
        sample["weights"] = {**sample.get("weights", {}), "column": None}
    blockers = []
    if not data_file:
        blockers.append("No dataset is attached to this project. Add the data the paper used under Materials.")
    if body["analysis"].get("type") == "regression" and not body["analysis"].get("outcome"):
        blockers.append("The outcome variable could not be identified. Choose it below.")
    return {
        "scope": "single_result",
        "target": {k: target[k] for k in ("id", "label", "title", "page", "kind", "classification")},
        "approach": "template",
        "materials": {"data": data_file, "code": code_files, "paper": {"file_id": document["file_id"],
                                                                       "name": document["file_name"]}},
        "sample": sample,
        **body,
        "notes": notes,
        "blockers": blockers,
        "scope_statement": f"This plan attempts {target['label']} only. Reproducing it does not mean the whole "
                           "paper has been reproduced.",
        "seed": 0,
    }


# ------------------------------------------------------------------------------------------------
# Validation of a user-edited spec
# ------------------------------------------------------------------------------------------------

def validate_plan(plan: dict, profile: dict | None) -> list[str]:
    errors = []
    cols = {c["name"] for c in (profile or {}).get("columns", [])}
    a = plan.get("analysis", {})
    if plan.get("approach") == "authors_code":
        entry = plan.get("authors_code", {}).get("entrypoint") or ""
        if not entry:
            errors.append("Choose which code file to run.")
        elif not entry.lower().endswith(".py"):
            errors.append(f"Only Python scripts (.py) can be run, and {entry} is not one. Choose a .py file, or "
                          "rebuild the analysis from the paper's description instead.")
        elif entry not in {c.get("name") for c in plan.get("materials", {}).get("code", []) if c}:
            errors.append(f"{entry} is not one of the code files uploaded to this project. Choose one of them.")
        if not plan.get("materials", {}).get("data"):
            errors.append("The authors' code needs the data file. Add it under Materials.")
        return errors
    if not plan.get("materials", {}).get("data"):
        errors.append("A dataset is required. Add it under Materials.")
        return errors

    def need(col, what):
        if col and col not in cols:
            errors.append(f"{what} '{col}' is not a column in the data.")

    def number(x) -> bool:
        try:
            return not isinstance(x, bool) and math.isfinite(float(x))
        except (TypeError, ValueError):
            return False

    def numberish(x) -> bool:
        if isinstance(x, bool):
            return False
        try:
            float(x)
            return True
        except (TypeError, ValueError):
            return False

    filters = (plan.get("sample") or {}).get("filters", [])
    if not isinstance(filters, list) or not all(isinstance(f, dict) for f in filters):
        return errors + ["The plan's filters must be a list of filters, each with a column, an operator and a value."]
    for f in filters:
        if not isinstance(f.get("column"), str) or not isinstance(f.get("op"), str):
            errors.append("Each filter needs a column name and an operator.")
            continue
        need(f.get("column"), "Filter column")
        op, v = f.get("op"), f.get("value")
        if op not in {"between", ">=", "<=", ">", "<", "==", "!="}:
            errors.append(f"Unsupported filter operator '{op}' on '{f.get('column')}'.")
        elif op == "between" and (not isinstance(v, list) or len(v) != 2 or not all(number(x) for x in v)):
            errors.append(f"The 'between' filter on '{f.get('column')}' needs a lower and an upper number.")
        elif op in {">=", "<=", ">", "<"} and not number(v):
            errors.append(f"The filter on '{f.get('column')}' ({op}) needs a number.")
        elif op in {"==", "!="}:
            if v is None or (isinstance(v, str) and not v.strip()):
                errors.append(f"The filter on '{f.get('column')}' ({op}) needs a value.")
            elif not isinstance(v, (int, float, str)) or isinstance(v, bool):
                errors.append(f"The filter on '{f.get('column')}' ({op}) needs a number or a text value.")
            elif numberish(v) and not number(v):  # "nan", "inf", NaN
                errors.append(f"The filter on '{f.get('column')}' ({op}) needs a finite number or a text value; "
                              f"“{v}” is not one.")
    for t in plan.get("sample", {}).get("transforms", []):
        need(t.get("column"), "Transformed column")
    w = weight_column(plan.get("sample", {}))
    need(w, "Weight column")
    if a.get("type") == "regression":
        if not a.get("outcome"):
            errors.append("Choose an outcome variable.")
        need(a.get("outcome"), "Outcome")
        if not a.get("models"):
            errors.append("Add at least one model.")
        for m in a.get("models", []):
            if not m.get("terms"):
                errors.append(f"Model {m.get('name')} has no predictors.")
            for t in m.get("terms", []):
                need(t, "Predictor")
    elif a.get("type") == "group_summary":
        if not a.get("group") and not a.get("whole_sample"):
            errors.append("Choose a grouping variable.")
        if a.get("group") and a.get("whole_sample"):
            errors.append("This table's values are statistics of the whole sample, so grouping would compute different "
                          "numbers than the ones compared. Set “Group columns by” back to Whole sample.")
        need(a.get("group"), "Grouping variable")
        for r in a.get("rows", []):
            if r.get("stat") != "count":
                need(r.get("variable"), "Variable")
    for c in plan.get("comparisons", []):
        try:
            float(c.get("reported"))
        except (TypeError, ValueError):
            errors.append(f"Reported value for '{c.get('label')}' must be a number.")
    return errors


# ------------------------------------------------------------------------------------------------
# Code generation
# ------------------------------------------------------------------------------------------------

def weight_column(sample: dict) -> str | None:
    """The weight column in effect: the 'weights' decision wins over the drafted default."""
    dec = next((d for d in sample.get("decisions", []) if d.get("id") == "weights"), None)
    if dec is not None:
        return None if dec.get("choice") in (None, "none") else dec["choice"]
    return (sample.get("weights") or {}).get("column")


def apply_guide_decisions(plan: dict, guide: dict | None) -> list[str]:
    """Pre-fill a new plan with decisions the user already settled in the replication guide ("decide once").

    Returns the ids of the decisions taken from the guide. They stay editable in the plan.
    """
    chosen = {}
    for st in (guide or {}).get("steps", []):
        d = st.get("decision") or {}
        if d.get("user_set") and d.get("id"):
            chosen[d["id"]] = d.get("choice")
    applied = []
    for d in plan.get("sample", {}).get("decisions", []):
        c = chosen.get(d["id"])
        if c is None or c not in {o["value"] for o in d.get("options", [])}:
            continue
        d["evidence_original"] = d.get("evidence")
        d["user_changed"] = c != d.get("choice") or d.get("evidence") == "inferred"
        d["choice"], d["evidence"], d["from_guide"] = c, "user", True
        d["rationale"] = (d.get("rationale", "") + " You chose this in the replication guide.").strip()
        applied.append(d["id"])
    return applied


def _ev(x: dict) -> str:
    ev = x.get("evidence", "inferred")
    src = (x.get("sources") or [{}])[0] if x.get("sources") else {}
    where = f"p. {src['page']}" if src.get("page") else (f"{src.get('file_name')}:{src.get('line')}"
                                                         if src.get("line") else "")
    return f"[{ev}{', ' + where if where else ''}]"


def _is_number(x) -> bool:
    try:
        float(x)
        return not isinstance(x, bool)
    except (TypeError, ValueError):
        return False


def row_labels(analysis: dict) -> list[str]:
    """The printed label of each summary row. In a group table (one column per group) two rows with the same label
    would collapse into one: each then carries its statistic ("Age (median)")."""
    rows = analysis.get("rows") or []
    if not analysis.get("group"):
        return [r.get("label", "") for r in rows]
    labels = [r.get("label", "") for r in rows]
    out = []
    for r, lab in zip(rows, labels):
        out.append(f"{lab} ({STAT_LABEL.get(r.get('stat'), r.get('stat'))})" if labels.count(lab) > 1 else lab)
    return out


def generate_code(plan: dict, plan_id: str = "", plan_version: int = 1) -> str:
    data = plan["materials"]["data"]
    a = plan["analysis"]
    sample = plan["sample"]
    decisions = {d["id"]: d for d in sample.get("decisions", [])}
    used_cols = set()
    for f in sample.get("filters", []):
        used_cols.add(f["column"])
    for t in sample.get("transforms", []):
        used_cols.add(t["column"])
    if weight_column(sample):
        used_cols.add(weight_column(sample))
    if a["type"] == "regression":
        used_cols.add(a["outcome"])
        for m in a["models"]:
            used_cols.update(m["terms"])
    else:
        used_cols.add(a.get("group"))
        used_cols.update(r["variable"] for r in a["rows"] if r.get("variable"))
    if sample.get("standard_errors", {}).get("cluster"):
        used_cols.add(sample["standard_errors"]["cluster"])
    used_cols.discard(None)
    log_new = {t["column"]: t["new_column"] for t in sample.get("transforms", []) if t["op"] == "log"}
    all_names = sorted(used_cols) + [n for n in log_new.values()]
    ident = safe_idents(all_names)

    L: list[str] = []
    L += header(f"Reproduction: {plan['target']['label']} — {plan['target']['title']}", [
        "Generated by Open Research Studio from an approved reproduction plan.",
        f"Plan {plan_id} v{plan_version}. Scope: {plan['target']['label']} only (not the whole paper).",
        f"Data: inputs/{data['name']} (sha256 {data.get('sha256', '')[:16]}…)",
        "Each step is labeled with its evidence: [stated] in the paper, [supplement] from supplementary code or",
        "codebook, [inferred] a choice made by the system or the reviewer.",
        "To run locally: put the data file in ./inputs/ and run `python reproduction.py`.",
    ])
    L += ["# %%", PRELUDE, "", "import statsmodels.formula.api as smf", ""]
    L += ["# %% [markdown]", "# ## 1. Load the data (the source file is never modified)", "# %%",
          f"DATA_PATH = {lit('inputs/' + data['name'])}", "df = load_table(DATA_PATH)",
          'log_step("Loaded data", df)', ""]
    L += [f"# Rename the columns used here to safe identifiers for model formulas", f"RENAME = {lit(ident)}",
          "missing_cols = [c for c in RENAME if c not in df.columns and c not in "
          f"{lit(list(log_new.values()))}]",
          'if missing_cols:', '    fail("Columns not found in the data: " + ", ".join(missing_cols), '
                              '"Check that the dataset matches the one used by the paper.")',
          "df = df.rename(columns={k: v for k, v in RENAME.items() if k in df.columns})", ""]
    L += ["# %% [markdown]", "# ## 2. Construct the analytic sample", "# %%"]
    for f in sample.get("filters", []):
        col = ident[f["column"]]
        from .sample_flow import _filter_label

        desc = _filter_label(f)[0]  # the description, unless an edit left it naming other values
        L.append(f"# {comment(desc)} {_ev(f)}")
        if f["op"] == "between":
            lo, hi = f["value"]
            L.append(f"df = df[to_number(df[{lit(col)}]).between({lit(float(lo))}, {lit(float(hi))})]")
        elif f["op"] in {"==", "!="} and not _is_number(f.get("value")):
            # A text value ("Northeast"): compared as text, ignoring case and stray spaces.
            L.append(f"df = df[df[{lit(col)}].astype(str).str.strip().str.lower() {f['op']} "
                     f"{lit(str(f.get('value')).strip().lower())}]")
        elif f["op"] in {">=", "<=", ">", "<", "==", "!="}:
            L.append(f"df = df[to_number(df[{lit(col)}]) {f['op']} {lit(float(f['value']))}]")
        L.append(f"log_step({lit(desc)}, df)")
    model_vars = sorted({ident[c] for c in used_cols})
    if sample.get("dropna", {}).get("enabled", True):
        L.append(f"# {comment(sample['dropna']['description'])} {_ev(sample['dropna'])}")
        L.append(f"df = df.dropna(subset={lit(model_vars)})")
        L.append('log_step("Dropped rows with missing values in model variables", df)')
    for t in sample.get("transforms", []):
        col, new = ident[t["column"]], ident[t["new_column"]]
        dec = decisions.get(f"zero_{t['column']}")
        L.append(f"# {comment(t['description'])} {_ev(t)}")
        L.append(f"df[{lit(col)}] = to_number(df[{lit(col)}])")
        if dec and dec["choice"] == "log1p":
            L.append(f"# Decision: zeros kept, log(1 + x) used {_ev(dec)}")
            L.append(f"df[{lit(new)}] = np.log1p(df[{lit(col)}].clip(lower=0))")
        else:
            if dec:
                L.append(f"# Decision: rows with values <= 0 dropped before taking logs {_ev(dec)}")
            L.append(f"df = df[df[{lit(col)}] > 0].copy()")
            L.append(f"log_step({lit('Kept rows with ' + t['column'] + ' > 0 (required for log)')}, df)")
            L.append(f"df[{lit(new)}] = np.log(df[{lit(col)}])")
    L += ['log_step("Analytic sample", df)', 'RESULT["values"]["n:sample"] = int(len(df))',
          f"PREPARED = df[[c for c in {lit(sorted(ident.values()))} if c in df.columns]].copy()  "
          "# the analytic sample, for the second computation at the end", ""]

    weight = weight_column(sample)
    second: list[str] = []  # calls of the second computation (7.1), appended after the main one
    if a["type"] == "regression":
        se = sample.get("standard_errors", {})
        se_type = se.get("type", "nonrobust")
        if decisions.get("se_type"):
            se_type = decisions["se_type"]["choice"]
        L += ["# %% [markdown]", f"# ## 3. Estimate the models ({'logit' if a['model'] == 'logit' else 'OLS'})",
              "# %%"]
        L.append(f"# Outcome: {comment(a['outcome'])} [{a.get('outcome_evidence', 'inferred')}]")
        L.append(f"# Standard errors: {comment(se_type)} {_ev(se) if not decisions.get('se_type') else _ev(decisions['se_type'])}")
        if a["model"] == "logit" and se_type in {"HC2", "HC3"}:
            L.append(f"RESULT['warnings'].append({lit(se_type + ' standard errors are not available for logit models here; HC1 was used instead, so standard errors can differ slightly from the paper.')})")
            se_type = "HC1"
        if weight:
            L.append(f"# Weights: {comment(weight)} {_ev(decisions.get('weights') or sample['weights'])}")
        cat_cols = set()
        for m in a["models"]:
            cat_cols.update(m.get("categorical", []))
        for c in sorted(used_cols - cat_cols - {sample.get('standard_errors', {}).get('cluster')}):
            if c:
                L.append(f"df[{lit(ident[c])}] = to_number(df[{lit(ident[c])}])")
        L += ["models = {}", "rows = []"]
        for m in a["models"]:
            terms = []
            for t in m["terms"]:
                name = ident[log_new[t]] if t in log_new else ident[t]
                terms.append(f"C({name})" if t in m.get("categorical", []) else name)
                if t in m.get("squared", []):
                    terms.append(f"I({name} ** 2)")
            formula = f"{ident[a['outcome']]} ~ " + " + ".join(terms)
            L.append(f"# Model {comment(m['name'])}: {comment(m.get('description', ''))}")
            fit_args = []
            if se_type == "cluster" and se.get("cluster"):
                fit_args.append(f"cov_type='cluster', cov_kwds={{'groups': df[{lit(ident[se['cluster']])}]}}")
            elif se_type in {"HC0", "HC1", "HC2", "HC3"}:
                fit_args.append(f"cov_type={lit(se_type)}")
            if a["model"] == "logit":
                # A logit cannot be estimated when a variable is constant in the analytic sample or a combination of
                # the others (statsmodels then stops on a singular matrix): said in words.
                L.append("try:")
                if se_type in {"HC1", "HC2", "HC3"}:
                    # statsmodels computes HC0 for logit whatever HC type is asked for. HC1 is HC0 times n / (n - k),
                    # which is exactly what clustering with one cluster per row gives. HC2 and HC3 are not defined
                    # here for logit.
                    L.append(f"    _model = smf.logit({lit(formula)}, data=df)")
                    L.append("    fit = _model.fit(disp=0, cov_type='cluster', cov_kwds={'groups': np.arange(len(_model.endog))})"
                             "  # HC1")
                else:
                    L.append(f"    fit = smf.logit({lit(formula)}, data=df).fit(disp=0{', ' + fit_args[0] if fit_args else ''})")
                L += ["except np.linalg.LinAlgError:",
                      f"    fail({lit('Model ' + str(m['name']) + ' cannot be estimated: in the analytic sample a variable is constant or a combination of the others.')}, "
                      "'Check the filters (a filter on a model variable leaves it constant) and the model terms.')",
                      "if not fit.mle_retvals.get('converged', True):",
                      f"    RESULT['warnings'].append({lit('The logit fit of model ' + str(m['name']) + ' did not converge: its estimates and standard errors may be wrong.')})"]
            elif weight:
                L.append(f"fit = smf.wls({lit(formula)}, data=df, weights=to_number(df[{lit(ident[weight])}]))"
                         f".fit({', '.join(fit_args)})")
            else:
                L.append(f"fit = smf.ols({lit(formula)}, data=df).fit({', '.join(fit_args)})")
            L.append(f"models[{lit(m['name'])}] = fit")
            cc_terms, cc_num = [], [ident[a["outcome"]]]
            for t in m["terms"]:
                name = ident[log_new[t]] if t in log_new else ident[t]
                if t in m.get("categorical", []):
                    cc_terms.append(("cat", name))
                else:
                    cc_terms.append(("num", name))
                    cc_num.append(name)
                if t in m.get("squared", []):
                    cc_terms.append(("sq", name))
            if weight:
                cc_num.append(ident[weight])
            cc_se = "cluster" if se_type == "cluster" and se.get("cluster") else (
                se_type if se_type in {"HC0", "HC1", "HC2", "HC3"} else "nonrobust")
            second.append(call("cc_regression", "PREPARED", ident[a["outcome"]], cc_terms, cc_num,
                               "logit" if a["model"] == "logit" else ("wls" if weight else "ols"), cc_se,
                               weights=ident[weight] if weight else None,
                               cluster=ident[se["cluster"]] if cc_se == "cluster" else None,
                               prefix=f"{m['name']}:", n_key=f"n:{m['name']}", r2_key=f"r2:{m['name']}"))
        L += [
            "INV = {v: k for k, v in RENAME.items()}",
            "def pretty(term):",
            "    for safe, orig in INV.items():",
            "        term = term.replace(safe, orig)",
            "    return term",
            "for name, fit in models.items():",
            "    for term in fit.params.index:",
            "        orig = pretty(term)",
            "        RESULT['values'][f'coef:{name}:{orig}'] = float(fit.params[term])",
            "        RESULT['values'][f'se:{name}:{orig}'] = float(fit.bse[term])",
            "        RESULT['values'][f'p:{name}:{orig}'] = float(fit.pvalues[term])",
            "        rows.append({'model': name, 'term': orig, 'coef': fit.params[term], 'std_err': fit.bse[term],",
            "                     'p_value': fit.pvalues[term], 'ci_low': fit.conf_int().loc[term, 0],",
            "                     'ci_high': fit.conf_int().loc[term, 1]})",
            "    RESULT['values'][f'n:{name}'] = int(fit.nobs)",
            "    r2 = getattr(fit, 'rsquared', None)",
            "    if r2 is None:",
            "        r2 = getattr(fit, 'prsquared', None)",
            "    RESULT['values'][f'r2:{name}'] = float(r2) if r2 is not None else None",
            "    print(f'Model {name}: N={int(fit.nobs)}  R2={r2:.4f}')",
            "coef_table = pd.DataFrame(rows)",
            f"add_table('coefficients', 'Estimated coefficients (all terms)', coef_table.round(5), "
            f"note={lit('Standard errors: ' + se_type)})",
        ]
        keys = [k["variable"] for k in a.get("key_terms", [])]
        L += [f"KEY_TERMS = {lit(keys)}",
              "for v in KEY_TERMS:",
              "    est = [{'model': n, 'coef': RESULT['values'].get(f'coef:{n}:{v}'),",
              "            'ci_low': coef_table[(coef_table.model == n) & (coef_table.term == v)].ci_low.max(),",
              "            'ci_high': coef_table[(coef_table.model == n) & (coef_table.term == v)].ci_high.max()}",
              "           for n in models if f'coef:{n}:{v}' in RESULT['values']]",
              "    add_chart({'type': 'coef', 'id': f'coef_{v}', 'title': f'Estimated coefficient on {v}, by model',",
              "               'x_label': 'Coefficient (95% CI)', 'data': est})", ""]
    else:
        g = a.get("group")
        whole = not g and a.get("whole_sample")
        stat_code = {"mean": "x.mean()", "median": "x.median()", "pct": "100 * x.mean()", "sd": "x.std(ddof=1)",
                     "min": "x.min()", "max": "x.max()"}
        L += ["# %% [markdown]", "# ## 3. " + ("Summary statistics (whole sample)" if whole else "Group summaries"),
              "# %%", "summary_rows = []"]
        if not whole:
            L.append(f"GROUP = {lit(ident[g])}")
        def value_code(frame: str, stat: str, var, level) -> list[str]:
            """``val`` for one statistic of ``frame`` ('df' or 'grp'). A count is the number of rows with the level,
            of rows where the variable is present, or of rows. Otherwise a level makes it a statistic of a 0/1
            indicator of that value: on the whole sample a mean is a share and 'pct' a percentage; in a group table a
            category's row is the percentage of the group's rows with that value, as such tables print it."""
            if stat == "count":
                if var and level is not None:
                    return [f"val = int(({frame}[{lit(ident[var])}].astype(str) == {lit(level)}).sum())"]
                return [f"val = int({frame}[{lit(ident[var])}].notna().sum())" if var else f"val = len({frame})"]
            if level is not None:
                return [f"x = ({frame}[{lit(ident[var])}].astype(str) == {lit(level)}).astype(float)",
                        "val = 100 * x.mean()" if frame == "grp" else f"val = {stat_code.get(stat, 'x.mean()')}"]
            return [f"x = to_number({frame}[{lit(ident[var])}])", f"val = {stat_code.get(stat, 'x.mean()')}"]

        for r, shown in zip(a["rows"], row_labels(a)):
            r = {**r, "label": shown}
            stat, var, level = r["stat"], r.get("variable"), r.get("level")
            key_base = f"stat:{stat}:{var or '_'}" + (f":{level}" if level else "")
            L.append(f"# {comment(r['label'])}: {stat}" + (f" of {comment(var)}" if var else "") +
                     (f" == {comment(level)}" if level else ""))
            second.append(call("cc_summary", "PREPARED", key_base, stat, ident[var] if var else None, level,
                               group=None if whole else ident[g], group_name=None if whole else g))
            if whole:
                # One value per row and statistic, on the analytic sample (no grouping).
                L += value_code("df", stat, var, level)
                L.append(f"RESULT['values'][{lit(key_base)}] = float(val)")
                L.append(f"summary_rows.append({{'row': {lit(r['label'])}, 'group': {lit(STAT_LABEL.get(stat, stat))}, "
                         "'value': float(val)})")
                continue
            L.append("for gval, grp in df.groupby(GROUP):")
            L.append("    gkey = int(gval) if isinstance(gval, (int, float, np.integer, np.floating)) and "
                     "float(gval).is_integer() else gval")
            L += ["    " + x for x in value_code("grp", stat, var, level)]
            L.append(f"    RESULT['values'][{lit(key_base + '|' + g + '=')} + str(gkey)] = float(val)")
            L.append(f"    summary_rows.append({{'row': {lit(r['label'])}, 'group': str(gkey), 'value': float(val)}})")
            if a.get("chart") and var and stat in {"mean", "median"}:
                L += [f"chart_rows = []",
                      "for gval, grp in df.groupby(GROUP):",
                      f"    x = to_number(grp[{lit(ident[var])}]).dropna()",
                      "    m, se = x.mean(), x.std(ddof=1) / np.sqrt(len(x))",
                      "    chart_rows.append({'group': str(gval), 'value': m, 'ci_low': m - 1.96 * se, "
                      "'ci_high': m + 1.96 * se, 'n': len(x)})",
                      f"add_chart({{'type': 'bar', 'id': 'figure', 'title': {lit(r['label'])}, "
                      f"'x_label': {lit(g)}, 'y_label': {lit(var)}, 'data': chart_rows, 'error_bars': '95% CI'}})"]
        L += ["summary = pd.DataFrame(summary_rows).pivot_table(index='row', columns='group', values='value', "
              "aggfunc='first', sort=False).reset_index()",
              "summary = summary.round(4).astype(object).where(summary.notna(), '')  # not printed for that row",
              "add_table('summary', " + lit("Recomputed summary statistics" if whole else "Recomputed group statistics")
              + ", summary)", ""]
    L += section(second)
    L += ["# %% [markdown]", "# ## 4. Save outputs", "# %%", "save()", ""]
    return "\n".join(L)


# ------------------------------------------------------------------------------------------------
# Comparison (post-processing of a finished run)
# ------------------------------------------------------------------------------------------------

def comparison_origin(c: dict) -> str:
    """Where a reported value came from: 'entered' (added or changed by the user) or 'pdf' (read automatically)."""
    if c.get("evidence") == "user" or not c.get("source"):
        return "entered"
    printed = c.get("printed_raw")
    if printed is not None and str(printed) != str(c.get("reported_raw")):
        return "entered"
    return "pdf"


def provenance_sentence(cmp: dict) -> str:
    """One honest sentence about how the reported values were obtained (empty for runs made before this existed)."""
    if "n_verified" not in cmp:
        return ""
    n, v, e = cmp.get("n_reported", len(cmp.get("rows", []))), cmp["n_verified"], cmp.get("n_entered", 0)
    if not n:
        return ""
    auto = n - e
    parts = [f"{v} of {n} reported values were marked as checked against the PDF before approval" if v else
             "No reported value was marked as checked against the PDF before approval"]
    if e:
        parts.append(f"{e} {'was' if e == 1 else 'were'} entered or edited by the reviewer")
    if auto:
        parts.append(f"{auto} {'was' if auto == 1 else 'were'} read from the PDF text automatically")
    return "; ".join(parts) + "."


def compare(plan: dict, outputs: dict, run_status: str, legend: dict | None = None) -> dict:
    """Each reported value against the run's (numeric verdict), and for coefficients whether the conclusion is the
    same (sign, significance band from the table's ``legend``, relative size; see verdicts.py)."""
    from .verdicts import CONVENTIONAL, conclusion_summary, table_has_stars, value_checks

    legend = legend or {"levels": CONVENTIONAL, "source": None, "assumed": True, "where": "assumed"}
    stars = table_has_stars(plan.get("comparisons", []))
    values = (outputs or {}).get("values", {}) or {}
    # Values whose second computation (7.1) came out differently are shown but never judged.
    cc = (outputs or {}).get("crosscheck") or {}
    disputed = set(cc.get("differ_keys") or [])
    unchecked = set(cc.get("unchecked_keys") or [])
    unreliable = {u["key"]: u["why"] for u in cc.get("unreliable") or []}
    rows = []
    for c in plan.get("comparisons", []):
        computed = values.get(c["key"])
        try:
            reported = float(c["reported"])
        except (TypeError, ValueError):
            reported = None
        row = {**c, "computed": computed, "difference": None, "status": "not_checked", "reason": "",
               "origin": comparison_origin(c)}
        if run_status != "succeeded":
            row["reason"] = "The run did not complete."
        elif computed is None or (isinstance(computed, float) and math.isnan(computed)):
            row["reason"] = "The run did not produce this value (check the variable mapping)."
        elif reported is None:
            row["reason"] = "No reported value to compare."
        else:
            diff = computed - reported
            tol = c.get("tolerance", {"type": "abs", "value": 0})
            limit = tol.get("value", 0) if tol.get("type") == "abs" else abs(reported) * tol.get("value", 0)
            row["difference"] = diff
            row["status"] = "match" if abs(diff) <= limit + 1e-12 else "mismatch"
            if c["key"] in disputed:
                row["status"], row["disputed"] = "not_checked", True
                row["reason"] = ("This value came out differently when computed a second way, so it is not judged "
                                 "against the paper.")
            elif c["key"] in unreliable:
                # The second computation found the estimate does not exist (separation) or is not identified.
                row["status"], row["disputed"], row["unreliable"] = "not_checked", True, True
                why = unreliable[c["key"]]
                row["reason"] = f"Not judged: {why[0].lower() + why[1:]}."
        if c["key"] in unchecked and run_status == "succeeded" and not row.get("unreliable"):
            row["not_recomputed"] = True
        # The conclusion check rests on the coefficient, its standard error and p-value: not judged when any of them
        # came out differently when computed a second way.
        trio = {f"{k}:{c['key'].partition(':')[2]}" for k in ("coef", "se", "p")} if c["key"].startswith("coef:") else set()
        if trio & (disputed | set(unreliable)) and not row.get("disputed"):
            row["checks_withheld"] = ("Its standard error or p-value came out differently when computed a second way, "
                                      "so whether the conclusion is the same is not judged.")
        if run_status == "succeeded" and not row.get("disputed") and not row.get("checks_withheld"):
            checks = value_checks(row, values, legend, stars)
            if checks:
                row["checks"] = checks
        rows.append(row)
    checked = [r for r in rows if r["status"] in {"match", "mismatch"}]
    matched = [r for r in checked if r["status"] == "match"]
    n_disputed = sum(1 for r in rows if r.get("disputed"))
    n_unreliable = sum(1 for r in rows if r.get("unreliable"))

    def withheld(also: str = "") -> str:
        """Why values were not judged: their two computations differ, or their estimates do not exist."""
        parts = []
        if n_disputed - n_unreliable:
            k = n_disputed - n_unreliable
            parts.append(f"{k} value{'s' if k != 1 else ''} came out differently when computed a second way")
        if n_unreliable:
            parts.append(f"{n_unreliable} value{'s' if n_unreliable != 1 else ''} rest{'s' if n_unreliable == 1 else ''} "
                         "on estimates that do not exist or are not identified")
        return " and ".join(parts) + also
    # Rows of the printed table left out of the plan (and not added back by hand since).
    compared_rows = {((c.get("source") or {}).get("row") or "") for c in plan.get("comparisons", [])}
    skipped = [x for x in plan.get("not_compared", []) if x.get("n_values") and x["row"] not in compared_rows]
    left_out = sum(x["n_values"] for x in skipped)
    skipped_rows = [x["row"] for x in skipped]
    if run_status != "succeeded":
        verdict = "could_not_check"
        summary = "The reproduction could not be checked because the run did not complete."
    elif not checked and rows and any(r["reason"].startswith("The run did not produce") for r in rows):
        verdict = "could_not_check"
        summary = (f"The run did not produce any of the {len(rows)} values the plan compares (their output keys do not "
                   "match what the code computed). Check the plan's variables and grouping against the table.")
    elif not checked and n_disputed:
        verdict = "could_not_check"
        summary = withheld(", so none could be judged against the paper.")
    elif not checked:
        verdict = "could_not_check"
        summary = ("No reported values were available to compare with. The recomputed values are shown, but whether "
                   "they match the paper could not be checked.")
    elif len(matched) == len(checked) and n_disputed:
        verdict = "partial"
        summary = ((f"All {len(checked)} judged values match" if len(checked) != 1 else "The one judged value matches")
                   + " the paper, but " + withheld(", so not all were judged."))
    elif len(matched) == len(checked) and left_out:
        # Every compared value matches, but part of the table was never compared: not a full reproduction.
        verdict = "partial"
        summary = (f"All {len(checked)} compared values match the paper, but {left_out} printed value"
                   f"{'s' if left_out != 1 else ''} in {len(skipped_rows)} row{'s' if len(skipped_rows) != 1 else ''} "
                   f"({', '.join(skipped_rows[:3])}{'…' if len(skipped_rows) > 3 else ''}) were not compared, because "
                   "those rows could not be matched to the data.")
    elif len(matched) == len(checked):
        verdict = "matched"
        summary = f"All {len(checked)} compared values match the paper within the stated tolerance."
    elif matched:
        verdict = "partial"
        summary = f"{len(matched)} of {len(checked)} compared values match the paper within tolerance."
    else:
        verdict = "not_matched"
        summary = f"None of the {len(checked)} compared values match the paper within tolerance."
    if n_disputed and "not judged" not in summary and "not all were judged" not in summary \
            and "none could be judged" not in summary:
        summary += " " + withheld("; those were not judged.")
    n_unrecomputed = sum(1 for r in rows if r.get("not_recomputed"))
    if n_unrecomputed:
        summary += (f" {n_unrecomputed} compared value{'s' if n_unrecomputed != 1 else ''} could not be computed a second "
                    "way (see Computed two ways).")
    if len(checked) + n_disputed < len(rows):
        summary += f" {len(rows) - len(checked) - n_disputed} value(s) could not be checked."
    # Reported values the reviewer confirmed against the PDF before approving (2.1). Read from the PDF text,
    # unconfirmed values may carry extraction errors, so the run record says how many were confirmed.
    comps = plan.get("comparisons", [])
    n_verified = sum(1 for c in comps if c.get("verified"))
    n_entered = sum(1 for c in comps if comparison_origin(c) == "entered")
    out = {"verdict": verdict, "summary": summary, "rows": rows, "n_checked": len(checked),
           "n_matched": len(matched), "n_disputed": n_disputed,
           "n_not_recomputed": sum(1 for r in rows if r.get("not_recomputed")), "n_verified": n_verified,
           "n_entered": n_entered,
           "n_reported": len(rows),
           "causes": likely_causes(plan, rows, values), "scope": plan.get("scope_statement", ""),
           "conclusion": conclusion_summary(rows) if run_status == "succeeded" else None,
           "legend": {**{k: legend.get(k) for k in ("levels", "source", "assumed", "where", "where_text", "page")},
                      "table_has_stars": stars}}
    withheld = sum(1 for r in rows if r.get("checks_withheld"))
    if withheld and out.get("conclusion"):
        out["conclusion"] = {**out["conclusion"], "text": out["conclusion"]["text"] + (
            f" {withheld} more coefficient{'s were' if withheld != 1 else ' was'} not judged: "
            f"{'their' if withheld != 1 else 'its'} standard error or p-value came out differently when computed a "
            "second way.")}
    out["provenance"] = provenance_sentence(out)
    return out


def decision_short_label(d: dict) -> str:
    kind = d.get("kind")
    if kind == "log_zero":
        return f"zeros in {d.get('column', 'the logged variable')} before taking logs"
    if kind == "se_type":
        return "robust standard-error estimator"
    if kind == "weights":
        return "whether estimates are weighted"
    q = d.get("question", d.get("id", ""))
    return q if len(q) <= 80 else q[:80].rsplit(" ", 1)[0] + "…"


def likely_causes(plan: dict, rows: list[dict], values: dict) -> list[dict]:
    causes = []
    mism = [r for r in rows if r["status"] == "mismatch"]
    n_bad = [r for r in mism if r["kind"] == "n"]
    coef_bad = [r for r in mism if r["kind"] in {"coef", "mean", "pct", "median", "sd", "min", "max"}]
    summary_table = (plan.get("analysis") or {}).get("type") == "group_summary"
    se_bad = [r for r in mism if r["kind"] == "se"]
    r2_bad = [r for r in mism if r["kind"] == "r2"]
    decisions = plan.get("sample", {}).get("decisions", [])
    inferred_dec = [d for d in decisions if d.get("evidence") == "inferred"]
    changed_dec = [d for d in decisions if d.get("user_changed") and d.get("evidence") != "inferred"]
    if n_bad:
        r = n_bad[0]
        causes.append({"category": "preprocessing", "title": "Different analytic sample",
                       "detail": f"The reproduced sample has {r['computed']:,.0f} observations versus "
                                 f"{r['reported']:,.0f} reported. Sample restrictions, missing-data handling or "
                                 "transformations (such as dropping zeros before a log) differ from the authors'.",
                       "evidence": "inferred"})
    for d in inferred_dec + changed_dec:
        if mism:
            detail = (f"This plan used your choice, '{d['choice']}'. Try the other option to see whether it explains "
                      "the difference." if d in changed_dec else
                      f"This plan used '{d['choice']}'. The paper does not settle this choice "
                      f"({d.get('rationale', '')}). Try the alternative option.")
            causes.append({"category": "ambiguous_method", "title": f"Researcher decision: {decision_short_label(d)}",
                           "detail": detail, "evidence": "inferred"})
    if coef_bad and not n_bad and summary_table:
        # Summary statistics have no model: differences come from which rows and values went in.
        causes.append({"category": "implementation", "title": "Same sample size, different statistics",
                       "detail": "Check how missing values were handled (each variable's available cases, or only rows "
                                 "complete on every variable), how categories were coded (a share of 0–1 or a percent), "
                                 "and whether missing-data codes such as 999 were excluded.",
                       "evidence": "inferred"})
    elif coef_bad and not n_bad:
        causes.append({"category": "implementation", "title": "Same sample, different estimates",
                       "detail": "The sample size matches, so the difference likely comes from the model "
                                 "specification (controls, variable coding, functional form) or weights.",
                       "evidence": "inferred"})
    if se_bad and not coef_bad:
        causes.append({"category": "implementation", "title": "Standard-error estimator",
                       "detail": "Coefficients match but standard errors do not. The variance estimator (HC0–HC3, "
                                 "clustering) or degrees-of-freedom correction probably differs.",
                       "evidence": "inferred"})
    if r2_bad and not coef_bad and not n_bad:
        causes.append({"category": "implementation", "title": "Goodness-of-fit definition",
                       "detail": "R² differs while coefficients match; the paper may report adjusted or pseudo R².",
                       "evidence": "inferred"})
    if mism and not plan.get("materials", {}).get("code"):
        causes.append({"category": "missing_materials", "title": "No authors' code available",
                       "detail": "Without the original code, unstated implementation details had to be inferred.",
                       "evidence": "inferred"})
    if mism and all(r["difference"] is not None and abs(r["difference"]) < 2 * max(
            r["tolerance"].get("value", 0), 1e-9) for r in mism):
        causes.append({"category": "environment", "title": "Rounding or software differences",
                       "detail": "All differences are within twice the rounding tolerance; numerical differences "
                                 "between software packages can explain this.", "evidence": "inferred"})
    return causes
