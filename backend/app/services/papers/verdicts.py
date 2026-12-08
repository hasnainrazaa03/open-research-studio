"""Two verdicts per value: besides the numeric match (within the printed precision), whether the reproduction reaches
the same conclusion as the paper: the same sign, the same significance band (judged with the table's own star
legend), and how large the estimate is relative to the paper's; and, across the variants of the open decisions,
how often that conclusion holds (a robustness summary).

A value can miss numerically yet support the same conclusion (0.091 against a printed 0.097***, both clearly
positive and significant), or match to the printed digits yet sit in another significance band. Both verdicts are
shown, never merged into one.
"""
from __future__ import annotations

import math
import re

CONVENTIONAL = [{"stars": 1, "p": 0.10}, {"stars": 2, "p": 0.05}, {"stars": 3, "p": 0.01}]
# "* p < 0.10", "** p<.05", "***: p < 0.01", "* denotes p < 0.05", "† p < 0.10"
PAIR = re.compile(r"(\*{1,4}|†)\s*(?:[:=]\s*|indicates?\s+|denotes?\s+)?(?:significan\w*\s+at\s+)?(?:the\s+)?"
                  r"\(?\s*p\s*[<≤]\s*(0?\.\d+)", re.I)
# "***, ** and * denote significance at the 1%, 5% and 10% levels"
LISTED = re.compile(r"((?:\*{1,4}\s*,?\s*(?:and|&)?\s*){2,})(?:indicate|denote|represent|mark)\w*\s+(?:statistical\s+)?"
                    r"significance\s+at\s+(?:the\s+)?((?:\d+(?:\.\d+)?\s*%?\s*,?\s*(?:and|&)?\s*){2,})", re.I)


def legend_from(texts: list[str]) -> dict | None:
    """The star legend in the first of ``texts`` that states one, or None."""
    for text in texts:
        pairs = [(m.group(1), float(m.group(2))) for m in PAIR.finditer(text)]
        if not pairs:
            m = LISTED.search(text)
            if m:
                stars = re.findall(r"\*{1,4}", m.group(1))
                pcts = [float(x) / 100 for x in re.findall(r"\d+(?:\.\d+)?", m.group(2))]
                if len(stars) == len(pcts):
                    pairs = list(zip(stars, pcts))
        levels = {}
        for sym, p in pairs:
            n = sym.count("*") if "*" in sym else 0  # a dagger is a level below one star
            if 0 < p < 1:
                levels[n] = p
        if any(k >= 1 for k in levels):
            return {"levels": [{"stars": k, "p": levels[k]} for k in sorted(levels)], "source": text[:300],
                    "assumed": False}
    return None


def significance_legend(document: dict | None, table_notes: list[str] | None, page: int | None = None) -> dict:
    """The table's legend: from its notes, else a sentence on its page, else anywhere in the paper; otherwise the
    conventional * p<0.10, ** p<0.05, *** p<0.01, marked as assumed."""
    sentences = (document or {}).get("sentences", [])
    on_page = [s["text"] for s in sentences if page is not None and str(s.get("page")) == str(page)]
    found = (legend_from(list(table_notes or [])) or legend_from(on_page)
             or legend_from([s["text"] for s in sentences]))
    return found or {"levels": CONVENTIONAL, "source": None, "assumed": True}


def stars_for(p: float | None, levels: list[dict]) -> int | None:
    if p is None or (isinstance(p, float) and math.isnan(p)):
        return None
    return sum(1 for lv in levels if lv["stars"] >= 1 and p < lv["p"])


def _sign(x: float | None) -> int | None:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    return 0 if x == 0 else (1 if x > 0 else -1)


def value_checks(row: dict, values: dict, legend: dict) -> dict | None:
    """The conclusion checks for one compared coefficient, or None for other kinds of value."""
    if row.get("kind") != "coef" or row.get("computed") is None or row.get("reported") is None:
        return None
    reported, computed = float(row["reported"]), float(row["computed"])
    rs, cs = _sign(reported), _sign(computed)
    sign = "n/a" if rs in (0, None) or cs in (0, None) else ("same" if rs == cs else "opposite")
    pkey = "p:" + row["key"].split(":", 1)[1]
    p = values.get(pkey)
    computed_stars = stars_for(p, legend["levels"])
    reported_stars = row.get("stars")
    if computed_stars is None or reported_stars is None:
        band = "n/a"
    else:
        band = "same" if computed_stars == reported_stars else "different"
    ratio = computed / reported if reported else None
    reasons = []
    if sign == "opposite":
        reasons.append("the sign is reversed")
    if band == "different":
        reasons.append(f"{'★' * computed_stars or 'no stars'} here against {'★' * reported_stars or 'no stars'} "
                       "in the paper")
    conclusion = ("different" if reasons else "same" if sign == "same" and band == "same" else "unclear")
    return {"sign": sign, "band": band, "p": p, "computed_stars": computed_stars, "reported_stars": reported_stars,
            "ratio": ratio, "relative_difference": abs(computed - reported) / abs(reported) if reported else None,
            "conclusion": conclusion, "reasons": reasons}


def conclusion_summary(rows: list[dict]) -> dict | None:
    """The second verdict over the compared coefficients."""
    checked = [r["checks"] for r in rows if r.get("checks")]
    if not checked:
        return None
    n = len(checked)
    same = sum(1 for c in checked if c["conclusion"] == "same")
    diff = [c for c in checked if c["conclusion"] == "different"]
    signs = sum(1 for c in checked if c["sign"] == "same")
    bands = sum(1 for c in checked if c["band"] == "same")
    numeric_miss = sum(1 for r in rows if r.get("checks") and r.get("status") == "mismatch" and r["checks"]["conclusion"] == "same")
    if diff:
        verdict = "different"
        text = (f"The conclusion differs for {len(diff)} of {n} coefficient{'s' if n != 1 else ''}: "
                + "; ".join(sorted({x for c in diff for x in c["reasons"]})) + ".")
    elif same == n:
        verdict = "same"
        text = (f"Same conclusion for all {n} coefficient{'s' if n != 1 else ''}: the sign and the significance band "
                "agree with the paper" + (f", although {numeric_miss} differ{'s' if numeric_miss == 1 else ''} "
                                          "numerically." if numeric_miss else "."))
    else:
        verdict = "unclear"
        text = f"The sign agrees for {signs} of {n} and the significance band for {bands} of {n}; the rest could not be judged."
    return {"verdict": verdict, "text": text, "n": n, "same": same, "same_sign": signs, "same_band": bands}


def robustness(db, run) -> dict | None:
    """How often each coefficient keeps the paper's sign and significance band across the variants of the open
    decisions (the run's family, see services/variants.py). None without variants that ran."""
    from sqlalchemy import select

    from ...models import Plan, Run
    from ..variants import base_of

    plan = db.get(Plan, run.plan_id) if run.plan_id else None
    if plan is None or plan.kind != "reproduction":
        return None
    _base, members = base_of(db, plan)
    results = []
    for p in members:
        done = db.scalars(select(Run).where(Run.plan_id == p.id, Run.status == "succeeded")
                          .order_by(Run.created_at.desc())).first()
        if done is not None:
            results.append((p, done))
    if len(results) < 2:
        return None
    by_key: dict[str, dict] = {}
    for p, r in results:
        for row in (r.comparison or {}).get("rows", []):
            c = row.get("checks")
            if not c:
                continue
            k = by_key.setdefault(row["key"], {"label": row.get("label"), "n": 0, "same_sign": 0, "same_band": 0,
                                               "same_conclusion": 0, "values": []})
            k["n"] += 1
            k["same_sign"] += c["sign"] == "same"
            k["same_band"] += c["band"] == "same"
            k["same_conclusion"] += c["conclusion"] == "same"
            k["values"].append(row["computed"])
    for k in by_key.values():
        vals = [v for v in k.pop("values") if v is not None]
        k["min"], k["max"] = (min(vals), max(vals)) if vals else (None, None)
    return {"n_runs": len(results), "rows": by_key}
