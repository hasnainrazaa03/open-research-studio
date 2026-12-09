"""Parse a table's printed lines into rows and columns.

Input is a caption from the document builder: ``body_lines`` (the table's text lines), and when the extractor
could measure them, ``body_pos`` (the [x0, x1] of each whitespace token of a line) and ``body_page``.

Positions are what make real tables work. A row that has values in only some columns ("-1.149 -0.860" under
columns 3 and 4) is placed under the columns it is printed in, and empty cells stay empty, so a cell's index is
its true column. Without positions (older documents) cells fill from the left, as before.

Recognised layouts, all found on open-access journal papers:
- regression tables with standard errors on the line below ("(0.047) (0.052)"), model-number headers
  ("VARIABLES (1) (2)", "1 2 3"), indicator rows ("Grade FE Yes No");
- side-by-side statistics per model ("Coef. (z) p", "B SE p"): the coefficient columns become the models;
- summary-statistics tables whose columns are statistics ("Mean  SD  Min  Max");
- group tables with "mean ± (SD)" cells, p-values printed as "<0.05", group headings ("Employment status");
- correlation matrices (recognised so they are not drafted as group summaries; not reproduced yet).
Continued tables arrive as one caption; their repeated header lines are skipped.
"""
from __future__ import annotations

import re
import statistics

_CORE = r"[-−–]?\$?(?:\d[\d,]*[.·]?\d*|\.\d+)%?"  # ("·" is the decimal point in Lancet-style tables: 45·2)
# A printed number with its significance marks: stars, daggers, or a trailing "+" (esttab's 10% level).
NUM = re.compile(rf"^(?:{_CORE}|\({_CORE}\)|\[{_CORE}\])(?:[*†‡§]*|\+)$")
PBOUND = re.compile(r"^[<>≤≥]\s?[-−]?(?:\d+\.?\d*|\.\d+)\**$")
MEANSD = re.compile(r"^(\S+?)\s*±\s*(\S+)$")
# A confidence interval joined from two tokens ("9.13, 18.80"): the space tells it from a thousands separator.
CI = re.compile(rf"^[\[(]?({_CORE}),\s+({_CORE})[\])]?[*†‡§]*$")
CONTINUED_MARK = re.compile(r"^\(?\s*(continued|cont\.?)\s*\)?\.?$|^\(?\s*continued (on|from)\b", re.I)
PANEL = re.compile(r"^panel\s+[A-Z0-9]{1,2}\b", re.I)
# Rows that close a block of grouped rows: they belong to no group heading.
FOOTER_ROW = re.compile(r"^(constant|intercept|observations|n|no\.? of obs\.?|number of \w+|r-?squared|r2|r²|"
                        r"adj(usted)?\.? r\S*|pseudo r\S*|log.?likelihood|aic|bic|f[- ]stat\w*)(?![A-Za-z])", re.I)
LABEL_HEADER = re.compile(r"^(variables?|characteristics?|measures?|items?|indicators?|covariates?|outcomes?|"
                          r"parameters?|paths?|models?)$", re.I)
MODEL_NO = re.compile(r"^\((\d{1,2})\)$|^(\d{1,2})$")
INDICATOR = {"yes", "no", "x", "✓", "✔", "—", "-", "y", "n"}
HEADER_LABEL = re.compile(r"^(variables?|models?|dependent variables?:?|specifications?|columns?|outcomes?:?)$", re.I)
ROLES = [
    ("coef", re.compile(r"^(coef(f|ficients?)?\.?|b|β|beta|estimates?|or|odds ratios?|aor|irr|hr|rr|ame|dy/dx|"
                        r"marginal effects?)$", re.I)),
    ("se", re.compile(r"^\(?(se|s\.e\.?|std\.? ?err(or|\.)?|standard errors?|robust se)\)?$", re.I)),
    ("stat", re.compile(r"^\(?([tz]|t-?stat(istic)?s?|z-?stat(istic)?s?|wald)\)?$", re.I)),
    ("p", re.compile(r"^\(?(p|p-?values?|sig\.?|pr\(>\|?[tz]\|?\))\)?$", re.I)),
    ("ci", re.compile(r"^\(?(95\s?%\s?ci|ci|conf\.? int(erval)?\.?)\)?$", re.I)),
]
STAT_HEADERS = [
    ("mean", re.compile(r"^(mean|average|avg\.?)$", re.I)),
    ("sd", re.compile(r"^(s\.?d\.?|std\.? ?dev\.?|st\.? ?dev\.?|standard deviation)$", re.I)),
    ("min", re.compile(r"^(min\.?|minimum)$", re.I)),
    ("max", re.compile(r"^(max\.?|maximum)$", re.I)),
    ("median", re.compile(r"^(median|p50)$", re.I)),
    ("count", re.compile(r"^(n|obs\.?|observations|count|no\.? of obs\.?)$", re.I)),
]
PAREN_IS_STAT = re.compile(r"\b[tz][- ]?(stat(istic)?s?|values?|ratios?)\b[^.]{0,40}parenthes|parenthes[^.]{0,40}"
                           r"\b[tz][- ]?(stat|value|ratio)|absolute (values? of )?[tz]\b", re.I)
PAREN_IS_SE = re.compile(r"standard errors?[^.]{0,30}(parenthes|brackets)|(parenthes|brackets)[^.]{0,30}standard err",
                         re.I)
DESCRIPTIVE_TITLE = re.compile(r"descriptive|summary statistics|characteristics|\bmeans?\b|sample", re.I)
# Columns of model output that is not a coefficient-per-column regression table (multilevel variance components,
# Bayesian path coefficients, fit statistics): recognised so it is not drafted as a group summary.
MODEL_OUTPUT = re.compile(r"posterior|credib|\bICC\b|\bPCV\b|\bDIC\b|\bPPP\b|\bAIC\b|\bBIC\b|variance|indirect|"
                          r"loading|interval|\bCI\b|estimate|coef|odds ratio|β|\bbeta\b", re.I)
REGRESSION_WORDS = re.compile(r"\b(coef(ficient)?s?|regressions?|odds ratios?|OLS|logit|probit|estimates?|"
                              r"effects? of)\b", re.I)


def parse_number(raw: str) -> tuple[float | None, int, int]:
    """Return (value, decimals, stars) of a printed number such as "-0.259***", "(0.047)", "1,500"."""
    stars = raw.count("*")
    s = re.sub(r"[*†‡§]+$|(?<=[\d)\]])\+$", "", raw).strip("()[]").replace("−", "-").replace("–", "-").replace("$", "").replace("%", "")
    s = re.sub(r"(?<=\d)·(?=\d)", ".", s.replace(",", ""))
    try:
        val = float(s)
    except ValueError:
        return None, 0, stars
    decimals = len(s.split(".")[1]) if "." in s else 0
    return val, decimals, stars


def _is_value(t: str) -> bool:
    if NUM.match(t) or t.lower() in INDICATOR or PBOUND.match(t) or CI.match(t):
        return True
    m = MEANSD.match(t)
    return bool(m and NUM.match(m.group(1)) and NUM.match(m.group(2)))


def _cell(raw: str) -> dict:
    m = MEANSD.match(raw)
    if m and NUM.match(m.group(1)) and NUM.match(m.group(2)):
        v, d, s = parse_number(m.group(1))
        return {"raw": raw, "value": v, "decimals": d, "stars": s, "sd": parse_number(m.group(2))[0]}
    if PBOUND.match(raw):
        return {"raw": raw, "value": None, "decimals": 0, "stars": 0, "bound": True}
    m = CI.match(raw)
    if m:  # a confidence interval "9.13, 18.80": kept as printed, not compared as one number
        return {"raw": raw, "value": None, "decimals": 0, "stars": raw.count("*"),
                "ci": [parse_number(m.group(1))[0], parse_number(m.group(2))[0]]}
    v, d, s = parse_number(raw)
    return {"raw": raw, "value": v, "decimals": d, "stars": s}


EMPTY = {"raw": "", "value": None}


def _centre(t: dict) -> float:
    """Where a value is printed: the centre of its (first) number."""
    return t["c"] if t.get("c") is not None else (t["x0"] + t["x1"]) / 2


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def _joins(prev: str, t: str) -> bool:
    """Tokens printed as one cell: "0.94 ± (0.23)", "< 0.001", "9.13, 18.80"."""
    return (prev.endswith("±") or t.startswith("±") or (prev in {"<", ">", "≤", "≥"} and bool(NUM.match(t)))
            or (bool(re.fullmatch(rf"[\[(]?{_CORE},", prev)) and bool(re.fullmatch(rf"{_CORE}[\])]?[*†‡§]*", t))))


def _tokens(line: str, pos) -> tuple[list[dict], bool]:
    """Whitespace tokens with their positions; a cell printed as several tokens is joined into one."""
    raw = line.split()
    have = isinstance(pos, list) and len(pos) == len(raw)
    out: list[dict] = []
    for i, t in enumerate(raw):
        x0, x1 = (pos[i][0], pos[i][1]) if have else (None, None)
        if out and _joins(out[-1]["t"], t):
            first = out[-1]
            if first.get("c") is None and have and first["x0"] is not None and first["t"] not in {"<", ">", "≤", "≥"}:
                first["c"] = (first["x0"] + first["x1"]) / 2
            first["t"] += " " + t
            first["x1"] = x1
            first["merged"] = True
        else:
            out.append({"t": t, "x0": x0, "x1": x1})
    for tk in out:
        m = MEANSD.match(tk["t"])
        if have and " " not in tk["t"] and m and NUM.match(m.group(1)):
            # "5542.178±(4238.2)" printed without spaces: place it by its mean, not by the whole cell's centre.
            tk["c"] = tk["x0"] + (tk["x1"] - tk["x0"]) * (len(m.group(1)) / 2) / len(tk["t"])
            tk["merged"] = True
    return out, have


def _model_numbers(e: dict) -> list[int] | None:
    """A model-number header such as "(1) (2) (3)", "VARIABLES (1) (2)" or "1 2 3"."""
    vals = e["vals"]
    if not vals or not all(MODEL_NO.match(v["t"]) for v in vals):
        return None
    if e["label"] and not (HEADER_LABEL.match(e["label"]) or (e["label"].isupper() and len(e["label"]) > 3)):
        return None
    parens = vals[0]["t"].startswith("(")
    if len(vals) < (1 if parens else 2):
        return None
    nums = [int(next(g for g in MODEL_NO.match(v["t"]).groups() if g)) for v in vals]
    return nums if nums == list(range(nums[0], nums[0] + len(nums))) else None


def _cluster(xs: list[float], gap: float = 9.0, width: float = 16.0) -> list[float]:
    groups: list[list[float]] = []
    for x in sorted(xs):
        if groups and x - groups[-1][-1] <= gap and x - groups[-1][0] <= width:
            groups[-1].append(x)
        else:
            groups.append([x])
    return [statistics.median(g) for g in groups]


def _spacing(anchors: list[float], k: int) -> float:
    gaps = [abs(anchors[k] - anchors[j]) for j in range(len(anchors)) if j != k]
    return min(gaps) if gaps else 60.0


def _assign(vals: list[dict], anchors: list[float]) -> list[int] | None:
    """Column of each value: the nearest column to the right of the previous value's column."""
    idx, last = [], -1
    for v in vals:
        c = _centre(v)
        k = next((k for k in sorted(range(len(anchors)), key=lambda k: abs(anchors[k] - c)) if k > last), None)
        if k is None:
            return None
        idx.append(k)
        last = k
    return idx


def _header_tokens(entries: list[dict], anchors: list[float]) -> list[list[tuple[int, str]]]:
    """Header words above each column: (header line number, word), for words printed over one column."""
    out: list[list[tuple[int, str]]] = [[] for _ in anchors]
    for li, e in enumerate(entries):
        if not e["have"]:
            continue
        for t in e["label_toks"] + e["vals"]:
            c = _centre(t)
            k = min(range(len(anchors)), key=lambda k: abs(anchors[k] - c))
            sp = _spacing(anchors, k)
            if abs(anchors[k] - c) <= 0.5 * sp + 2 and (t["x1"] - t["x0"]) < 1.6 * sp:
                out[k].append((li, t["t"]))
    return out


def _phrases(e: dict) -> list[dict]:
    """A header line's words grouped into phrases ("Standard deviation", "Model II"): a word space is about a
    quarter of the font size; tight headers put about half an em between column names."""
    out: list[dict] = []
    gap = 0.45 * (e.get("size") or 8.0)
    for t in e["label_toks"] + e["vals"]:
        if out and t["x0"] - out[-1]["x1"] < gap:
            out[-1]["t"] += " " + t["t"]
            out[-1]["x1"] = t["x1"]
        else:
            out.append({"t": t["t"], "x0": t["x0"], "x1": t["x1"]})
    return out


def _names(entries: list[dict], centres: list[float]) -> list[str]:
    """Column names from the header lines above them. A line with fewer phrases than columns is a spanning line
    ("Men  Women" over four columns): each column takes the phrase it sits under."""
    names: list[list[str]] = [[] for _ in centres]
    left = centres[0] - 0.6 * _spacing(centres, 0)
    for e in entries:
        if not e["have"]:
            continue
        ph = [q for q in _phrases(e) if (q["x0"] + q["x1"]) / 2 >= left]  # not the row-label column's header
        if not ph:
            continue
        mid = lambda q: (q["x0"] + q["x1"]) / 2  # noqa: E731
        if len(ph) < len(centres):
            for k, a in enumerate(centres):
                q = min(ph, key=lambda q: abs(mid(q) - a))
                if abs(mid(q) - a) <= (q["x1"] - q["x0"]) / 2 + 0.75 * _spacing(centres, k):
                    names[k].append(q["t"])
        else:
            for q in ph:
                k = min(range(len(centres)), key=lambda k: abs(centres[k] - mid(q)))
                if abs(centres[k] - mid(q)) <= 0.5 * _spacing(centres, k) + 2:
                    names[k].append(q["t"])
    return [" ".join(n)[:60] for n in names]


def _group_like(e: dict, nxt: dict) -> bool:
    """A label-only line just above the first data row is a group heading ("Employment status" above "Employed"),
    not a column header, when it sits in the row-label column and is not a header word such as "Variables"."""
    label = e["label"]
    if not label or len(label.split()) > 6 or LABEL_HEADER.match(label) or PANEL.match(label):
        return False
    if any(next((n for n, rx in STAT_HEADERS + ROLES if rx.match(w)), None) for w in label.split()):
        return False
    if e["have"] and nxt["have"] and e["label_toks"]:
        return max(t["x1"] for t in e["label_toks"]) < min(_centre(v) for v in nxt["vals"]) - 15
    return len(label.split()) <= 4


def _role(text: str) -> str | None:
    return next((name for name, rx in ROLES if rx.match(text.strip())), None)


def parse_table(caption: dict) -> dict:
    lines = caption.get("body_lines", [])
    pos = caption.get("body_pos") or []
    pages = caption.get("body_page") or []
    sizes = caption.get("body_size") or []
    entries = []
    for i, line in enumerate(lines):
        if CONTINUED_MARK.match(line.strip()):
            continue  # "(Continued)" at the foot of a page
        toks, have = _tokens(line, pos[i] if i < len(pos) else None)
        vals: list[dict] = []
        while toks and _is_value(toks[-1]["t"]):
            vals.insert(0, toks.pop())
        entries.append({"label": " ".join(t["t"] for t in toks).strip(), "label_toks": toks, "vals": vals,
                        "line": line.strip(), "have": have, "page": pages[i] if i < len(pages) else None,
                        "size": sizes[i] if i < len(sizes) else None})

    rows: list[dict] = []
    notes: list[str] = []
    header_entries: list[dict] = []
    header_lines: list[str] = []
    model_hdr: dict | None = None
    group: str | None = None
    panel: str | None = None
    prev_set = None  # what the previous line set: "panel", "group" or None
    group_x0: float | None = None   # where the current group heading starts
    group_indented: bool | None = None  # are its rows indented under it? (decided by its first row)

    def x0_of(e: dict) -> float | None:
        toks = e["label_toks"] or e["vals"]
        return toks[0]["x0"] if e["have"] and toks else None

    for idx, e in enumerate(entries):
        set_now = None
        if _model_numbers(e) is not None:
            if model_hdr is None:
                model_hdr = e
            if not rows:
                header_entries.append(e)
                header_lines.append(e["line"])
            prev_set = None
            continue
        if e["vals"] and re.search(r"=\s*$", e["label"]):
            notes.append(f"Printed with the table: {e['line']}")  # "R2 = 0.26": a model annotation, not a row
            continue
        if not e["vals"]:
            # A wrapped row label continues in lower case, after "- >" or "(", as a plural abbreviation ("FEs"),
            # or after a label that stops mid-phrase ("... and", "Grade-").
            prev_label = rows[-1]["label"] if rows else ""
            lower = (bool(re.match(r"^[a-z(\-–>/&+]", e["label"])) or bool(re.fullmatch(r"[A-Z]{1,3}s", e["label"]))
                     or bool(re.search(r"(\b(of|and|or|in|for|with|the|to|by|at|on)|[-–/])$", prev_label))
                     ) and len(e["label"]) < 60
            if PANEL.match(e["label"]):
                panel, group, set_now = e["label"], None, "panel"  # "Panel B: Log of current wage"
            elif lower and prev_set == "panel":
                panel = f"{panel} {e['label']}"
                set_now = "panel"
            elif lower and prev_set == "group":
                group = f"{group} {e['label']}"
                set_now = "group"
            elif not rows:
                nxt = next((x for x in entries[idx + 1:] if x["vals"] or x["label"]), None)
                if nxt is not None and nxt["vals"] and _group_like(e, nxt):
                    group, set_now = e["label"], "group"  # "Major" above "Finance 0.33 0.47": a group heading
                    group_x0, group_indented = x0_of(e), None
                else:
                    header_entries.append(e)
                    header_lines.append(e["line"])
            elif _norm(e["line"]) in {_norm(h) for h in header_lines}:
                pass  # a header repeated on the page a table continues on
            elif lower:
                rows[-1]["label"] = f"{rows[-1]['label']} {e['label']}".strip()  # a wrapped row label
            else:
                group, set_now = e["label"], "group"
                group_x0, group_indented = x0_of(e), None
            prev_set = set_now
            continue
        prev_set = None
        if rows and _norm(e["line"]) in {_norm(h) for h in header_lines}:
            continue
        bracketed = all(v["t"][:1] in "([" for v in e["vals"]) and not any(CI.match(v["t"]) for v in e["vals"])
        prev = rows[-1] if rows else None
        if (bracketed and prev and prev["kind"] == "value" and "_paren" not in prev
                and (not e["label"] or re.match(r"^[a-z]", e["label"]))):
            if e["label"]:
                prev["label"] = f"{prev['label']} {e['label']}"
            prev["_paren"] = e  # standard errors (or t statistics) printed under the coefficients
            continue
        kind = "indicator" if all(v["t"].lower() in INDICATOR for v in e["vals"]) else "value"
        if not rows and kind == "indicator" and all(len(v["t"]) == 1 for v in e["vals"]):
            header_entries.append(e)  # "Variables Mean SD Min Max N": the last header word is not a "No"
            header_lines.append(e["line"])
            continue
        if kind == "indicator" or FOOTER_ROW.match(e["label"]):
            group = None  # controls, fixed effects, N and R² close the block of grouped rows above them
        elif group is not None and group_x0 is not None and x0_of(e) is not None:
            # Categories are often indented under their heading; a row back at the heading's indent is a new
            # top-level variable (e.g. "GPA" after the categories of "Industry"), so the group ends there.
            if group_indented is None:
                group_indented = x0_of(e) > group_x0 + 2
            elif group_indented and x0_of(e) <= group_x0 + 1.5:
                group = None
        rows.append({"label": e["label"], "kind": kind, "group": group, "panel": panel, "page": e["page"], "_e": e})

    # Columns: from the model-number header's positions, else from where values are printed, else by count.
    lines_with_vals = [r["_e"] for r in rows] + [r["_paren"] for r in rows if "_paren" in r]
    anchors: list[float] | None = None
    if model_hdr is not None and model_hdr["have"]:
        anchors = [_centre(v) for v in model_hdr["vals"]]
    elif lines_with_vals and sum(e["have"] for e in lines_with_vals) >= 0.6 * len(lines_with_vals):
        # Columns come from where single numbers are printed. Cells joined from several tokens ("0.94 ± (0.23)",
        # "9.13, 18.80") add a column only where no single-number column is near; words such as "Yes" used as
        # row labels do not make columns.
        placed = [e for e in lines_with_vals if e["have"]]
        plain = [_centre(v) for e in placed for v in e["vals"]
                 if not v.get("merged") and (NUM.match(v["t"]) or PBOUND.match(v["t"]))]
        anchors = _cluster(plain or [_centre(v) for e in placed for v in e["vals"]])
        joined = [_centre(v) for e in placed for v in e["vals"] if v.get("merged")]
        if plain and joined:
            sp = min((b - a for a, b in zip(anchors, anchors[1:])), default=30.0)
            far = [x for x in joined if min(abs(x - a) for a in anchors) > 0.5 * sp]
            if far:
                anchors = sorted(anchors + _cluster(far))
    unplaced: list[str] = []

    def place(e: dict, n: int, indicator: bool = False) -> list[dict]:
        """The row's cells in their printed columns. With measured columns, a row that cannot be placed is left
        empty rather than guessed (its numbers would otherwise be compared under the wrong column)."""
        cells = [dict(EMPTY) if not indicator else {"raw": ""} for _ in range(n)]
        vals = list(e["vals"])
        if anchors:
            idx = None
            if e["have"]:
                tol = 0.6 * _spacing(anchors, 0)
                vals = [v for v in vals if _centre(v) >= anchors[0] - tol]
                idx = _assign(vals, anchors)
            elif len(vals) == n:
                idx = list(range(n))
            if idx is None:
                return None
        else:
            idx = list(range(min(len(vals), n)))
        for k, v in zip(idx, vals):
            cells[k] = {"raw": v["t"]} if indicator else _cell(v["t"])
        return cells

    for r in rows:
        e = r["_e"]
        if anchors and e["have"]:
            tol = 0.6 * _spacing(anchors, 0)
            lead = [v for v in e["vals"] if _centre(v) < anchors[0] - tol]
            if lead and len(lead) < len(e["vals"]):  # a number that is part of the row label ("Wave 2")
                r["label"] = f"{r['label']} {' '.join(v['t'] for v in lead)}".strip()
    n = len(anchors) if anchors else max((len(r["_e"]["vals"]) for r in rows), default=0)
    for r in rows:
        cells = place(r["_e"], n, r["kind"] == "indicator")
        if cells is None:
            # Keep the label readable (the numbers it swallowed are not part of it) and say which row it is.
            toks = r["label"].split()
            cut = next((i for i, t in enumerate(toks) if _is_value(t) or re.match(r"^[\d(<>≤≥−\-]", t)), len(toks))
            r["label"] = " ".join(toks[:cut]) or r["label"]
            r["printed"] = r["_e"]["line"]
            r["unplaced"] = True
            unplaced.append(r["label"])
            cells = [dict(EMPTY) if r["kind"] != "indicator" else {"raw": ""} for _ in range(n)]
        r["values"] = cells
        if "_paren" in r:
            se = place(r.pop("_paren"), n)
            if se is not None:
                r["se"] = se
    if unplaced:
        names = ", ".join(f"“{u}”" for u in unplaced[:4]) + (" and others" if len(unplaced) > 4 else "")
        notes.append(f"The values of {names} could not be lined up with the table's columns, so they were left "
                     "out. Add them by hand if you need them.")

    # Column names
    columns = [f"Column {i + 1}" for i in range(n)]
    if model_hdr is not None and len(model_hdr["vals"]) == n:
        columns = [f"({int(next(g for g in MODEL_NO.match(v['t']).groups() if g))})" for v in model_hdr["vals"]]
    elif anchors and any(e["have"] for e in header_entries):
        columns = [nm or f"Column {i + 1}" for i, nm in enumerate(_names(header_entries, anchors))]
    else:
        for hl in header_lines:
            toks = hl.split()
            groups: list[list[str]] = []
            for t in toks:
                if t[:1].isupper() or not groups:
                    groups.append([t])
                else:
                    groups[-1].append(t)
            if len(groups) == n:
                columns = [" ".join(g) for g in groups]
                break

    # Side-by-side statistics per model ("Coef. (z) p" repeated): one model per coefficient column.
    layout = "columns"
    heads = _header_tokens(header_entries, anchors) if anchors else None
    if heads and model_hdr is None:
        last = max((li for h in heads for li, _ in h), default=None)
        roles = [_role(" ".join(w for li, w in h if li == last)) if h else None for h in heads]
        if last is not None and "coef" in roles and all(roles):
            starts = [k for k, ro in enumerate(roles) if ro == "coef"]
            spans = [(s, (starts[i + 1] if i + 1 < len(starts) else n)) for i, s in enumerate(starts)]
            centres = [statistics.mean(anchors[s:t]) for s, t in spans]
            upper = [e for li, e in enumerate(header_entries) if li != last]
            names = [nm or f"Model {i + 1}" for i, nm in enumerate(_names(upper, centres))]
            for r in rows:
                cells, se = r["values"], r.get("se")
                r["values"] = [cells[s] for s, _ in spans]
                se_cols = [next((k for k in range(s, t) if roles[k] == "se"), None) for s, t in spans]
                if any(k is not None for k in se_cols) and r["kind"] == "value":
                    r["se"] = [cells[k] if k is not None else dict(EMPTY) for k in se_cols]
                elif se:
                    r["se"] = [se[s] for s, _ in spans]
                extra = {}
                for i, (s, t) in enumerate(spans):
                    for k in range(s, t):
                        if roles[k] in {"stat", "p", "ci"} and cells[k].get("raw"):
                            extra[f"{roles[k]}:{names[i]}"] = cells[k]["raw"]
                if extra:
                    r["printed_alongside"] = extra
            columns = names
            n = len(names)
            layout = "statistics_per_model"
            if "stat" in roles or "p" in roles:
                notes.append("Test statistics and p-values printed beside the coefficients are shown but not "
                             "compared.")

    context = " ".join(header_lines) + " " + caption.get("note", "") + " " + caption.get("title", "")
    has_paren_rows = any("se" in r for r in rows) and layout == "columns"
    paren_kind = "se"
    if has_paren_rows and PAREN_IS_STAT.search(context) and not PAREN_IS_SE.search(context):
        paren_kind = "stat"
    elif (has_paren_rows and model_hdr is None and DESCRIPTIVE_TITLE.search(caption.get("title", ""))
          and not REGRESSION_WORDS.search(caption.get("title", "")) and not PAREN_IS_SE.search(context)):
        paren_kind = "sd"
    if paren_kind != "se":
        for r in rows:
            if "se" in r:
                r[paren_kind] = r.pop("se")
        notes.append("The values in parentheses are " + ("t or z statistics, not standard errors, so they are not "
                     "compared." if paren_kind == "stat" else "standard deviations of the means above them."))

    # Statistics in columns ("Mean  SD  Min  Max")?
    column_stats = None
    if layout == "columns" and model_hdr is None and n >= 2:
        st = [next((name for name, rx in STAT_HEADERS if rx.match(c.strip())), None) for c in columns]
        if all(st):
            column_stats = st
            layout = "statistics_in_columns"

    value_rows = [r for r in rows if r["kind"] == "value"]
    correlation = False
    if len(value_rows) >= 3 and n >= 3:
        diag = [next((k for k, c in enumerate(r["values"]) if c.get("raw") in {"1", "1.00", "1.000"}), None)
                for r in value_rows]
        hits = [k for k in diag if k is not None]
        correlation = len(hits) >= 0.6 * len(value_rows) and hits == sorted(hits) and len(set(hits)) == len(hits)
    stat_rows = any(re.match(r"(observations|no\.? of obs|number of observations|n|r-?squared|adj(usted)?\.? r|r2|"
                             r"r²|pseudo r|log.?likelihood)\b", r["label"], re.I) for r in rows)
    if correlation:
        classification = "correlation"
    elif layout == "statistics_per_model" or (paren_kind in {"se", "stat"} and has_paren_rows) or (
            stat_rows and (model_hdr is not None or REGRESSION_WORDS.search(context))):
        classification = "regression"
    elif value_rows and layout == "columns" and MODEL_OUTPUT.search(" ".join(columns + header_lines)):
        classification = "model_output"
    elif value_rows:
        classification = "descriptive"
    else:
        classification = "unknown"

    panels = []
    for r in rows:
        r.pop("_e", None)
        for k in ("group", "panel", "page"):
            if r.get(k) is None:
                r.pop(k, None)
        if r.get("panel") and r["panel"] not in panels:
            panels.append(r["panel"])
    out = {"columns": columns, "rows": rows, "header_lines": header_lines, "classification": classification,
           "layout": layout, "positioned": bool(anchors), "notes": notes}
    if column_stats:
        out["column_stats"] = column_stats
    if len(panels) > 1:
        out["panels"] = panels
    return out


def split_panels(table: dict) -> list[tuple[str, dict]]:
    """One table per panel ("Panel A: Log of starting wage"), for tables that stack several outcomes under the
    same column numbers. Value rows stay in their panel; rows of indicators (controls, fixed effects) are printed
    once for the whole table and apply to every panel."""
    out = []
    panels = table.get("panels", [])
    if not panels:
        return out
    is_n = lambda r: re.match(r"^(observations|n|no\.? of obs|number of observations)$", r["label"], re.I)  # noqa: E731
    shared_n = [r for r in table["rows"] if is_n(r) and r.get("panel") == (panels[-1] if panels else None)]
    if shared_n and any(is_n(r) for r in table["rows"] if r.get("panel") != panels[-1]):
        shared_n = []  # each panel prints its own N
    for name in panels:
        rows = [r for r in table["rows"] if r.get("panel") == name or r["kind"] == "indicator"
                or (r in shared_n and name != panels[-1])]
        out.append((name, {**table, "rows": rows, "panels": [name]}))
    return out
