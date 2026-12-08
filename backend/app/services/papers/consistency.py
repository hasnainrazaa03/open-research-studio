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
                         r"standard dev|change|ratio|total", re.I)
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
NOT_COEF_ROW = re.compile(r"^(constant|intercept|_cons|cons\.?)$|mean of (the )?(dep|outcome|dependent)|"
                          r"dep\.? var|dependent variable mean|control (group )?mean|baseline mean", re.I)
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
    n_rows = [(ri, r) for ri, r in enumerate(rows) if r.get("kind") == "value" and _is_n_row(r.get("label", ""))]
    by_group: dict[str | None, list[tuple[int, dict]]] = {}
    for ri, r in n_rows:
        by_group.setdefault(r.get("group"), []).append((ri, r))
    header = []
    for h in cols:
        m = HEADER_N.search(h or "")
        header.append(int(re.sub(r"\D", "", m.group(1))) if m else None)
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


def _descriptive(target: dict, walkthrough: dict | None, profile: dict | None, out: dict) -> None:
    from .reproduction import _variable_for_row

    table = target["table"]
    cols = table.get("columns") or []
    rows = table.get("rows") or []
    ns, notes = _row_ns(table)
    out["skipped"] += notes
    variables = (walkthrough or {}).get("variables", [])
    data_cols = [c["name"] for c in (profile or {}).get("columns", [])]
    ran: set[str] = set()
    for ri, r in enumerate(rows):
        label = r.get("label", "")
        if r.get("kind") != "value" or _is_n_row(label):
            continue
        full = f"{r['group']} {label}" if r.get("group") else label
        share = bool(PCT_LABEL.search(label)) and not NOT_A_SHARE.search(full)
        mean_var = None
        if not share and EXPLICIT_MEAN.search(label) and not NOT_MEAN.search(label) and data_cols:
            v = _variable_for_row(full, variables, data_cols)
            mean_var = v if _integer_column(profile, v) else None
        for ci, cell in enumerate(r.get("values") or []):
            if ci >= len(cols) or NOT_A_GROUP.search(cols[ci] or ""):
                continue
            v, d, raw = cell.get("value"), cell.get("decimals") or 0, cell.get("raw") or ""
            n, n_src = (ns.get(ri) or [(None, "")] * len(cols))[ci] if ci < len(ns.get(ri) or []) else (None, "")
            col = cols[ci]
            cells = r.get("values") or []
            nxt = cells[ci + 1] if ci + 1 < len(cells) else {}
            prev = cells[ci - 1] if ci > 0 else {}
            if share and raw.startswith("(") and prev.get("value") is not None \
                    and not str(prev.get("raw", "")).startswith("(") and float(prev["value"]).is_integer():
                continue  # the percentage half of an "n | (%)" pair, checked with its n
            m = N_PCT_CELL.match(raw)
            if not m and share and v is not None and float(v).is_integer() and str(nxt.get("raw", "")).startswith("(") \
                    and nxt.get("value") is not None:
                # "97 | (48.5)": n and its percentage printed in two columns
                m = re.match(r"(.*)", f"{int(v)} ({nxt['raw'].strip('()%')})")
                m = N_PCT_CELL.match(m.group(1))
                if n is None and ci + 1 < len(ns.get(ri) or []):
                    n, n_src = ns[ri][ci + 1]
            if m and share:  # "140 (77.8)": n and its percentage
                k, pct = int(m.group(1).replace(",", "")), float(m.group(2))
                dp = len(m.group(2).split(".")[1]) if "." in m.group(2) else 0
                out["n_checked"] += 1
                ran.add("n (%) cells against n / N")
                if n and not abs(round(100 * k / n, dp) - pct) <= _unit(dp) / 2 + 1e-9:
                    out["flags"].append(_flag(
                        "grim", "flag", ri, ci, label, col, raw,
                        f"{k} out of N = {n:,} (from {n_src}) is {100 * k / n:.{dp + 1}f}%, not the printed {pct}%. "
                        "Possible explanations: a different N for this row (missing values), or a typo.",
                        f"{k} / {n} × 100 = {100 * k / n:.{dp + 2}f}"))
                continue
            if v is None or m:
                continue
            if share:
                out["n_checked"] += 1
                ran.add("shares within 0–100")
                if not 0 <= v <= 100:
                    out["flags"].append(_flag("percent", "flag", ri, ci, label, col, raw,
                                              f"A share of {raw}% is outside 0–100."))
                    continue
                if n:
                    ok = grim_possible(float(v), d, n, 100.0)
                    if ok is not None:
                        ran.add("shares against the row's N (GRIM)")
                        if not ok:
                            out["flags"].append(_flag(
                                "grim", "flag", ri, ci, label, col, raw,
                                f"No count out of N = {n:,} (from {n_src}) gives {raw}% once rounded to {d} "
                                f"decimal{'s' if d != 1 else ''}. Possible explanations: this row's N differs (missing "
                                "values), the share was computed on weighted data, or a typo.",
                                "Nearest possible values: " + _nearest_counts(float(v), d, n, 100.0)))
            elif mean_var and n:
                ok = grim_possible(float(v), d, n)
                if ok is not None:
                    out["n_checked"] += 1
                    ran.add("means of whole-number columns against the row's N (GRIM)")
                    if not ok:
                        out["flags"].append(_flag(
                            "grim", "flag", ri, ci, label, col, raw,
                            f"No total of {n:,} whole numbers ({mean_var}, whole numbers in the data; N from {n_src}) "
                            f"has a mean of {raw} once rounded to {d} decimal{'s' if d != 1 else ''}. Possible "
                            "explanations: this row's N differs (missing values), weights, or a typo.",
                            "Nearest possible values: " + _nearest_counts(float(v), d, n, 1.0)))
    out["checks"] += sorted(ran)
    if not any(n for row_ns in ns.values() for n, _ in row_ns):
        out["skipped"].append("No N (an N row, or “N = …” in a column header), so shares and means were not checked "
                              "against it.")
    if profile is None:
        out["skipped"].append("No data attached, so means were not checked for whole-number columns (GRIM).")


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
    if RATIOS.search(" ".join([note, target.get("title") or ""])):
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
            printed = 0.5 if "†" in (c.get("raw") or "") else (c.get("stars") or 0)
            out["n_checked"] += 1
            col = cols[ci] if ci < len(cols) else str(ci + 1)
            arith = (f"|coefficient| / SE = {b:g} / {s:g} = {b / s:.2f}; at any value they round from, z is "
                     f"{z_lo:.2f}–{z_hi:.2f}, two-sided p = {_p_normal(z_hi):.3g}–{_p_normal(z_lo):.3g}; levels: {used}")
            if printed > most:
                out["flags"].append(_flag(
                    "stars", "flag", ri, ci, r.get("label", ""), col, c.get("raw") or "",
                    f"{_cap(star_text(printed))} printed, but the coefficient and its standard error "
                    + (f"give at most {star_text(most)}" if most else "are not significant at any level of the legend")
                    + ". Possible explanations: a one-sided test, a standard error other than the one printed, or a "
                      "typo.", arith))
            elif printed < least:
                strong = z_lo >= 4 and not clustered and not legend.get("assumed")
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
                              "were not checked.")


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
