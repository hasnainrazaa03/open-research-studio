"""Source-linked research walkthrough.

Evidence labels (never mixed up):
  stated      the item quotes the paper directly (page + section + quote)
  supplement  found in supplementary materials or code (file + line)
  inferred    the system's interpretation; the supporting passages are listed
  missing     the paper does not provide this, or leaves it ambiguous

The heuristic builder below works offline. When an LLM provider is configured, its items are merged
in, but every quote it cites is verified against the PDF text first (see assistant.py).
"""
from __future__ import annotations

import re
from collections import defaultdict

from .document import source_for_sentence

TOPICS: list[dict] = [
    {"key": "question", "title": "Research question", "description": "What the study sets out to answer.",
     "cues": [(r"research question", 4), (r"\b(this|the present|our) (paper|study|article) "
                                         r"(examines|investigates|asks|studies|explores|tests|estimates)", 3),
              (r"\bwe (ask|examine|investigate|study) (whether|how|if|the)", 3), (r"\bwhether\b", 1),
              (r"\b(aim|purpose|goal|objective) of (this|the) (paper|study)", 3), (r"\?$", 1)],
     "sections": r"abstract|introduction", "max": 3},
    {"key": "motivation", "title": "Why it matters", "description": "The motivation and the gap the study fills.",
     "cues": [(r"\bmatters?\b", 2), (r"\bpolicy\b", 1.5), (r"little is known|gap|understudied|few studies", 3),
              (r"important|concern|investing|lack", 1.5)],
     "sections": r"introduction|background", "max": 3},
    {"key": "hypotheses", "title": "Hypotheses and claims", "description": "What the authors expected to find.",
     "cues": [(r"\bH\d\b", 4), (r"hypothes", 3), (r"\bwe (expect|predict|anticipate)", 3), (r"\bclaim", 1)],
     "sections": r"hypothes|background|theory|introduction", "max": 4},
    {"key": "design", "title": "Study design", "description": "How the study is set up to answer the question.",
     "cues": [(r"cross-sectional|longitudinal|panel|single wave|waves", 3),
              (r"randomi[sz]ed|random assignment|experiment|quasi-experiment|natural experiment", 3),
              (r"difference-in-differences|regression discontinuity|instrumental variable|event study", 3),
              (r"\bdesign\b", 2), (r"observational", 2)],
     "sections": r"data|method|design|sample", "max": 3},
    {"key": "data", "title": "Data source, population and sample",
     "description": "Where the data come from and who is included.",
     "cues": [(r"\bdata (come|are drawn|were collected|are from)", 4), (r"\bsurvey\b", 1.5),
              (r"\b(respondents|participants|observations|households|individuals|students)\b", 1.5),
              (r"\bsample\b", 2), (r"\bN\s*=\s*\d", 3), (r"\b\d{1,3}(,\d{3})+\b", 1), (r"\bextract\b", 1)],
     "sections": r"data|sample|participants", "max": 5},
    {"key": "variables", "title": "Variables and definitions",
     "description": "How outcomes, exposures and controls are measured.",
     "cues": [(r"\bcoded\b|\bequals 1\b|\bdefined as\b|indicator|dummy", 3), (r"\(\w+_?\w*\)", 1.5),
              (r"dependent variable|outcome|independent variable|covariate|control variables?", 3),
              (r"measured|self-reported|categories", 1.5)],
     "sections": r"measures|variables|data", "max": 6},
    {"key": "processing", "title": "Data preparation",
     "description": "Filtering, cleaning and transformations applied before analysis.",
     "cues": [(r"\b(restrict|exclud|drop|remov|omit)", 3), (r"missing", 2), (r"log-?transform|logarithm|\blog\b", 3),
              (r"winsori[sz]|standardi[sz]|impute|recode|trimm", 3), (r"\bclean", 2)],
     "sections": r"data|sample|measures|method", "max": 5},
    {"key": "methods", "title": "Methods and models",
     "description": "Statistical models, tests and evaluation metrics.",
     "cues": [(r"regression|regress|OLS|least squares|logit|probit|linear probability", 3),
              (r"standard errors|robust|cluster", 2.5), (r"fixed effects|random effects", 2.5),
              (r"t-test|chi-square|ANOVA|bootstrap|cross-validation|random forest|confidence interval", 2.5),
              (r"\bestimate[sd]?\b|\bmodel", 1.5), (r"specification", 2), (r"software|python|stata|\bR\b|spss", 1.5)],
     "sections": r"method|analysis|strategy|empirical", "max": 6},
    {"key": "findings", "title": "Main findings", "description": "What the authors report and how it answers the question.",
     "cues": [(r"\bwe find\b|results (show|indicate|suggest)|support", 3), (r"percentage points?|\bpercent\b|%", 2),
              (r"associated with|higher|lower|increase|decrease|significant", 1.5), (r"\(Table \d|Figure \d", 1.5)],
     "sections": r"results|findings|abstract|conclusion", "max": 5},
    {"key": "limitations", "title": "Limitations and assumptions",
     "description": "Caveats the authors state themselves.",
     "cues": [(r"limitation", 4), (r"cannot|can not|unable to|rule out", 2.5), (r"\bbias", 2.5),
              (r"should (not )?be interpreted|caution|causal", 2.5), (r"measured with error|self-reported", 2),
              (r"future research", 1.5), (r"\bassum", 2)],
     "sections": r"discussion|limitation|conclusion", "max": 6},
]

DESIGNS = [
    ("Randomized experiment", r"randomi[sz]ed (controlled )?trial|random(ly)? assign|\bRCT\b|field experiment"),
    ("Quasi-experimental design", r"difference-in-differences|regression discontinuity|instrumental variable|"
                                  r"natural experiment|synthetic control|event study"),
    ("Observational panel / longitudinal study", r"\bpanel\b|longitudinal|repeated measures|multiple waves"),
    ("Observational cross-sectional study", r"cross-sectional|single wave|one point in time"),
    ("Qualitative study", r"semi-structured interview|thematic analysis|focus group|qualitative"),
]


def _score(sentence: dict, topic: dict) -> float:
    text = sentence["text"]
    s = 0.0
    for pat, w in topic["cues"]:
        if re.search(pat, text, flags=re.I if not pat.startswith(r"\bH") and "N\\s" not in pat else 0):
            s += w
    if s and re.search(topic["sections"], sentence["section"] or "", re.I):
        s += 1.5
    if re.search(r"^references|bibliography", sentence["section"] or "", re.I):
        s = 0
    return s


def _item(topic: str, text: str, evidence: str, sources: list[dict], note: str = "", **extra) -> dict:
    return {"topic": topic, "text": text, "evidence": evidence, "sources": sources, "note": note, **extra}


def _find(document: dict, pattern: str, flags=re.I) -> list[dict]:
    return [s for s in document["sentences"] if re.search(pattern, s["text"], flags)]


def extract_variables(document: dict, data_columns: list[str], codebook: list[dict]) -> list[dict]:
    """Variables named in the paper as 'Label (var_name)', plus codebook entries."""
    cols = {c.lower(): c for c in data_columns}
    found: dict[str, dict] = {}
    pat = re.compile(r"([A-Za-z][A-Za-z\-' ]{2,60}?)\s*\(([A-Za-z_][A-Za-z0-9_]{1,40})\)")
    outcome_sents = _find(document, r"dependent variable|outcome|models? of")
    control_sents = _find(document, r"control variables?|controls (are|include)")
    for s in document["sentences"]:
        for m in pat.finditer(s["text"]):
            var = m.group(2)
            if var.isupper() and len(var) <= 4 or var.lower() in {"ols", "table", "figure", "see", "and", "or"}:
                continue
            if not (re.search(r"[_a-z]", var) and (var.lower() in cols or "_" in var or var.islower())):
                continue
            label = m.group(1).strip()
            label = re.split(r"\b(?:include|includes|including|and|of|for|with|as|is|are|provides|an|a|the)\b",
                             label)[-1].strip(" ,")
            label = " ".join(label.split()[-5:])
            label = label[:1].upper() + label[1:] if label else var
            if var not in found:
                found[var] = {"name": var, "label": label, "definition": s["text"], "evidence": "stated",
                              "sources": [source_for_sentence(document, s)], "role": "other",
                              "in_data": (var.lower() in cols) if data_columns else None}
    for cap in document.get("captions", []):
        m = re.search(r"dependent variable is (\w+)", cap.get("note", ""), re.I)
        if m and m.group(1) in found:
            found[m.group(1)]["role"] = "outcome"
    for v in found.values():
        if v["role"] == "outcome":
            continue
        if any(v["name"] in s["text"] for s in control_sents):
            v["role"] = "control"
        elif any(re.search(rf"\b{re.escape(v['name'])}\b", s["text"]) and re.search("dependent|outcome", s["text"],
                                                                                    re.I) for s in outcome_sents):
            v["role"] = "outcome"
    # key variables: named in the research question / hypotheses (and not already outcome/control)
    q_sents = _find(document, r"research question|\bH\d\b|hypothes|whether")
    stop = {"the", "a", "an", "of", "in", "on", "and", "or", "to", "for", "with", "respondents", "household"}
    for v in found.values():
        words = [w for w in re.findall(r"[a-z]+", v["label"].lower()) if w not in stop and len(w) > 3]
        if v["role"] == "other" and words and any(all(w[:6] in s["text"].lower() for w in words[:2])
                                                   for s in q_sents):
            v["role"] = "key"
    for e in codebook:
        key = e["name"]
        src = {"kind": "supplement", "file_id": e["file_id"], "file_name": e["file_name"], "line": e["line"],
               "quote": f"{e['name']}: {e['definition']}" + (f" ({e['values']})" if e.get("values") else "")}
        if key in found:
            found[key]["codebook"] = e["definition"] + (f" — values: {e['values']}" if e.get("values") else "")
            found[key]["sources"].append(src)
        else:
            found[key] = {"name": key, "label": e["definition"][:60], "definition": e["definition"],
                          "evidence": "supplement", "sources": [src], "role": "other",
                          "codebook": e["definition"], "in_data": (key.lower() in cols) if data_columns else None,
                          "note": "Listed in the codebook; not mentioned in the paper text."}
    return list(found.values())


def unclear_checks(document: dict, variables: list[dict], code_hits: list[dict], data_profile: dict | None,
                   materials: dict) -> list[dict]:
    """Generic checklist of details a replicator needs. Returns 'missing' items (some resolved by supplements)."""
    out = []
    full = " ".join(s["text"] for s in document["sentences"])

    def code_lines(kind: str, pattern: str | None = None) -> list[dict]:
        return [h for h in code_hits if h["kind"] == kind and (pattern is None or re.search(pattern, h["code"], re.I))]

    def add(key: str, text: str, why: str, related: list[dict] | None = None, resolution: dict | None = None):
        out.append(_item("unclear", text, "missing", [source_for_sentence(document, s) for s in (related or [])][:2],
                         note=why, check=key, resolution=resolution))

    def resolve(hits: list[dict], summary: str) -> dict | None:
        if not hits:
            return None
        h = hits[0]
        return {"evidence": "supplement", "text": summary,
                "sources": [{"kind": "code", "file_id": h["file_id"], "file_name": h["file_name"], "line": h["line"],
                             "quote": h["code"]} for h in hits[:3]]}

    # Standard errors
    se_sents = _find(document, r"standard errors?")
    if not se_sents:
        if _find(document, r"regression|OLS|logit|model"):
            add("standard_errors", "The paper does not say how standard errors were computed.",
                "Standard errors determine confidence intervals and significance stars.",
                resolution=resolve(code_lines("standard_errors"), "The code specifies the standard-error estimator."))
    elif not re.search(r"HC[0-3]|cluster|bootstrap|Huber|White|Eicker|classical|homoskedastic", full, re.I):
        hits = code_lines("standard_errors")
        add("standard_errors", "Robust standard errors are mentioned, but not which estimator (HC0, HC1, HC2, HC3) "
                               "or whether they are clustered.",
            "Different robust estimators give slightly different standard errors and stars.", se_sents,
            resolve(hits, f"The analysis code uses: {hits[0]['code']}" if hits else ""))

    # Software and versions
    sw = _find(document, r"\b(python|stata|spss|sas|matlab|julia|statsmodels|R version|R \(|in R\b|lme4|"
                         r"scikit-learn|tidyverse)\b")
    if not sw:
        add("software", "The software used for the analysis is not reported.",
            "Packages differ in defaults (e.g. degrees-of-freedom corrections), which can change results slightly.",
            resolution=resolve(code_lines("software"), "Imports in the analysis code identify the software."))
    elif not re.search(r"version\s*\d|\b\d+\.\d+(\.\d+)?\b(?!\s*(percent|%|hours|points))", " ".join(
            s["text"] for s in sw)):
        add("software_version", "Software is named, but versions are not reported.",
            "Results can shift slightly across package versions.", sw)

    # Random seed (only relevant for stochastic methods)
    if re.search(r"bootstrap|random forest|cross-validation|random split|simulation|permutation|k-means|"
                 r"multiple imputation|train(ing)? set", full, re.I) and not re.search(r"\bseed\b", full, re.I):
        add("seed", "Stochastic methods are used, but no random seed is reported.",
            "Without the seed, resampling or model-training results will differ slightly on every run.",
            resolution=resolve(code_lines("seed"), "The code sets a random seed."))

    # Weights
    w_sents = _find(document, r"\bweight(s|ed|ing)?\b")
    if w_sents and not re.search(r"\b(weighted|unweighted|we (use|apply) the (sampling )?weights|"
                                 r"estimates are weighted|without weights)\b", full, re.I):
        hits = code_lines("weights")
        add("weights", "A sampling weight is described, but the paper does not say whether estimates are weighted.",
            "Weighted and unweighted estimates can differ substantially.", w_sents,
            resolve(hits, "The code passes weights to the model.") if hits else
            ({"evidence": "supplement", "text": "The analysis code contains no weighting, which suggests unweighted "
                                                "estimates.", "sources": [{"kind": "code", **_first_model_line(code_hits)}]}
             if _first_model_line(code_hits) else None))

    # Log transform of variables that may contain zeros
    log_sents = _find(document, r"log-?transform|\blog(arithm)?\b|\bln\b")
    if log_sents and not re.search(r"log\s*\(\s*\w+\s*\+\s*1|plus one|\+ ?1\)|inverse hyperbolic|zero", full, re.I):
        zeros_note = ""
        if data_profile:
            for col in data_profile.get("columns", []):
                n_zero = (col.get("stats") or {}).get("n_zero") or 0
                if n_zero and any(col["name"] in s["text"] or col["name"].replace("_", " ") in s["text"].lower()
                                  for s in log_sents + _find(document, re.escape(col["name"]))):
                    if any(re.search(r"log", s["text"], re.I) and (col["name"].split("_")[-1] in s["text"].lower())
                           for s in log_sents):
                        zeros_note = f" The uploaded data has {n_zero} zero values in '{col['name']}'."
        hits = code_lines("filter", r">\s*0\b") + code_lines("transform", r"log1p|\+\s*1\)")
        add("log_zero", "A log transformation is applied, but the paper does not say how zero (or negative) values "
                        "were handled." + zeros_note,
            "log(0) is undefined: dropping zeros and using log(x+1) give different samples and estimates.", log_sents,
            resolve(hits, f"The analysis code handles this explicitly: {hits[0]['code']}" if hits else ""))

    # Data collection timing
    data_secs = [s for s in document["sentences"] if re.search(r"data|sample", s["section"] or "", re.I)]
    if data_secs and not any(re.search(r"\b(19[5-9]\d|20[0-4]\d)\b", s["text"]) for s in data_secs):
        add("timing", "The paper does not state when the data were collected (year or period).",
            "Timing matters for interpreting results and for obtaining the same data release.", data_secs[:1])

    # Sample size
    if not re.search(r"\bN\s*=\s*\d|\b\d[\d,]*\s+(respondents|participants|observations|individuals|households|"
                     r"students|firms|counties|districts)", full, re.I):
        add("sample_size", "The analytic sample size is not clearly stated.",
            "The number of observations is the first check of a reproduction.")

    # Missing data handling
    if not _find(document, r"missing"):
        add("missing_data", "The paper does not describe how missing values were handled.",
            "Listwise deletion, imputation and indicator methods give different samples.",
            resolution=resolve(code_lines("filter", r"dropna|na\.omit|complete"), "The code drops incomplete rows."))

    # Data / code availability
    if not _find(document, r"(data|code).{0,40}(available|provided|supplementary|repository|replication)|"
                           r"(available|provided).{0,40}(data|code)"):
        add("availability", "The paper does not say where the data or code can be obtained.",
            "Without the original data and code, a reproduction has to rebuild the analysis from the text.")
    if not materials.get("has_data"):
        add("data_not_uploaded", "No dataset has been added to this project yet.",
            "A computational reproduction needs the data the paper used. Add it under Materials.")

    # Variables referenced in the paper but absent in the data
    if data_profile:
        missing_vars = [v["name"] for v in variables if v.get("in_data") is False and v["evidence"] == "stated"]
        if missing_vars:
            add("vars_missing_in_data", "Variables named in the paper are not in the uploaded data: "
                + ", ".join(missing_vars[:8]) + ".",
                "They may be constructed from other columns; the construction would need to be inferred.")
    return out


def _first_model_line(code_hits: list[dict]) -> dict | None:
    h = next((h for h in code_hits if h["kind"] == "model"), None)
    if not h:
        return None
    return {"file_id": h["file_id"], "file_name": h["file_name"], "line": h["line"], "quote": h["code"]}


def build_walkthrough_heuristic(document: dict, data_profile: dict | None, codebook: list[dict],
                                code_hits: list[dict], materials: dict) -> dict:
    data_columns = [c["name"] for c in (data_profile or {}).get("columns", [])]
    scored: dict[str, list[tuple[float, dict]]] = defaultdict(list)
    for sent in document["sentences"]:
        if len(sent["text"]) < 25:
            continue
        scores = sorted(((_score(sent, t), t["key"]) for t in TOPICS), reverse=True)
        for sc, key in scores[:2]:
            if sc >= 3:
                scored[key].append((sc, sent))

    topics = []
    for t in TOPICS:
        best = sorted(scored.get(t["key"], []), key=lambda x: -x[0])[: t["max"]]
        best.sort(key=lambda x: int(x[1]["id"][1:]))
        items = [_item(t["key"], s["text"], "stated", [source_for_sentence(document, s)]) for _, s in best]
        topics.append({"key": t["key"], "title": t["title"], "description": t["description"], "items": items})
    by_key = {t["key"]: t for t in topics}

    # Design (inferred classification, with the supporting passages)
    full = " ".join(s["text"] for s in document["sentences"])

    def design_score(pat: str) -> tuple[float, list[dict]]:
        hits = []
        score = 0.0
        for s in _find(document, pat):
            if re.search(r"future (research|work|studies)|should use|could use|would (allow|require)",
                         s["text"], re.I):
                continue
            w = 0.5 if re.search(r"discussion|limitation|conclusion", s["section"] or "", re.I) else 2.0
            score += w
            hits.append(s)
        return score, hits

    ranked = sorted(((design_score(pat), label) for label, pat in DESIGNS), key=lambda x: -x[0][0])
    ranked = [r for r in ranked if r[0][0] > 0]
    if ranked:
        (_, support), label = ranked[0]
        causal = re.search(r"(not|cannot|should not) be interpreted as causal|rather than causal|"
                           r"not causal|associations? rather", full, re.I)
        extra = ""
        if label.startswith("Observational"):
            extra = (" There is no random assignment, so estimates describe associations; the authors also say "
                     "this explicitly." if causal else
                     " There is no random assignment, so estimates are associations unless the paper provides "
                     "an identification strategy.")
        by_key["design"]["items"].insert(0, _item(
            "design", f"{label}.{extra}", "inferred", [source_for_sentence(document, s) for s in support[:3]],
            note="Classification made by the system from the passages listed as evidence."))
    else:
        by_key["design"]["items"].insert(0, _item("design", "The study design is not described explicitly.", "missing",
                                                  [], note="Look for how participants/units were selected and "
                                                           "whether anything was randomized."))

    # Supplementary evidence from code
    for kind, topic, label in [("filter", "processing", "Data preparation in code"),
                               ("transform", "processing", "Transformation in code"),
                               ("model", "methods", "Model specification in code"),
                               ("standard_errors", "methods", "Standard errors in code")]:
        hits = [h for h in code_hits if h["kind"] == kind][:4]
        for h in hits:
            by_key[topic]["items"].append(_item(
                topic, f"{label}: `{h['code']}`", "supplement",
                [{"kind": "code", "file_id": h["file_id"], "file_name": h["file_name"], "line": h["line"],
                  "quote": h["code"]}]))

    variables = extract_variables(document, data_columns, codebook)
    for v in variables:
        if v["evidence"] == "supplement":
            continue
    # Variables topic: summarise into items as well (definition sentences already captured above)
    unclear = unclear_checks(document, variables, code_hits, data_profile, materials)
    topics.append({"key": "unclear", "title": "Missing or unclear details",
                   "description": "Details a replicator needs that the paper does not provide or leaves ambiguous.",
                   "items": unclear})

    sequence = []
    for i, c in enumerate(document.get("captions", []), start=1):
        sec = next((s["title"] for s in document["sections"] if s["id"] == c["section_id"]), "")
        sequence.append({"order": i, "label": c["label"], "title": c["title"], "page": c["page"], "kind": c["kind"],
                         "section": sec, "target_id": c["id"]})
    seq_items = []
    if sequence:
        seq_items.append(_item(
            "sequence", "Analyses appear in this order: " + "; ".join(f"{s['label']} ({s['title'][:70]})"
                                                                     for s in sequence) + ".",
            "inferred", [{"kind": "paper", "file_id": document["file_id"], "file_name": document["file_name"],
                          "page": s["page"], "section": s["section"], "quote": f"{s['label']}. {s['title']}"}
                         for s in sequence],
            note="Order inferred from where the tables and figures appear in the paper."))
    for s in _find(document, r"\b(first|second|third|final) (specification|model|step|stage)|\bthen\b|"
                             r"robustness|we (next|then|also) (estimate|compare|test)"):
        seq_items.append(_item("sequence", s["text"], "stated", [source_for_sentence(document, s)]))
    topics.insert(len(topics) - 2, {"key": "sequence", "title": "Sequence of analyses",
                                    "description": "The order of experiments and analyses.", "items": seq_items[:6]})

    for t in topics:
        for j, it in enumerate(t["items"]):
            it["id"] = f"{t['key']}-{j + 1}"

    return finalize(document, topics, variables, sequence)


def finalize(document: dict, topics: list[dict], variables: list[dict], sequence: list[dict]) -> dict:
    counts: dict[str, int] = defaultdict(int)
    for t in topics:
        for it in t["items"]:
            counts[it["evidence"]] += 1
            if it.get("resolution"):
                counts["resolved_by_supplement"] += 1
    for v in variables:
        counts["variables_" + v["evidence"]] += 1

    def first(key: str) -> dict | None:
        t = next((t for t in topics if t["key"] == key), None)
        if not t or not t["items"]:
            return None
        substantive = [i for i in t["items"] if len(i["text"]) >= 50 and i["evidence"] != "supplement"]
        return substantive[0] if substantive else t["items"][0]

    glance = []
    for key, label in [("question", "Question"), ("design", "Design"), ("data", "Data"),
                       ("findings", "Main finding"), ("limitations", "Key caveat")]:
        it = first(key)
        glance.append({"label": label, "item_id": it["id"] if it else None, "text": it["text"] if it else None,
                       "evidence": it["evidence"] if it else "missing"})
    return {"title": document["title"], "topics": topics, "variables": variables, "sequence": sequence,
            "at_a_glance": glance, "counts": dict(counts)}
