"""Two verdicts per value: besides the numeric match (within the printed precision), whether the reproduction reaches
the same conclusion as the paper: the same sign, the same significance band (judged with the table's own star
legend), and how large the estimate is relative to the paper's; and, across the variants of the open decisions,
how often that conclusion holds (a robustness summary).

A value can miss numerically yet support the same conclusion (0.091 against a printed 0.097***, both clearly
positive and significant), or match to the printed digits yet sit in another significance band. Both verdicts are
shown, never merged into one.

The legend is looked for in the note printed under the table, then in a sentence on the table's page, then anywhere
in the paper; without one, the conventional * p<0.10, ** p<0.05, *** p<0.01 is used and marked as assumed. A table
that prints no stars at all has no significance band to compare: only the sign and the size are judged.
"""
from __future__ import annotations

import math
import re

CONVENTIONAL = [{"stars": 1, "p": 0.10}, {"stars": 2, "p": 0.05}, {"stars": 3, "p": 0.01}]
DAGGER = 0.5  # a dagger (†) marks a level below one star
_SYM = r"(\*{1,4}|†|\+)"  # "+" marks a level below one star in esttab output, like a dagger
_NUM = r"(\d+(?:\.\d+)?)"
# "* p < 0.10", "** p<.05", "***: p < 0.01", "* denotes p < 0.05", "† p < 0.10", "p-values: * < 0.10",
# "* p-value < 0.05"
PAIR = re.compile(_SYM + r"\s*(?:[:=]\s*|indicates?\s+|denotes?\s+)?(?:significan\w*\s+at\s+)?(?:the\s+)?"
                         r"\(?\s*(?:p(?:[- ]?values?)?\s*)?[<≤]\s*(0?\.\d+)", re.I)
# "* significant at 10%", "** significant at the 5 percent level", "***: statistically significant at 1%",
# "* = 10%"
PAIR_PCT = re.compile(_SYM + r"\s*(?:(?:[:=]\s*|indicates?\s+|denotes?\s+)?(?:statistically\s+)?significan\w*\s+at\s+"
                             r"(?:the\s+)?|=\s*)" + _NUM + r"\s*(%|percent|per\s+cent)", re.I)
# "Statistical significance: ***1%, **5%, *10%"
# A star mark and its level with words between: "** at the 95% level", "*** significant at 99%", "* 90% confidence".
PAIR_WORDS = re.compile(_SYM + r"\s*(?:(?:is|are|denotes?|indicates?|=|:)\s+)?(?:statistically\s+)?(?:significan\w*\s+)?"
                        r"(?:at\s+)?(?:the\s+)?" + _NUM + r"\s*(?:%|percent)", re.I)
PAIR_TIGHT = re.compile(_SYM + r"\s*" + _NUM + r"\s*(%|percent)", re.I)
# "significant at the 5% (*), 1% (**) and 0.1% (***) levels"
PAIR_AFTER = re.compile(_NUM + r"\s*(%|percent)?\s*(?:level|confidence(?:\s+level)?)?\s*\(\s*(\*{1,4}|†|\+)\s*\)", re.I)
# "***, ** and * denote significance at the 1%, 5% and 10% levels"; "***, **, * Significant at the 1, 5, and 10
# percent levels"; "… at the 0.01, 0.05 and 0.10 levels"
LISTED = re.compile(r"((?:(?:\*{1,4}|†|\+)\s*,?\s*(?:and|&)?\s*){2,})(?:(?:indicate|denote|represent|mark|show)\w*\s+"
                    r"(?:statistical\s+)?significance|(?:are\s+|is\s+)?(?:statistically\s+)?significant)\s+at\s+"
                    r"(?:the\s+)?((?:\d+(?:\.\d+)?\s*(?:%|percent)?\s*,?\s*(?:and|&)?\s*){2,})", re.I)
# "Significance at the 5%, 1% and 0.1% levels is denoted by *, ** and ***, respectively."
LISTED_REV = re.compile(r"significan\w*\s+at\s+(?:the\s+)?((?:\d+(?:\.\d+)?\s*(?:%|percent)?\s*,?\s*(?:and|&)?\s*){2,})"
                        r"(?:levels?\s+)?(?:is|are)?\s*(?:denoted|indicated|marked|shown)\s+(?:by|with)\s+"
                        r"((?:(?:\*{1,4}|†|\+)\s*,?\s*(?:and|&)?\s*){2,})", re.I)


def _level(sym: str) -> float:
    return DAGGER if sym in {"†", "+"} else sym.count("*")


def _as_p(x: float, pct: bool) -> float:
    return x / 100 if pct or x >= 1 else x


def _pct_after(text: str, nums: str, end: int) -> bool:
    """The listed numbers are percentages: a % among them, or "percent" right after them (not a later "95%")."""
    return "%" in nums or "percent" in nums.lower() or bool(re.match(r"\s*(percent|per cent)\b", text[end:], re.I))


def _pairs(text: str) -> tuple[list[tuple[str, float]], tuple[int, int] | None]:
    """The (symbol, p) pairs a legend states, and where in ``text`` it is."""
    # Interval legends: "*0.01<p<0.05, **0.001<p<0.01, ***p<0.001", "* 0.05 > p > 0.01": each mark's upper bound
    P_ = r"p(?:[- ]?value)?"
    iv = list(re.finditer(r"(\*{1,4}|†)\s*:?\s*(?:0?\.\d+\s*[<≤]\s*)?" + P_ + r"\s*[<≤]\s*(0?\.\d+)|(\*{1,4}|†)\s*:?\s*(0?\.\d+)\s*[>≥]\s*"
                          + P_ + r"\b|(\*{1,4}|†)\s*:?\s*" + P_ + r"\s+between\s+0?\.\d+\s+and\s+(0?\.\d+)", text, re.I))
    if len(iv) >= 2 and re.search(r"\d\s*[<≤]\s*" + P_ + r"\s*[<≤]|[>≥]\s*" + P_ + r"\s*[>≥]|\bbetween\b", text, re.I):
        pairs = [((m.group(1) or m.group(3) or m.group(5)), float(m.group(2) or m.group(4) or m.group(6))) for m in iv]
        if len({sy for sy, _ in pairs}) == len(pairs):
            return pairs, (iv[0].start(), iv[-1].end())
    ms = list(PAIR.finditer(text))
    if ms:
        return [(m.group(1), float(m.group(2))) for m in ms], (ms[0].start(), ms[-1].end())
    for rx, sym_g, num_g in ((LISTED, 1, 2), (LISTED_REV, 2, 1)):
        m = rx.search(text)
        if m:
            syms = re.findall(r"\*{1,4}|†|\+", m.group(sym_g))
            nums = re.findall(r"\d+(?:\.\d+)?", m.group(num_g))
            pct = _pct_after(text, m.group(num_g), m.end(num_g))
            if len(syms) == len(nums) and len(syms) >= 2:  # ("***" alone is one mark, not "**" and "*")
                return [(sy, _as_p(float(n), pct)) for sy, n in zip(syms, nums)], (m.start(), m.end())
    cands = [list(PAIR_PCT.finditer(text)), list(PAIR_WORDS.finditer(text))]
    ms = max(cands, key=lambda c: len({m.group(1) for m in c}))
    if ms and (len(ms) >= 2 or ms is cands[0]):
        return [(m.group(1), float(m.group(2)) / 100) for m in ms], (ms[0].start(), ms[-1].end())
    ms = list(PAIR_AFTER.finditer(text))
    if len(ms) >= 2 and re.search(r"significan|\bstars?\b|\blevels?\b|confidence", text, re.I):
        return [(m.group(3), _as_p(float(m.group(1)), bool(m.group(2)))) for m in ms], (ms[0].start(), ms[-1].end())
    # Plain decimals after the marks, "Levels of significance: *** 0.01, ** 0.05, * 0.10"
    plain = list(re.finditer(r"(\*{1,4}|†)\s*[:=]?\s*(0?\.\d+)\b(?!\s*%)", text))
    if len(plain) >= 2 and len({m.group(1) for m in plain}) == len(plain) and re.search(r"significan|p-?values?|levels?",
                                                                                       text, re.I):
        return [(m.group(1), float(m.group(2))) for m in plain], (plain[0].start(), plain[-1].end())
    ms = list(PAIR_TIGHT.finditer(text))
    if ms and re.search(r"significan|p-?values?", text, re.I):
        return [(m.group(1), float(m.group(2)) / 100) for m in ms], (ms[0].start(), ms[-1].end())
    # A bare legend, "* 10%, ** 5%, *** 1%": two or more star marks, each with its level, written together.
    if len(ms) >= 2 and len({m.group(1) for m in ms}) == len(ms) \
            and all(ms[i + 1].start() - ms[i].end() <= 12 for i in range(len(ms) - 1)):
        return [(m.group(1), float(m.group(2)) / 100) for m in ms], (ms[0].start(), ms[-1].end())
    return [], None


def legend_from(texts: list[str]) -> dict | None:
    """The star legend in the first of ``texts`` that states one, or None. ``source`` quotes the legend itself."""
    for text in texts:
        if not text:
            continue
        levels: dict[float, float] = {}
        pairs, span = _pairs(text)
        for sym, p in pairs:
            if 0.5 <= p < 1:
                # "at the 90%, 95% and 99% (confidence) levels": a significance level is never 0.5 or more, so these
                # are confidence levels, p < 0.10, 0.05, 0.01
                p = round(1 - p, 6)
            if 0 < p < 1:
                levels[_level(sym)] = p
        keys = sorted(levels)
        ps = [levels[k] for k in keys]
        reordered = False
        if len(ps) > 1 and len(set(ps)) == len(ps) and ps == sorted(ps):
            # "*, ** and *** denote significance at 1%, 5% and 10%": read with more stars for a smaller p, as almost
            # every paper means, but marked: it may mean what it says, so nothing is decided on it alone.
            levels = dict(zip(keys, sorted(ps, reverse=True)))
            reordered = True
        if any(k >= 1 for k in levels):
            lo, hi = span or (0, len(text))
            a = max(0, lo - 60)
            if a:  # start at a word, not mid-word ("…eses.")
                sp = text.find(" ", a)
                a = sp + 1 if 0 <= sp < lo else a
            quote = text[a:hi + 20].strip()
            return {"levels": [{"stars": k, "p": levels[k]} for k in sorted(levels)],
                    "source": ("…" if a else "") + quote + ("…" if hi + 20 < len(text) else ""),
                    "assumed": False, "unsupported": "‡" in text, "reordered": reordered}
    return None


def significance_legend(document: dict | None, table_notes: list[str] | None, page: int | None = None,
                        label: str | None = None) -> dict:
    """The table's legend: from the note printed under it, else a sentence on its page, else anywhere in the paper;
    otherwise the conventional * p<0.10, ** p<0.05, *** p<0.01, marked as assumed. ``where`` says which."""
    sentences = (document or {}).get("sentences", [])
    on_page = [s for s in sentences if page is not None and str(s.get("page")) == str(page)]
    found = legend_from(list(table_notes or []))
    if found:
        return {**found, "where": "table_note", "where_text": f"the note under {label or 'the table'}"}
    first = {id(s) for s in on_page}
    for s in on_page + [s for s in sentences if id(s) not in first]:
        hit = legend_from([s["text"]])
        if hit:
            same = page is not None and str(s.get("page")) == str(page)
            return {**hit, "where": "page" if same else "paper", "page": s.get("page"),
                    "where_text": f"a sentence on p. {s.get('page')}" + ("" if same or page is None else
                                                                          f" (the table is on p. {page})")}
    return {"levels": CONVENTIONAL, "source": None, "assumed": True, "where": "assumed",
            "where_text": "the conventional levels (no legend found in the paper)"}


def stars_for(p: float | None, levels: list[dict]) -> float | None:
    """The highest level whose threshold ``p`` passes (0 when none does)."""
    if p is None or (isinstance(p, float) and math.isnan(p)):
        return None
    return max((lv["stars"] for lv in levels if p < lv["p"]), default=0)


def reported_stars(row: dict) -> float | None:
    raw = str(row.get("reported_raw") or "")
    if "†" in raw or re.search(r"[\d)]\+$", raw):
        return DAGGER
    return row.get("stars")


def star_text(n: float | None) -> str:
    if n is None:
        return "?"
    if n == DAGGER:
        return "†"
    return "*" * int(n) if n else "no stars"


def _sign(x: float | None) -> int | None:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    return 0 if x == 0 else (1 if x > 0 else -1)


def value_checks(row: dict, values: dict, legend: dict, table_has_stars: bool = True) -> dict | None:
    """The conclusion checks for one compared coefficient, or None for other kinds of value."""
    if row.get("kind") != "coef" or row.get("computed") is None or row.get("reported") is None:
        return None
    reported, computed = float(row["reported"]), float(row["computed"])
    if math.isnan(computed):
        return None
    rs, cs = _sign(reported), _sign(computed)
    sign = "n/a" if rs in (0, None) or cs in (0, None) else ("same" if rs == cs else "opposite")
    pkey = "p:" + row["key"].split(":", 1)[1]
    p = values.get(pkey)
    usable = table_has_stars and not legend.get("unsupported")
    computed_stars = stars_for(p, legend["levels"]) if usable else None
    paper_stars = reported_stars(row) if usable else None
    if not usable:
        band = "n/a"
    elif computed_stars is None or paper_stars is None:
        band = "n/a"
    else:
        band = "same" if computed_stars == paper_stars else "different"
    ratio = computed / reported if reported else None
    reasons, unclear, notes = [], [], []
    neither_significant = band == "same" and computed_stars == 0
    if sign == "opposite" and neither_significant:
        notes.append("the sign is reversed, but neither estimate is significant")
    elif sign == "opposite":
        reasons.append("the sign is reversed")
    if band == "same" and legend.get("reordered"):
        notes.append("the paper's legend lists more stars beside weaker levels; it was read in the usual order")
    if band == "different" and legend.get("assumed"):
        # Judged only with the conventional levels, because the paper's legend was not found: not enough to call the
        # conclusion different.
        unclear.append(f"{star_text(paper_stars)} in the paper, {star_text(computed_stars)} in this run with the "
                       "conventional levels, but the paper's own legend was not found")
    elif band == "different" and legend.get("reordered"):
        unclear.append(f"{star_text(paper_stars)} in the paper, {star_text(computed_stars)} in this run, but the "
                       "paper's legend lists more stars beside weaker levels, so it was read in the usual order")
    elif band == "different":
        reasons.append(f"{star_text(paper_stars)} in the paper, {star_text(computed_stars)} in this run")
    if sign == "n/a":
        unclear.append("the paper prints 0" if rs == 0 else "the estimate is 0" if cs == 0 else "no sign to compare")
    if band == "n/a":
        unclear.append("the table prints no significance stars" if not table_has_stars else
                       "the legend uses a symbol (‡) that is not read" if legend.get("unsupported") else
                       "no p-value from the run" if computed_stars is None else "no stars read from the paper")
    if ratio is not None and ratio > 0 and not (0.5 <= ratio <= 2):
        notes.append(f"the estimate is {ratio:.2f}× the paper's")
    if reasons:
        conclusion = "different"
    elif unclear and band == "different":
        conclusion = "unclear"
    elif sign == "same" and band == "same" or neither_significant and sign != "n/a":
        conclusion = "same"
    else:
        conclusion = "unclear"
    return {"sign": sign, "band": band, "p": p, "computed_stars": computed_stars, "reported_stars": paper_stars,
            "ratio": ratio, "relative_difference": abs(computed - reported) / abs(reported) if reported else None,
            "conclusion": conclusion, "reasons": reasons, "unclear": unclear if conclusion == "unclear" else [],
            "notes": notes}


def table_has_stars(comparisons: list[dict]) -> bool:
    return any((c.get("stars") or 0) > 0 or reported_stars(c) == DAGGER
               for c in comparisons if c.get("kind") == "coef")


def conclusion_summary(rows: list[dict]) -> dict | None:
    """The second verdict over the compared coefficients, naming each coefficient that differs."""
    checked = [r for r in rows if r.get("checks")]
    if not checked:
        return None
    n = len(checked)
    plural = "s" if n != 1 else ""
    same = [r for r in checked if r["checks"]["conclusion"] == "same"]
    diff = [r for r in checked if r["checks"]["conclusion"] == "different"]
    unclear = [r for r in checked if r["checks"]["conclusion"] == "unclear"]
    signs = sum(1 for r in checked if r["checks"]["sign"] == "same")
    bands = sum(1 for r in checked if r["checks"]["band"] == "same")
    numeric_miss = sum(1 for r in same if r.get("status") == "mismatch")
    sized = [r for r in same if any("× the paper's" in x for x in r["checks"].get("notes", []))]

    def named(rs: list[dict], key: str) -> str:
        return "; ".join(f"{r.get('label')}: {', '.join(r['checks'][key])}" for r in rs)

    if diff:
        verdict = "different"
        text = f"The conclusion differs for {len(diff)} of {n} coefficient{plural}: {named(diff, 'reasons')}."
    elif len(same) == n:
        verdict = "same"
        text = (("Same conclusion for the one coefficient" if n == 1 else f"Same conclusion for all {n} coefficients")
                + ": the sign and the significance band agree with the "
                "paper" + (f", although {numeric_miss} differ{'s' if numeric_miss == 1 else ''} numerically"
                           if numeric_miss else "") + ".")
    elif all(r["checks"]["band"] == "n/a" for r in checked) and \
            all("no significance stars" in " ".join(r["checks"].get("unclear") or []) for r in unclear):
        verdict = "unclear"
        text = (f"The table prints no significance stars, so significance cannot be compared; the sign agrees with the "
                f"paper for {signs} of {n} coefficient{plural}.")
        unclear = []
    else:
        verdict = "unclear"
        text = (f"Same conclusion for {len(same)} of {n} coefficient{plural}; the rest could not be judged.")
    if unclear and verdict != "unclear":
        text += f" Not judged: {named(unclear, 'unclear')}."
    elif unclear:
        text += f" ({named(unclear, 'unclear')}.)"
    if sized:
        text += (" Size differs by more than a factor of two for " + "; ".join(
            f"{r.get('label')} ({r['checks']['ratio']:.2f}×)" for r in sized) + ".")
    return {"verdict": verdict, "text": text, "n": n, "same": len(same), "same_sign": signs, "same_band": bands,
            "different": len(diff), "unclear": len(unclear)}


def robustness(db, run) -> dict | None:
    """How often each coefficient keeps the paper's sign and significance band across the runs of the open
    decisions' variants (the run's family, see services/variants.py): the latest finished run of each member. Runs
    made before this check are judged now, with this run's legend. None without at least two runs."""
    from sqlalchemy import select

    from ...models import Plan, Run
    from ..variants import base_of

    plan = db.get(Plan, run.plan_id) if run.plan_id else None
    if plan is None or plan.kind != "reproduction":
        return None
    base, members = base_of(db, plan)
    cmp = run.comparison or {}
    legend = cmp.get("legend") or {"levels": CONVENTIONAL, "assumed": True}
    stars = table_has_stars([r for r in cmp.get("rows", [])])
    results, running, failed = [], 0, 0
    for p in members:
        runs = list(db.scalars(select(Run).where(Run.plan_id == p.id).order_by(Run.created_at.desc())))
        if any(r.status in {"queued", "running"} for r in runs):
            running += 1
        done = next((r for r in runs if r.status == "succeeded"), None)
        if done is not None:
            results.append((p, done))
        elif any(r.status == "failed" for r in runs):
            failed += 1
    if len(results) < 2:
        return None
    by_key: dict[str, dict] = {}
    for p, r in results:
        values = (r.outputs or {}).get("values") or {}
        for row in (r.comparison or {}).get("rows", []):
            c = value_checks(row, values, legend, stars)  # every run judged with the same legend
            if not c:
                continue
            k = by_key.setdefault(row["key"], {"label": row.get("label"), "n": 0, "n_judged": 0, "same_sign": 0,
                                               "same_band": 0, "same_conclusion": 0, "values": []})
            k["n"] += 1
            k["n_judged"] += c["conclusion"] != "unclear"
            k["same_sign"] += c["sign"] == "same"
            k["same_band"] += c["band"] == "same"
            k["same_conclusion"] += c["conclusion"] == "same"
            k["values"].append(row.get("computed"))
    for k in by_key.values():
        vals = [v for v in k.pop("values") if v is not None]
        k["min"], k["max"] = (min(vals), max(vals)) if vals else (None, None)
    return {"n_runs": len(results), "n_running": running, "n_failed": failed, "rows": by_key,
            "base_plan_id": base.id}


def legend_sentence(legend: dict | None) -> str:
    """How significance was judged, in one sentence (for the report and the exports)."""
    if not legend:
        return ""
    if legend.get("table_has_stars") is False:
        return "The table prints no significance stars, so only the sign and the size are compared."
    levels = ", ".join(f"{star_text(lv['stars'])} p<{lv['p']}" for lv in legend.get("levels", []) if lv["stars"] > 0)
    if legend.get("assumed"):
        return f"Significance judged with the conventional {levels}: no legend was found in the paper."
    return f"Significance judged with the legend from {legend.get('where_text') or 'the paper'} ({levels})."


def robustness_sentence(rob: dict | None) -> str:
    """Counts only the runs where a coefficient's conclusion could be judged; with none, the sign alone is reported."""
    if not rob or not rob.get("rows"):
        return ""
    rows = list(rob["rows"].values())
    judged = [r for r in rows if r.get("n_judged", r["n"])]
    if not judged:
        return (f"Across {rob['n_runs']} runs with different choices for the open decisions, the conclusion could not be "
                "judged (" + "; ".join(f"{r['label']}: the sign agrees with the paper in {r['same_sign']} of {r['n']}"
                                     for r in rows) + ").")
    held = [r for r in judged if r["same_conclusion"] == r.get("n_judged", r["n"])]
    not_held = [f"{r['label']} ({r['same_conclusion']} of {r.get('n_judged', r['n'])})" for r in judged
                if r["same_conclusion"] < r.get("n_judged", r["n"])]
    partial = [r for r in judged if r.get("n_judged", r["n"]) < r["n"]]
    return (f"Across {rob['n_runs']} runs with different choices for the open decisions (the base plan and its "
            f"variants), the conclusion holds in every run where it could be judged for {len(held)} of {len(judged)} "
            f"coefficient{'s' if len(judged) != 1 else ''}" + (f"; not for {', '.join(not_held)}" if not_held else "")
            + "." + (f" {len(partial)} could not be judged in every run." if partial else "")
            + (f" Not judged in any run: {', '.join(r['label'] for r in rows if r not in judged)}."
               if len(judged) < len(rows) else "")
            + (f" {rob['n_running']} more still running." if rob.get("n_running") else "")
            + (f" {rob['n_failed']} failed and {'is' if rob['n_failed'] == 1 else 'are'} not counted."
               if rob.get("n_failed") else ""))
