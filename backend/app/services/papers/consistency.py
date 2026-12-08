"""Consistency checks on a paper's printed numbers, before anything is reproduced.

Each detected table is checked against arithmetic that any correct table must satisfy:

  percent   a percentage outside 0–100
  grim      a percentage, or a mean of whole-number data, that no count out of the stated N can give once rounded to
            the printed decimals (the GRIM test, Brown & Heathers 2016). A mean is checked only where the data column
            holds whole numbers (from the data profile); a percentage is checked as a share of the column's N.
  range     in a summary-statistics table: a mean outside its min–max, a negative standard deviation, a minimum above
            the maximum, or a standard deviation larger than any data within that min–max can have
  stars     in a regression table: stars that the printed coefficient and standard error cannot give, at any value
            they round from (normal approximation, with the table's own star legend)

The results are consistency flags, never verdicts on the paper: each says what was assumed (the N, the legend, that
a percentage is of all N rows) and what could explain it (a different N for that row, missing values, a t
distribution with few degrees of freedom). A check is skipped, and the skip stated, when its inputs are missing.
"""
from __future__ import annotations

import math
import re

from .verdicts import significance_legend, star_text, stars_for

PCT_LABEL = re.compile(r"%|\bpercent|\bper cent|\(pct\)", re.I)
COUNT_LABEL = re.compile(r"\(n\)|^n$|^n\b|respondents|observations|number of (obs|respondents|cases)|sample size|"
                         r"^obs\.?$", re.I)
HEADER_N = re.compile(r"\b[Nn]\s*=\s*(\d{1,3}(?:,\d{3})+|\d+)")
NOT_SE = re.compile(r"\b(t|z)[- ]?(stat\w*|values?|ratios?)\b|p[- ]values? in (parenthes|bracket)|confidence interval",
                    re.I)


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
    near = sorted({max(k - 1, 0), k, k + 1})
    return ", ".join(f"{kk}/{n} → {scale * kk / n:.{decimals + 2}f}" for kk in near)


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _p_normal(z: float) -> float:
    return math.erfc(abs(z) / math.sqrt(2))


def _column_ns(table: dict) -> list[int | None]:
    """The N of each column: from a count row ("Respondents (N)", "Observations"), else "(N = 645)" in its header."""
    cols = table.get("columns") or []
    ns: list[int | None] = [None] * len(cols)
    for r in table.get("rows") or []:
        if r.get("kind") == "value" and COUNT_LABEL.search(r.get("label", "").strip()):
            for i, c in enumerate(r.get("values") or []):
                if i < len(ns) and ns[i] is None and c.get("value") is not None and float(c["value"]).is_integer():
                    ns[i] = int(c["value"])
    for i, h in enumerate(cols):
        m = HEADER_N.search(h or "")
        if ns[i] is None and m:
            ns[i] = int(m.group(1).replace(",", ""))
    return ns


def _flag(kind: str, severity: str, row: str, column: str, raw: str, text: str, arithmetic: str = "") -> dict:
    return {"kind": kind, "severity": severity, "row": row, "column": column, "raw": raw, "text": text,
            "arithmetic": arithmetic}


def _integer_column(profile: dict | None, name: str | None) -> bool:
    for c in (profile or {}).get("columns", []):
        if c["name"] == name:
            return bool((c.get("stats") or {}).get("is_integer")) and c.get("kind") in {"numeric", "binary", "year"}
    return False


def _descriptive(target: dict, walkthrough: dict | None, profile: dict | None, out: dict) -> None:
    from .reproduction import _stat_for_label, _variable_for_row

    table = target["table"]
    cols = table.get("columns") or []
    ns = _column_ns(table)
    variables = (walkthrough or {}).get("variables", [])
    data_cols = [c["name"] for c in (profile or {}).get("columns", [])]
    if not any(ns):
        out["skipped"].append("No N per column (a count row or “N = …” in the header), so shares and means could not "
                              "be checked against it.")
    for r in table.get("rows") or []:
        if r.get("kind") != "value":
            continue
        label = r.get("label", "")
        stat = _stat_for_label(label)
        if stat == "count":
            continue
        is_pct = stat == "pct" or bool(PCT_LABEL.search(label))
        var = _variable_for_row(f"{r['group']} {label}" if r.get("group") else label, variables, data_cols) \
            if (not is_pct and data_cols) else None
        whole = is_pct or (stat == "mean" and _integer_column(profile, var))
        for i, cell in enumerate(r.get("values") or []):
            v, d, raw = cell.get("value"), cell.get("decimals") or 0, cell.get("raw") or ""
            if v is None or i >= len(cols):
                continue
            col = cols[i]
            if is_pct:
                out["n_checked"] += 1
                if not 0 <= v <= 100:
                    out["flags"].append(_flag("percent", "flag", label, col, raw,
                                              f"A percentage of {raw} is outside 0–100."))
                    continue
            n = ns[i] if i < len(ns) else None
            if not whole or not n:
                continue
            scale = 100.0 if is_pct else 1.0
            ok = grim_possible(float(v), d, n, scale)
            if ok is None:
                continue
            if not is_pct:
                out["n_checked"] += 1
            if not ok:
                what = (f"No count out of N = {n:,} gives {raw}% once rounded to {d} decimal{'s' if d != 1 else ''}"
                        if is_pct else
                        f"No total of {n:,} whole numbers ({var}, whole numbers in the data) has a mean of {raw} once "
                        f"rounded to {d} decimal{'s' if d != 1 else ''}")
                out["flags"].append(_flag(
                    "grim", "flag", label, col, raw,
                    what + ". Possible explanations: this row's N differs from the column's (missing values), the "
                    "value was computed on weighted data, or a typo.",
                    "Nearest possible values: " + _nearest_counts(float(v), d, n, scale)))
    out["checks"].append("percentages within 0–100")
    if any(ns):
        out["checks"].append("percentages and means of whole-number columns against each column's N (GRIM)")


def _summary(target: dict, walkthrough: dict | None, profile: dict | None, out: dict) -> None:
    from .reproduction import _variable_for_row

    table = target["table"]
    stats = table.get("column_stats") or []
    cols = table.get("columns") or []
    idx = {s: i for i, s in enumerate(stats)}
    overall_n = None
    for r in table.get("rows") or []:
        if r.get("kind") == "value" and re.match(r"^(observations|n|number of observations|sample size|obs\.?)$",
                                                 r.get("label", "").strip(), re.I):
            vals = [c.get("value") for c in r.get("values") or [] if c.get("value") is not None]
            if vals and float(vals[0]).is_integer():
                overall_n = int(vals[0])
    variables = (walkthrough or {}).get("variables", [])
    data_cols = [c["name"] for c in (profile or {}).get("columns", [])]

    def cell(r, stat):
        i = idx.get(stat)
        vals = r.get("values") or []
        return vals[i] if i is not None and i < len(vals) and vals[i].get("value") is not None else None

    for r in table.get("rows") or []:
        if r.get("kind") != "value" or re.match(r"^(observations|n|number of observations|sample size|obs\.?)$",
                                                r.get("label", "").strip(), re.I):
            continue
        label = f"{r['group']}: {r['label']}" if r.get("group") else r.get("label", "")
        mean, sd, lo, hi, cnt = (cell(r, s) for s in ("mean", "sd", "min", "max", "count"))
        n = int(cnt["value"]) if cnt and float(cnt["value"]).is_integer() else overall_n
        if lo and hi:
            out["n_checked"] += 1
            if lo["value"] > hi["value"]:
                out["flags"].append(_flag("range", "flag", label, cols[idx["min"]], lo["raw"],
                                          f"The minimum ({lo['raw']}) is above the maximum ({hi['raw']})."))
        if mean and lo and hi:
            out["n_checked"] += 1
            h = max(_unit(mean["decimals"] or 0), _unit(lo["decimals"] or 0), _unit(hi["decimals"] or 0)) / 2
            if not lo["value"] - h <= mean["value"] <= hi["value"] + h:
                out["flags"].append(_flag("range", "flag", label, cols[idx["mean"]], mean["raw"],
                                          f"The mean ({mean['raw']}) is outside the printed range {lo['raw']}–{hi['raw']}."))
        if sd:
            out["n_checked"] += 1
            if sd["value"] < 0:
                out["flags"].append(_flag("range", "flag", label, cols[idx["sd"]], sd["raw"],
                                          f"A standard deviation cannot be negative ({sd['raw']})."))
            elif lo and hi and n and n > 1:
                span = (hi["value"] + _unit(hi["decimals"] or 0) / 2) - (lo["value"] - _unit(lo["decimals"] or 0) / 2)
                most = span / 2 * math.sqrt(n / (n - 1)) + _unit(sd["decimals"] or 0) / 2
                if sd["value"] > most:
                    out["flags"].append(_flag(
                        "range", "flag", label, cols[idx["sd"]], sd["raw"],
                        f"No data between {lo['raw']} and {hi['raw']} can have a standard deviation of {sd['raw']} "
                        f"(N = {n:,}).",
                        f"Largest possible: half the range × √(N/(N−1)) = {span:.4g}/2 × √({n}/{n - 1}) = {most:.4g}"))
        if mean and n:
            var = _variable_for_row(label.replace(":", " "), variables, data_cols) if data_cols else None
            if var and _integer_column(profile, var):
                d = mean["decimals"] or 0
                ok = grim_possible(float(mean["value"]), d, n)
                if ok is not None:
                    out["n_checked"] += 1
                    if not ok:
                        out["flags"].append(_flag(
                            "grim", "flag", label, cols[idx["mean"]], mean["raw"],
                            f"No total of {n:,} whole numbers ({var}, whole numbers in the data) has a mean of "
                            f"{mean['raw']} once rounded to {d} decimal{'s' if d != 1 else ''}. Possible explanations: "
                            "this row's N differs (missing values), weights, or a typo.",
                            "Nearest possible values: " + _nearest_counts(float(mean["value"]), d, n, 1.0)))
    out["checks"].append("means within min–max, standard deviations possible for the range (summary statistics)")
    if overall_n or "count" in idx:
        out["checks"].append("means of whole-number columns against N (GRIM)")


def _regression(target: dict, document: dict | None, out: dict) -> None:
    table = target["table"]
    cols = table.get("columns") or []
    note = target.get("note") or ""
    rows = [r for r in table.get("rows") or [] if r.get("kind") == "value" and r.get("se")]
    if not rows:
        out["skipped"].append("No coefficients printed with a standard error below them, so stars were not checked.")
        return
    if NOT_SE.search(note):
        out["skipped"].append("The note says the numbers in parentheses are not standard errors, so stars were not "
                              "checked against them.")
        return
    if not any((c.get("stars") or 0) > 0 or "†" in (c.get("raw") or "") for r in rows for c in r.get("values") or []):
        out["skipped"].append("The table prints no significance stars, so there were none to check.")
        return
    legend = significance_legend(document, [note] + list(table.get("notes") or []), target.get("page"),
                                 target.get("label"))
    levels = legend["levels"]
    obs = next((int(c["value"]) for r in table.get("rows") or [] if r.get("kind") == "value"
                and re.match(r"^(observations|n|obs\.?)$", r.get("label", "").strip(), re.I)
                for c in r.get("values") or [] if c.get("value") is not None and float(c["value"]).is_integer()), None)
    assumed = (" (the conventional levels: no legend was found)" if legend.get("assumed") else
               f" (the legend from {legend.get('where_text') or 'the paper'})")
    for r in rows:
        for i, c in enumerate(r.get("values") or []):
            se = (r.get("se") or [])[i] if i < len(r.get("se") or []) else None
            if c.get("value") is None or not se or se.get("value") in (None, 0):
                continue
            b, s = abs(float(c["value"])), float(se["value"])
            hb, hs = _unit(c.get("decimals") or 0) / 2, _unit(se.get("decimals") or 0) / 2
            if s - hs <= 0:
                continue
            z_hi, z_lo = (b + hb) / (s - hs), max(b - hb, 0) / (s + hs)
            most, least = stars_for(_p_normal(z_hi), levels), stars_for(_p_normal(z_lo), levels)
            printed = 0.5 if "†" in (c.get("raw") or "") else (c.get("stars") or 0)
            out["n_checked"] += 1
            col = cols[i] if i < len(cols) else str(i + 1)
            arith = (f"|coefficient| / SE = {b:g} / {s:g} = {b / s:.2f}; at any value they round from, z is "
                     f"{z_lo:.2f}–{z_hi:.2f}, p = {_p_normal(z_hi):.3g}–{_p_normal(z_lo):.3g}{assumed}")
            if printed > most:
                out["flags"].append(_flag(
                    "stars", "flag", r.get("label", ""), col, c.get("raw") or "",
                    f"{_cap(star_text(printed))} printed, but the coefficient and its standard error give at most "
                    f"{star_text(most)}. Possible explanations: a one-sided test, a different standard error than the "
                    "one printed, or a typo.", arith))
            elif printed < least:
                small = obs is not None and obs < 200
                out["flags"].append(_flag(
                    "stars", "note" if small or obs is None else "flag", r.get("label", ""), col, c.get("raw") or "",
                    f"{_cap(star_text(printed))} printed, but the coefficient and its standard error give at least "
                    f"{star_text(least)} with a normal approximation. A t distribution with few degrees of freedom "
                    "(small samples, few clusters) gives larger p-values and could explain it"
                    + (f"; this table has N = {obs:,}." if obs else "."), arith))
    out["checks"].append("stars against the printed coefficient and standard error" + assumed)
    out["legend"] = legend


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
    if profile is None and table.get("classification") != "regression":
        out["skipped"].append("No data attached, so means were not checked for whole-number columns (GRIM).")
    out["n_flags"] = sum(1 for f in out["flags"] if f["severity"] == "flag")
    out.pop("legend", None)
    return out
