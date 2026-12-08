"""Consistency checks on a paper's printed numbers, before anything is reproduced.

Each detected table is checked against arithmetic that any correct table must satisfy:

  percent   a share of people or units (a row labelled "… (%)" or "percent", not a rate, change, percentile,
            difference or percentage points) outside 0–100
  grim      such a share, or an explicit mean of a column the data says holds whole numbers, that no count out of the
            row's N can give once rounded to the printed decimals (the GRIM test, Brown & Heathers 2016); an "n (%)"
            cell is checked as n / N × 100 instead
  range     in a summary-statistics table: a mean outside its min–max, a negative standard deviation, a minimum above
            the maximum, or a standard deviation larger than any data within that min–max can have
  stars     in a regression table: more stars than the printed coefficient and standard error can give at any value
            they round from (normal approximation, two-sided, the table's own legend). Fewer stars than z suggests is
            only a note: a t distribution with few degrees of freedom or clusters gives larger p-values.

Precision comes first: a check runs only where its inputs are unambiguous, and a skip says why. The N used, and where
it came from, is part of every flag. Flags are never verdicts on the paper.
"""
from __future__ import annotations

import math
import re

from .verdicts import significance_legend, star_text, stars_for

# A share of people or units: "(%)", "percent", "share (%)" — but not these, which are percentages of something else.
PCT_LABEL = re.compile(r"\(%\)|%\s*$|\bper ?cent\b|\bpercent\b|\(pct\)", re.I)
NOT_A_SHARE = re.compile(r"\brates?\b|\bchange|\bgrowth|\bincrease|\bdecrease|\bdecline|\breturns?\b|\byields?\b|"
                         r"\bturnover\b|percentile|percentage points?|\bpp\b|\bp\.p\.|\bdifference|\bgap\b|\bratio\b|"
                         r"\bindex\b|\bscore\b|\bmean\b|\baverage\b|\bmedian\b|\bsd\b|\bs\.d\.|standard deviation|"
                         r"\bper\b|\bratio\b|\bshare of (income|wealth|spending|expenditure|budget)", re.I)
# Columns whose cells are not group statistics: differences, tests, errors.
NOT_A_GROUP = re.compile(r"\bdiff|difference|p-?val|^p$|\bt-?stat|^t$|^z$|\bs\.?e\.?$|std\.? ?err|^sd$|s\.d\.|"
                         r"standard dev|change|ratio|total|minus|\bgap\b|Δ|\bdelta\b|\bcoef|\bestimate|effect size|"
                         r"t-?test|\bvs\.?\b|versus|\(\d\)\s*[-−–]\s*\(\d\)|\b[A-Z]\s*[-−–]\s*[A-Z]\b|"
                         r"\bOR\b|\bHR\b|\bIRR\b|odds|hazard", re.I)
# A row that states the N: "N", "Observations", "Respondents (N)", "Number of students", "Sample size".
N_ROW = re.compile(r"(n|obs\.?|observations|sample size|number of [a-z ]+|[a-z][a-z ]*\(\s*n\s*\)|n of [a-z ]+)",
                   re.I)
HEADER_N = re.compile(r"\b[Nn]\s*=\s*(\d{1,3}(?:[,   ]\d{3})+|\d+)\b")
N_PCT_CELL = re.compile(r"^\s*(\d[\d,]*)\s*\(\s*(\d+(?:\.\d+)?)\s*%?\s*\)\s*$")
EXPLICIT_MEAN = re.compile(r"\bmean\b|\baverage\b", re.I)
NOT_MEAN = re.compile(r"\bsd\b|s\.d\.|standard deviation|\bstd\b|\bmedian\b|\bmin|\bmax|\brange\b|\biqr\b", re.I)
# Parentheses that are not standard errors (said in the note, near the word "parentheses" or "brackets").
NOT_SE = re.compile(r"\b(t|z)[- ]?(stat\w*|values?|ratios?)\b[^.]{0,40}\b(parenthes|bracket)|"
                    r"(parenthes|bracket)\w*[^.]{0,40}\b(t|z)[- ]?(stat\w*|values?|ratios?)\b|"
                    r"\bp[- ]?values?\b[^.]{0,40}\b(parenthes|bracket)|(parenthes|bracket)\w*[^.]{0,40}\bp[- ]?values?\b|"
                    r"confidence intervals?[^.]{0,30}\b(parenthes|bracket)|(parenthes|bracket)\w*[^.]{0,30}"
                    r"confidence intervals?", re.I)
RATIOS = re.compile(r"odds ratios?|hazard ratios?|incidence[- ]rate ratios?|relative risks?|risk ratios?|"
                    r"exponentiated|\bexp\s*\(\s*b|\bIRRs?\b|\bORs\b", re.I)
NOT_COEF_ROW = re.compile(r"^(constant|intercept|_cons|cons\.?)$|\bmean\b|\baverage\b|\bbaseline\b|"
                          r"control group|comparison group|dep\.? var|\bsample\b", re.I)
# Stars that rest on something other than a two-sided normal test of the printed estimate and standard error.
OTHER_TESTS = re.compile(r"one[- ]sided|one[- ]tailed|randomi[sz]ation|permutation|bootstrap|wild|exact test|"
                         r"multiple[- ]testing|adjusted p|bonferroni|holm|fdr|romano|westfall|sharpened", re.I)
CLUSTER = re.compile(r"cluster", re.I)


def _unit(decimals: int) -> float:
    return 10.0 ** -decimals


def grim_possible(value: float, decimals: int, n: int, scale: float = 1.0) -> bool | None:
    """Can some whole count k (0 ≤ k ≤ n for a share) give ``value`` = scale·k/n once rounded to ``decimals``? None when
    the test says nothing (a step of scale/n no bigger than the rounding unit: every value is possible)."""
    if n <= 0:
        return None
    u = _unit(decimals)
    if scale / n <= u:
        return None
    lo, hi = value - u / 2, value + u / 2
    k_lo = math.ceil((lo - 1e-9) * n / scale)
    k_hi = math.floor((hi + 1e-9) * n / scale)
    if scale == 100.0:
        k_lo, k_hi = max(k_lo, 0), min(k_hi, n)
    return k_lo <= k_hi


def _nearest_counts(value: float, decimals: int, n: int, scale: float) -> str:
    k = round(value * n / scale)
    near = sorted({kk for kk in (k - 1, k, k + 1) if kk >= 0 and (scale != 100.0 or kk <= n)})
    return ", ".join(f"{kk}/{n} → {scale * kk / n:.{decimals + 2}f}" for kk in near)


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _p_normal(z: float) -> float:
    return math.erfc(abs(z) / math.sqrt(2))


def _flag(kind: str, severity: str, ri: int, ci: int, row: str, column: str, raw: str, text: str,
          arithmetic: str = "") -> dict:
    return {"kind": kind, "severity": severity, "row_index": ri, "col_index": ci, "row": row, "column": column,
            "raw": raw, "text": text, "arithmetic": arithmetic}


def _is_n_row(label: str) -> bool:
    return bool(N_ROW.fullmatch(label.strip())) and "%" not in label


def _row_ns(table: dict) -> tuple[dict[int, list[tuple[int | None, str]]], list[str]]:
    """For each row index, the N of each column and where it came from: the N row of the row's own group, else the
    table's only ungrouped N row, else "N = …" in the column header. Ambiguous cases get no N."""
    cols = table.get("columns") or []
    rows = table.get("rows") or []
    notes: list[str] = []

    def ns_of(r: dict) -> list[int | None]:
        out: list[int | None] = []
        for i in range(len(cols)):
            c = (r.get("values") or [])[i] if i < len(r.get("values") or []) else {}
            v = c.get("value")
            out.append(int(v) if v is not None and float(v).is_integer() and v > 0 else None)
        return out
    def is_n(ri: int, r: dict) -> bool:
        if r.get("kind") != "value" or not _is_n_row(r.get("label", "")):
            return False
        if re.match(r"(?i)number of", r.get("label", "").strip()):
            # "Number of children" is a characteristic unless it opens its group, as an N row does.
            first = next((i for i, x in enumerate(rows) if x.get("kind") == "value" and x.get("group") == r.get("group")), None)
            return first == ri
        return True
    n_rows = [(ri, r) for ri, r in enumerate(rows) if is_n(ri, r)]
    by_group: dict[str | None, list[tuple[int, dict]]] = {}
    for ri, r in n_rows:
        by_group.setdefault(r.get("group"), []).append((ri, r))
    header = []
    for h in cols:
        found = HEADER_N.findall(h or "")  # "Men (N = 5466) T2DM (N = 207)": the innermost group's, the last
        header.append(int(re.sub(r"\D", "", found[-1])) if found else None)
    result: dict[int, list[tuple[int | None, str]]] = {}
    for ri, r in enumerate(rows):
        own = by_group.get(r.get("group")) if r.get("group") else None
        src = None
        if own and len(own) == 1:
            src = own[0]
        elif not own and len(by_group.get(None, [])) == 1 and (len(by_group) == 1 or not r.get("group")
                                                                or r.get("group") not in by_group):
            src = by_group[None][0]
        if src is not None:
            vals = ns_of(src[1])
            result[ri] = [(n, f"the row “{src[1].get('label')}”") for n in vals]
        elif any(header):
            result[ri] = [(n, "the column header") for n in header]
        else:
            result[ri] = [(None, "")] * len(cols)
    if len(n_rows) > 1 and not all(r.get("group") for _, r in n_rows):
        notes.append("Several N rows without group headings, so rows were matched to an N only where it was clear.")
    return result, notes


def _integer_column(profile: dict | None, name: str | None) -> bool:
    for c in (profile or {}).get("columns", []):
        if c["name"] == name:
            return bool((c.get("stats") or {}).get("is_integer")) and c.get("kind") in {"numeric", "binary", "year"}
    return False


UNIT_WORDS = re.compile(r"\b(schools?|districts?|countries|country|firms?|companies|company|hospitals?|clinics?|"
                        r"counties|county|states?|cities|city|regions?|villages?|municipalit\w*|plants?|classes|"
                        r"classrooms?|establishments?|units?|sites?|markets?|provinces?)\b", re.I)
N_PCT_LABEL = re.compile(r"\b(n|no\.?|number|count|freq\.?)\s*\(\s*%\s*\)|\(\s*n\s*,?\s*%\s*\)|n\s*/\s*%", re.I)
WEIGHTED = re.compile(r"\bweight(ed|s)?\b", re.I)


def _binary_column(profile: dict | None, name: str | None) -> bool:
    for c in (profile or {}).get("columns", []):
        if c["name"] == name:
            return c.get("kind") == "binary" or c.get("n_unique") == 2
    return False


def _data_mean(profile: dict | None, name: str | None) -> float | None:
    for c in (profile or {}).get("columns", []):
        if c["name"] == name:
            return (c.get("stats") or {}).get("mean")
    return None


def _difference_column(cols: list[str], ci: int, rows: list[dict], ns: dict) -> bool:
    """A column of differences or estimates, by its header or its shape (signed values and no N of its own)."""
    if NOT_A_GROUP.search(cols[ci] or ""):
        return True
    signed = any((r.get("values") or [{}] * (ci + 1))[ci].get("value") is not None
                 and (r.get("values") or [{}] * (ci + 1))[ci]["value"] < 0
                 for r in rows if r.get("kind") == "value" and len(r.get("values") or []) > ci)
    no_n = not any(ci < len(v) and v[ci][0] for v in ns.values())
    return signed and no_n


def _descriptive(target: dict, walkthrough: dict | None, profile: dict | None, out: dict) -> None:
    from .reproduction import _variable_for_row

    table = target["table"]
    cols = table.get("columns") or []
    rows = table.get("rows") or []
    note = " ".join([target.get("note") or ""] + list(table.get("notes") or []))
    ns, notes = _row_ns(table)
    out["skipped"] += notes
    variables = (walkthrough or {}).get("variables", [])
    data_cols = [c["name"] for c in (profile or {}).get("columns", [])]
    weighted = bool(WEIGHTED.search(note))
    unit_n = {ri: any(UNIT_WORDS.search(src) for _, src in v) for ri, v in ns.items()}
    ran: set[str] = set()
    skipped_rows = 0
    diff_cols = {ci for ci in range(len(cols)) if _difference_column(cols, ci, rows, ns)}
    for ri, r in enumerate(rows):
        label = r.get("label", "")
        if r.get("kind") != "value" or _is_n_row(label):
            continue
        full = f"{r['group']} {label}" if r.get("group") else label
        n_pct_row = bool(N_PCT_LABEL.search(label)) or bool(re.search(r"\bn\s*\(\s*%\s*\)", note, re.I)
                                                            and PCT_LABEL.search(label) and not
                                                            re.search(r"mean\s*\(\s*sd\s*\)", note, re.I))
        share = (bool(PCT_LABEL.search(label)) or n_pct_row) and not NOT_A_SHARE.search(full)
        if PCT_LABEL.search(label) and NOT_A_SHARE.search(full):
            skipped_rows += 1
        var = _variable_for_row(full, variables, data_cols) if data_cols else None
        mean_var = None
        if not share and EXPLICIT_MEAN.search(label) and not NOT_MEAN.search(label) and var \
                and _integer_column(profile, var) and not re.search(r"thousand|million|'000|\bk\b|\blog|\bln\b|per\b", full, re.I):
            mean_var = var
        proportions = share and all((c.get("value") is None or 0 <= c["value"] <= 1)
                                    for c in r.get("values") or []) and not n_pct_row
        cells = r.get("values") or []
        for ci, cell in enumerate(cells):
            if ci >= len(cols) or ci in diff_cols:
                continue
            v, d, raw = cell.get("value"), cell.get("decimals") or 0, cell.get("raw") or ""
            n, n_src = (ns.get(ri) or [(None, "")] * len(cols))[ci] if ci < len(ns.get(ri) or []) else (None, "")
            col = cols[ci]
            nxt = cells[ci + 1] if ci + 1 < len(cells) else {}
            prev = cells[ci - 1] if ci > 0 else {}
            # n and its % in one cell "140 (77.8)", or in two columns "97 | (48.5)" / "97 | 48.5"
            if n_pct_row and ci > 0 and prev.get("value") is not None and float(prev["value"]).is_integer() \
                    and (raw.startswith("(") or not str(prev.get("raw", "")).startswith("(")) and ci - 1 not in diff_cols \
                    and (prev.get("_paired") or (v is not None and v <= 100 and prev["value"] > v)):
                continue  # the percentage half of a pair, checked with its n
            m = N_PCT_CELL.match(raw) if n_pct_row else None
            if not m and n_pct_row and v is not None and float(v).is_integer() and nxt.get("value") is not None \
                    and 0 <= nxt["value"] <= 100 and nxt["value"] <= v * 100:
                m = N_PCT_CELL.match(f"{int(v)} ({str(nxt['raw']).strip('()%')})")
                cell["_paired"] = True
                if n is None and ci + 1 < len(ns.get(ri) or []):
                    n, n_src = ns[ri][ci + 1]
            if m:
                k, pct = int(m.group(1).replace(",", "")), float(m.group(2))
                dp = len(m.group(2).split(".")[1]) if "." in m.group(2) else 0
                if not n or k > n or weighted:
                    continue  # no N, an n larger than N (not an n (%) cell), or weighted percentages
                out["n_checked"] += 1
                ran.add("n (%) cells against n / N")
                gap = abs(100 * k / n - pct)
                if gap > _unit(dp) / 2 + 1e-9:
                    # Off by one in the last digit can be another rounding rule: a note. More is a flag.
                    near = gap <= 1.5 * _unit(dp)
                    out["flags"].append(_flag(
                        "grim", "note" if unit_n.get(ri) or near else "flag", ri, ci, label, col, raw,
                        f"{k} out of N = {n:,} (from {n_src}) is {100 * k / n:.{dp + 2}f}%, not the printed {pct}%"
                        + (" (one in the last digit: perhaps another rounding rule)." if near else
                           ". Possible explanations: a different N for this row (missing values), weights, or a typo."),
                        f"{k} / {n} × 100 = {100 * k / n:.{dp + 3}f}"))
                continue
            if v is None:
                continue
            if share:
                out["n_checked"] += 1
                ran.add("shares within 0–100")
                if not 0 <= v <= 100:
                    out["flags"].append(_flag("percent", "flag", ri, ci, label, col, raw,
                                              f"A share of {raw}% is outside 0–100."))
                    continue
                if n and not weighted:
                    scale = 1.0 if proportions else 100.0
                    ok = grim_possible(float(v), d, n, scale)
                    if ok is not None:
                        ran.add("shares against the row's N (GRIM)")
                        if not ok:
                            # A flag only when the data shows a yes/no variable behind the row; otherwise the share
                            # may be an average of each unit's own percentage, which GRIM says nothing about.
                            sure = var is not None and _binary_column(profile, var) and not unit_n.get(ri)
                            out["flags"].append(_flag(
                                "grim", "flag" if sure else "note", ri, ci, label, col, raw,
                                f"No count out of N = {n:,} (from {n_src}) gives {raw}{'' if proportions else '%'} once "
                                f"rounded to {d} decimal{'s' if d != 1 else ''}"
                                + (". Possible explanations: this row's N differs (missing values), weights, or a typo."
                                   if sure else
                                   ", if it is a share of the N people or units. If it is an average of each one's own "
                                   "percentage (or of units such as schools), this check does not apply."),
                                "Nearest possible values: " + _nearest_counts(float(v), d, n, scale)))
            elif mean_var and n and not weighted:
                dm = _data_mean(profile, mean_var)
                if dm and abs(float(v) - dm) > 0.5 * abs(dm) + 1:
                    continue  # printed in other units than the data (thousands, a log): GRIM does not apply
                ok = grim_possible(float(v), d, n)
                if ok is not None:
                    out["n_checked"] += 1
                    ran.add("means of whole-number columns against the row's N (GRIM)")
                    if not ok:
                        out["flags"].append(_flag(
                            "grim", "note" if unit_n.get(ri) else "flag", ri, ci, label, col, raw,
                            f"No total of {n:,} whole numbers ({mean_var}, whole numbers in the data; N from {n_src}) "
                            f"has a mean of {raw} once rounded to {d} decimal{'s' if d != 1 else ''}. Possible "
                            "explanations: this row's N differs (missing values), weights, or a typo.",
                            "Nearest possible values: " + _nearest_counts(float(v), d, n, 1.0)))
    for r in rows:
        for c in r.get("values") or []:
            c.pop("_paired", None)
    out["checks"] += sorted(ran)
    if skipped_rows:
        out["skipped"].append(f"{skipped_rows} row{'s' if skipped_rows != 1 else ''} that "
                              f"{'is a rate, change, percentile or difference' if skipped_rows == 1 else 'are rates, changes, percentiles or differences'}"
                              " rather than a share were not checked as shares.")
    if diff_cols:
        out["skipped"].append("Columns of differences, estimates or tests were not checked as group statistics.")
    if weighted:
        out["skipped"].append("The note says the figures are weighted, so shares were not checked against N.")
    if not any(n for row_ns in ns.values() for n, _ in row_ns):
        out["skipped"].append("No N (an N row, or “N = …” in a column header), so shares and means were not checked "
                              "against it.")
    if profile is None and any(EXPLICIT_MEAN.search(r.get("label", "")) for r in rows):
        out["skipped"].append("No data attached, so means were not checked for whole-number columns (GRIM), and "
                              "shares are checked only as notes.")


def _stat_groups(stats: list[str]) -> list[dict[str, int]]:
    """Column indexes of each block of statistics: "Mean SD Min Max | Mean SD Min Max" is two blocks."""
    groups: list[dict[str, int]] = []
    for i, st in enumerate(stats):
        if not groups or st in groups[-1]:
            groups.append({})
        groups[-1][st] = i
    return groups


def _summary(target: dict, walkthrough: dict | None, profile: dict | None, out: dict) -> None:
    from .reproduction import _variable_for_row

    table = target["table"]
    stats = table.get("column_stats") or []
    cols = table.get("columns") or []
    rows = table.get("rows") or []
    overall_n = None
    for r in rows:
        if r.get("kind") == "value" and _is_n_row(r.get("label", "")):
            vals = [c.get("value") for c in r.get("values") or [] if c.get("value") is not None]
            if vals and float(vals[0]).is_integer():
                overall_n = int(vals[0])
    variables = (walkthrough or {}).get("variables", [])
    data_cols = [c["name"] for c in (profile or {}).get("columns", [])]
    ran: set[str] = set()
    for ri, r in enumerate(rows):
        if r.get("kind") != "value" or _is_n_row(r.get("label", "")):
            continue
        label = f"{r['group']}: {r['label']}" if r.get("group") else r.get("label", "")
        vals = r.get("values") or []
        for grp in _stat_groups(stats):
            def cell(st):
                i = grp.get(st)
                return (i, vals[i]) if i is not None and i < len(vals) and vals[i].get("value") is not None else (None, None)
            (mi, mean), (si, sd), (li, lo), (hi_i, hi), (_, cnt) = (cell(s) for s in ("mean", "sd", "min", "max", "count"))
            n = int(cnt["value"]) if cnt and float(cnt["value"]).is_integer() else overall_n
            if lo and hi and mean and 0 <= lo["value"] and hi["value"] <= 1 < mean["value"] \
                    and PCT_LABEL.search(label):
                continue  # "Female (%)": a mean in percent beside a min and max as proportions; other units
            if lo and hi:
                out["n_checked"] += 1
                ran.add("minimum not above maximum")
                if lo["value"] > hi["value"]:
                    out["flags"].append(_flag("range", "flag", ri, li, label, cols[li], lo["raw"],
                                              f"The minimum ({lo['raw']}) is above the maximum ({hi['raw']})."))
                    continue  # the other range checks would only repeat it
            if mean and lo and hi:
                out["n_checked"] += 1
                ran.add("means within min–max")
                h = max(_unit(mean["decimals"] or 0), _unit(lo["decimals"] or 0), _unit(hi["decimals"] or 0)) / 2
                if not lo["value"] - h <= mean["value"] <= hi["value"] + h:
                    out["flags"].append(_flag("range", "flag", ri, mi, label, cols[mi], mean["raw"],
                                              f"The mean ({mean['raw']}) is outside the printed range "
                                              f"{lo['raw']}–{hi['raw']}."))
            if sd:
                if sd["value"] < 0:
                    out["n_checked"] += 1
                    out["flags"].append(_flag("range", "flag", ri, si, label, cols[si], sd["raw"],
                                              f"A standard deviation cannot be negative ({sd['raw']})."))
                elif lo and hi:
                    out["n_checked"] += 1
                    ran.add("standard deviations possible for their min–max")
                    span = (hi["value"] + _unit(hi["decimals"] or 0) / 2) - (lo["value"] - _unit(lo["decimals"] or 0) / 2)
                    factor = math.sqrt(n / (n - 1)) if n and n > 1 else math.sqrt(2)  # √2: the most for any N
                    most = span / 2 * factor + _unit(sd["decimals"] or 0) / 2
                    if sd["value"] > most:
                        out["flags"].append(_flag(
                            "range", "flag", ri, si, label, cols[si], sd["raw"],
                            f"No data between {lo['raw']} and {hi['raw']} can have a standard deviation of {sd['raw']}"
                            + (f" (N = {n:,})." if n and n > 1 else " (for any N)."),
                            f"Largest possible: half the range × {'√(N/(N−1))' if n and n > 1 else '√2'} = "
                            f"{span:.4g}/2 × {factor:.4g} = {most:.4g}"))
            if mean and n:
                var = _variable_for_row(label.replace(":", " "), variables, data_cols) if data_cols else None
                if var and _integer_column(profile, var):
                    d = mean["decimals"] or 0
                    ok = grim_possible(float(mean["value"]), d, n)
                    if ok is not None:
                        out["n_checked"] += 1
                        ran.add("means of whole-number columns against N (GRIM)")
                        if not ok:
                            out["flags"].append(_flag(
                                "grim", "flag", ri, mi, label, cols[mi], mean["raw"],
                                f"No total of {n:,} whole numbers ({var}, whole numbers in the data) has a mean of "
                                f"{mean['raw']} once rounded to {d} decimal{'s' if d != 1 else ''}. Possible "
                                "explanations: this row's N differs (missing values), weights, or a typo.",
                                "Nearest possible values: " + _nearest_counts(float(mean["value"]), d, n, 1.0)))
    out["checks"] += sorted(ran)
    if profile is None:
        out["skipped"].append("No data attached, so means were not checked for whole-number columns (GRIM).")


def _regression(target: dict, document: dict | None, out: dict) -> None:
    table = target["table"]
    cols = table.get("columns") or []
    note = target.get("note") or ""
    all_rows = table.get("rows") or []
    if any(r.get("stat") for r in all_rows) and not any(r.get("se") for r in all_rows):
        out["skipped"].append("The numbers below the coefficients are test statistics, not standard errors, so stars "
                              "were not checked against them.")
        return
    rows = [(ri, r) for ri, r in enumerate(all_rows) if r.get("kind") == "value" and r.get("se")]
    if not rows:
        out["skipped"].append("No coefficients printed with a standard error below them, so stars were not checked.")
        return
    if NOT_SE.search(note):
        out["skipped"].append("The note says the numbers in parentheses are not standard errors, so stars were not "
                              "checked against them.")
        return
    if RATIOS.search(" ".join([note, target.get("title") or ""] + list(table.get("header_lines") or [])
                              + list(table.get("columns") or []))) or \
            re.search(r"\b(OR|HR|IRR|RR)\b", " ".join(list(table.get("header_lines") or []) + list(table.get("columns") or []))):
        out["skipped"].append("The table reports ratios (odds, hazard or rate ratios): they are tested against 1, and "
                              "the printed standard error may be of the ratio or of its logarithm, so stars were not "
                              "checked.")
        return
    if not any((c.get("stars") or 0) > 0 or "†" in (c.get("raw") or "") for _, r in rows for c in r.get("values") or []):
        out["skipped"].append("The table prints no significance stars, so there were none to check.")
        return
    base_label = re.sub(r",\s*panel\s+\w+$", "", target.get("label") or "", flags=re.I)
    legend = significance_legend(document, [note] + list(table.get("notes") or []), target.get("page"), base_label)
    levels = legend["levels"]
    clustered = bool(CLUSTER.search(note))
    other_test = bool(OTHER_TESTS.search(note))
    level_text = ", ".join(f"{star_text(lv['stars'])} p<{lv['p']}" for lv in levels if lv["stars"] > 0)
    used = (f"the conventional levels ({level_text}), as no legend was found" if legend.get("assumed") else
            f"the legend from {legend.get('where_text') or 'the paper'} ({level_text})")
    zero_se = 0
    for ri, r in rows:
        if NOT_COEF_ROW.search(r.get("label", "").strip()):
            continue
        for ci, c in enumerate(r.get("values") or []):
            se = (r.get("se") or [])[ci] if ci < len(r.get("se") or []) else None
            if c.get("value") is None or not se or se.get("value") is None:
                continue
            b, s = abs(float(c["value"])), float(se["value"])
            hb, hs = _unit(c.get("decimals") or 0) / 2, _unit(se.get("decimals") or 0) / 2
            if s - hs <= 0:
                zero_se += 1
                continue
            z_hi, z_lo = (b + hb) / (s - hs), max(b - hb, 0) / (s + hs)
            most, least = stars_for(_p_normal(z_hi), levels), stars_for(_p_normal(z_lo), levels)
            raw_c = c.get("raw") or ""
            printed = 0.5 if "†" in raw_c or re.search(r"[\d)]\+$", raw_c) else (c.get("stars") or 0)
            out["n_checked"] += 1
            col = cols[ci] if ci < len(cols) else str(ci + 1)
            arith = (f"|coefficient| / SE = {b:g} / {s:g} = {b / s:.2f}; at any value they round from, z is "
                     f"{z_lo:.2f}–{z_hi:.2f}, two-sided p = {_p_normal(z_hi):.3g}–{_p_normal(z_lo):.3g}; levels: {used}")
            if printed > most:
                # A flag only with the paper's own legend and a standard two-sided test; otherwise a note.
                sure = not legend.get("assumed") and not other_test
                out["flags"].append(_flag(
                    "stars", "flag" if sure else "note", ri, ci, r.get("label", ""), col, c.get("raw") or "",
                    f"{_cap(star_text(printed))} printed, but the coefficient and its standard error "
                    + (f"give at most {star_text(most)}" if most else "are not significant at any level of the legend")
                    + ". Possible explanations: a one-sided test, a standard error other than the one printed, or a "
                      "typo.", arith))
            elif printed < least:
                strong = z_lo >= 4 and not clustered and not legend.get("assumed") and not other_test
                out["flags"].append(_flag(
                    "stars", "flag" if strong else "note", ri, ci, r.get("label", ""), col, c.get("raw") or "",
                    f"{_cap(star_text(printed))} printed, but the coefficient and its standard error give at least "
                    f"{star_text(least)} with a normal approximation. "
                    + ("Standard errors clustered with few clusters, or a t distribution with few degrees of freedom, "
                       "give larger p-values and could explain it." if not strong else
                       "Even a t distribution would hardly explain it: check the standard error and the stars."),
                    arith))
    out["checks"].append(f"stars against the printed coefficient and standard error ({used})")
    if zero_se:
        out["skipped"].append(f"{zero_se} coefficient{'s' if zero_se != 1 else ''} with a standard error printed as 0 "
                              f"{'was' if zero_se == 1 else 'were'} not checked.")


def table_checks(target: dict, document: dict | None, walkthrough: dict | None, profile: dict | None) -> dict | None:
    """The consistency flags of one detected table, or None for a target without a parsed table."""
    table = target.get("table") or {}
    if not table.get("rows"):
        return None
    out: dict = {"flags": [], "n_checked": 0, "checks": [], "skipped": []}
    if table.get("layout") == "statistics_in_columns" and table.get("column_stats"):
        _summary(target, walkthrough, profile, out)
    elif table.get("classification") == "regression":
        _regression(target, document, out)
    elif table.get("classification") == "descriptive":
        _descriptive(target, walkthrough, profile, out)
    else:
        return None
    out["n_flags"] = sum(1 for f in out["flags"] if f["severity"] == "flag")
    out["n_notes"] = len(out["flags"]) - out["n_flags"]
    return out


def flag_key(target_id: str, f: dict) -> str:
    return f"{target_id}|{f['row_index']}|{f['col_index']}|{f['kind']}"


def apply_dismissals(res: dict | None, target_id: str, dismissed: dict) -> dict | None:
    """Flags the researcher marked as not applicable stay listed, marked, and out of the flag count."""
    if res is None:
        return None
    for f in res["flags"]:
        d = dismissed.get(flag_key(target_id, f))
        if d:
            f["dismissed"] = d
    res["n_flags"] = sum(1 for f in res["flags"] if f["severity"] == "flag" and not f.get("dismissed"))
    res["n_notes"] = sum(1 for f in res["flags"] if f["severity"] == "note" and not f.get("dismissed"))
    res["n_dismissed"] = sum(1 for f in res["flags"] if f.get("dismissed"))
    return res
