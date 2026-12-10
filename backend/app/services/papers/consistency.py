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
            always a note: a t distribution with few degrees of freedom, few clusters or adjusted p-values give larger
            p-values.

Precision comes first: a check runs only where its inputs are unambiguous, and a skip says why. The N used, and where
it came from, is part of every flag. Flags are never verdicts on the paper.

What is a flag and what is a note. A flag is arithmetic that holds whoever was counted: a range a summary-statistics
table cannot have, more stars than the estimate allows under the paper's own legend (and nothing says the tests are
one-sided, adjusted or not normal-based, or the numbers below are not standard errors), and an n (%) row over 100%
whose own label says n (%). Anything that depends on which N a share, percentage or mean is
of (a subgroup, those who answered, weighted, imputed or adjusted figures), n/N cells included, is a note, with data
attached or not.
Percentages in a table whose N counts units (countries, firms, schools) are averages or rates of each unit's own
figures and are not checked as shares.
"""
from __future__ import annotations

import math
import re

from .verdicts import significance_legend, star_text, stars_for

# A share of people or units: "(%)", "percent", "share (%)" — but not these, which are percentages of something else.
PCT_LABEL = re.compile(r"\(%\)|%\s*$|^\s*%\s|\(%\s+of\b|\bper ?cent\b|\bpercent\b|\(pct\)", re.I)
# "Share female", "Proportion with a degree": a share printed as a proportion (or a percentage).
PROP_LABEL = re.compile(r"^\s*(share|proportion|fraction)\b(?!\s+of\s+(income|wealth|spending|expenditure|budget|time|"
                        r"the\s+year|hours|gdp))", re.I)
NOT_A_SHARE = re.compile(r"\brates?\b|\bchange|\bgrowth|\bincrease|\bdecrease|\bdecline|\breturns?\b|\byields?\b|"
                         r"\bturnover\b|percentile|percentage points?|\bpp\b|\bp\.p\.|\bdifference|\bgap\b|\bratio\b|"
                         r"\bindex\b|\bscore\b|\bmean\b|\baverage\b|\bmedian\b|\bsd\b|\bs\.d\.|standard deviation|"
                         r"\bper\b|\bratio\b|\bshare of (income|wealth|spending|expenditure|budget)|\binflation\b|"
                         r"\bbalance\b|\bmargins?\b|\bdeficits?\b|\bsurplus\b|\bdebt\b|\bgdp\b|\binterest\b|\bprofit|"
                         r"\bhba1c\b|ejection|saturation|body fat|\befficiency\b|market share|vote share|\bturnout\b|"
                         r"\bshare of (the )?(year|time|day|hours)", re.I)
# Columns whose cells are not group statistics: differences, tests, errors.
NOT_A_GROUP = re.compile(r"\bdiff|difference|p-?val|^p$|\bt-?stat|^t$|^z$|\bs\.?e\.?$|std\.? ?err|^sd$|s\.d\.|"
                         r"standard dev|change|ratio|total|minus|\bgap\b|Δ|\bdelta\b|\bcoef|\bestimate|effect size|"
                         r"t-?test|\bvs\.?\b|versus|\(\d\)\s*[-−–]\s*\(\d\)|\b[A-Z]\s*[-−–]\s*[A-Z]\b|"
                         r"odds|hazard", re.I)
RATIO_ABBR = re.compile(r"\b(a?OR|a?HR|IRR|a?RR)s?\b")  # case-sensitive: "or" is a word, "OR" an odds ratio
# A row that states the N: "N", "Observations", "Respondents (N)", "Number of students", "Sample size".
N_ROW = re.compile(r"(n|obs\.?|observations|sample size|number of [a-z ]+|[a-z][a-z ]*\(\s*n\s*\)|n of [a-z ]+)",
                   re.I)
# "N = 5,466", "N = 5 466", and with European or Swiss separators "N = 1.234", "N = 1'234"
HEADER_N = re.compile(r"\b[Nn]\s*=\s*(\d{1,3}(?:[,.'’\u00a0\u2009\u202f ]\d{3})+|\d+)\b")
N_PCT_CELL = re.compile(r"^\s*([1-9]\d{0,2}(?:[,.'’\u00a0\u2009\u202f ]\d{3})+|\d+)\s*[(\[]\s*(\d+(?:[.,·]\d+)?)\s*%?\s*[)\]]\s*$")
# "12/40 (30.0)": the count, its own N and the percentage, all printed
N_SLASH_CELL = re.compile(r"^\s*(\d[\d,.'’  ]*?)\s*/\s*(\d[\d,.'’  ]*?)\s*[(\[]\s*(\d+(?:[.,·]\d+)?)\s*%?\s*[)\]]\s*$")
# Rows the column header's "n (%)" does not cover: measurements printed as mean (SD) or mean ± SD.
MEANISH = re.compile(r",\s*(years?|yrs|months?|weeks?|days?|hours?|mmhg|kg|g|cm|mm|m|g/dl|mg/dl|mmol/l|kg/m2|kg/m²|"
                     r"score|points?|units?|\$|usd|eur)\b|\b(age|bmi|body mass|blood pressure|mmhg|height|weight|income|"
                     r"duration|length of|score|index|level|concentration|number of|count of|years of|hours of)\b", re.I)
THOUSANDS = re.compile(r"^[1-9]\d{0,2}(?:[,.'’\u00a0\u2009\u202f ]\d{3})+$")
EXPLICIT_MEAN = re.compile(r"\bmean\b|\baverage\b", re.I)
MEAN_WORDS = re.compile(r"\bmeans?\b|\bmedians?\b|\bm\s*\(\s*sd\s*\)|\bsd\b|s\.d\.|standard deviations?|±|\biqr\b|"
                        r"interquartile", re.I)
NOT_MEAN = re.compile(r"\bsd\b|s\.d\.|standard deviation|\bstd\b|\bmedian\b|\bmin|\bmax|\brange\b|\biqr\b", re.I)
# What a note says the numbers in parentheses are: each "parentheses" / "brackets" takes the statistic named nearest
# before it in its sentence ("Standard errors in parentheses, p-values in brackets"), else the one named after it.
STAT_NAMES = [("standard errors", re.compile(r"standard errors?|std\.? ?err\w*|\bs\.\s?e\.?s?\b|\bses?\b", re.I)),
              ("t statistics", re.compile(r"\bt[- ]?(stat\w*|values?|ratios?|scores?)\b|\bt\b(?=\s+(in|are)\b)", re.I)),
              ("z statistics", re.compile(r"\bz[- ]?(stat\w*|values?|scores?)\b", re.I)),
              ("p-values", re.compile(r"\bp[- ]?values?\b|probability values?|significance levels?\s*\(\s*p\s*\)|"
                                      r"\(\s*p\s*\)", re.I)),
              ("confidence intervals", re.compile(r"confidence intervals?|\bci\b", re.I))]
# Where they are printed: in parentheses, in brackets, or "below/under the estimates" (whatever the table uses).
# A note's sentences: split after "." or ";", but not after an abbreviation ("S.E. in parentheses", "Std. Err.").
_ABBR_END = re.compile(r"(?i)(\bs\.\s?e\.|\bstd\.|\berrs?\.|\bcoef\.|\be\.g\.|\bi\.e\.|\bcf\.|\bvs\.|\bal\.|\bno\.|"
                       r"\bcols?\.|\beq\.|\bfig\.)$")


def _note_sentences(text: str) -> list[str]:
    out: list[str] = []
    for part in re.split(r"(?<=[.;])\s+", text or ""):
        if out and _ABBR_END.search(out[-1]):
            out[-1] += " " + part
        else:
            out.append(part)
    return out


CONTAINERS = re.compile(r"parenthes\w*|brackets?|\b(below|beneath|under(neath)?)\s+(the\s+)?(estimates?|coefficients?|"
                        r"point estimates?)", re.I)
RATIOS = re.compile(r"odds ratios?|hazard ratios?|incidence[- ]rate ratios?|relative risks?|risk ratios?|"
                    r"exponentiated|\bexp\s*\(\s*b|\bIRRs?\b|\bORs\b", re.I)
NOT_COEF_ROW = re.compile(r"^(constant|intercept|_cons|cons\.?)$|\bmean\b|\baverage\b|\bbaseline\b|"
                          r"control group|comparison group|dep\.? var|\bsample\b", re.I)
# Stars that rest on something other than a two-sided normal test of the printed estimate and standard error.
OTHER_TESTS = re.compile(
    r"one[- ]sided|one[- ]tailed|single[- ]tailed|directional (tests?|hypothes\w*)|randomi[sz]ation[- ](inference|tests?|"
    r"p[- ]?values?)|permutation|bootstrap|\bwild\b|jackknife|exact (tests?|p[- ]?values?)|fisher'?s? exact|"
    r"multiple[- ](hypothes\w*[- ])?(testing|tests|comparisons?|inference|outcomes)|adjusted p|p[- ]?values?[^.]{0,30}"
    r"\b(adjusted|corrected)|(adjusted|corrected) (for )?multiple|corrected p|bonferroni|\bholm\b|[šs]id[áa]k|benjamini|"
    r"hochberg|yekutieli|\bfdr\b|false discovery|family[- ]?wise|\bfwer\b|\bq[- ]?values?\b|\bromano\b|westfall|"
    r"sharpened", re.I)
# Stars that test something other than "the coefficient is zero", said in the table's own note or caption, or in a
# sentence about the stars that names the table: against one ("the hypothesis that the coefficient equals one",
# "H0: beta = 1", "the null that the coefficient is one").
OTHER_NULL = re.compile(
    r"(?i)\b(tests?|testing|tested|hypothes[ie]s|whether|null)\s+(is\s+)?(that\s+|whether\s+|of\s+)?(the\s+)?(\w+\s+){0,2}?"
    r"(coefficients?|estimates?|effects?|elasticit(y|ies)|parameters?|betas?|β|slopes?|ratios?)\s+"
    r"(equals?|is equal to|are equal to|=|is|are)\s*(one|1|unity)\b(?!\s+of\b)"
    r"|\bH_?[0o]\s*:\s*[^.=]{0,25}=\s*(1|one)\b"
    r"|\bdiffer\w*\s+(significantly\s+)?from\s+(one|1|unity)\b")
# Comparisons the stars may test, read only in a sentence whose subject is the stars: another column, model or group
# ("differs significantly from column (1)", "a test of equality with the estimate in column (1)", "the coefficients in
# columns (1) and (2) are equal", "equality across treatment arms", "significant differences between groups", "a unit
# elasticity").
OTHER_NULL_COLUMN = re.compile(
    r"(?i)\b(differ\w*|equal\w*|against|relative\s+to|compared\s+(with|to))\s+(\w+\s+){0,4}?(in\s+)?(columns?|col\.|models?|"
    r"specifications?)\s*\(?\s*\d"
    r"|\bdifferences?\s+(from|with|to|relative to|between|across)\s+(the\s+)?(columns?|col\.|models?|specifications?|groups?|"
    r"arms?|conditions?|treatments?|the\s+(control|baseline|first|previous))"
    r"|\b(coefficients?|estimates?|effects?)\s+(in|across|of)\s+(the\s+)?(columns?|models?|specifications?|groups?|arms?)\b"
    r"[^.]{0,40}\b(are|is)\s+(the\s+)?(equal|same|identical)\b"
    r"|\bequality\s+(across|between|among|of)\s+(the\s+)?(\w+\s+)?(arms?|groups?|columns?|conditions?|treatments?|models?|"
    r"specifications?|coefficients?)"
    r"|\bunit(ary)?\s+(elasticit\w*|coefficients?|pass-?through|effects?)")
STAR_SUBJECT = re.compile(r"(?i)\b(stars?|asterisks?|significance\s+(levels?|stars?|markers?|symbols?|of\s+(the\s+)?"
                          r"(difference|test))|superscripts?|daggers?)\b")
# A sentence that opens by saying the estimates are means with their standard errors in brackets ("Means with standard
# errors in parentheses", "Means (standard errors in parentheses)"): stars beside means usually test differences
# between groups. Not a row's mean ("Mean (SE) of the dependent variable in the control group is in the bottom row").
MEANS_SE = re.compile(r"(?i)^\W*(notes?\s*[:.]\s*)?((group|sample|cell)\s+)?means?\b(\s+with|\s+and|\s*[(\[])\s*(their\s+)?"
                      r"(standard errors?|s\.\s?e\.|ses?\b)[^.]{0,30}\b(parenthes\w*|brackets?)")
MEANS_OF_A_ROW = re.compile(r"(?i)dependent variable|control|bottom|\brows?\b|baseline|\bmeans? of\b")


def _other_null(text: str, body: bool = False) -> re.Match | None:
    """The first sentence of ``text`` that says the stars test another hypothesis (or that the estimates are means).
    In the paper's body text only sentences about the stars count."""
    for sentence in _note_sentences(text):
        about_stars = STAR_SUBJECT.search(sentence)
        if body and not about_stars:
            continue
        m = OTHER_NULL.search(sentence) or (OTHER_NULL_COLUMN.search(sentence) if about_stars else None) or (
            MEANS_SE.search(sentence) if not body and not MEANS_OF_A_ROW.search(sentence) else None)
        if m:
            return m
    return None


# The note says the shares are of those who answered (so a row's N may be smaller than the table's).
ANSWERED = re.compile(r"\banswered\b|\bresponded\b|\bnon-?missing\b|\bvalid (percent|percentages|responses|answers|"
                      r"cases)\b|\bexcluding missing\b|\bmissing\b[^.]{0,40}\bexcluded\b|\bavailable (data|cases)\b|"
                      r"denominators? (var(y|ies)|differ)|\bwith (non-?missing|valid|available) data\b|\bns?\s+var(y|ies)\b|"
                      r"sample sizes? (var(y|ies)|differ)|\bnon-?response\b|\b(due to|because of) missing\b|"
                      r"\bmissing (data|responses|values|answers)\b", re.I)
# Printed in other units than the data: GRIM on whole numbers does not apply.
OTHER_UNITS = re.compile(r"thousand|million|billion|'000|\b000s?\b|\$\s?k\b|\bk\b|\blogs?\b|\bln\b|logarithm|"
                         r"per capita|\bper\b|standardi[sz]ed|z-?scores?|\bindex\b|\bshare\b|\bpercent|%", re.I)
# Words that say nothing about which column a row is (for the exact match a flag needs).
MATCH_STOP = {"share", "proportion", "fraction", "percent", "percentage", "pct", "of", "the", "a", "an", "n", "no",
              "number", "mean", "average", "avg", "with", "who", "are", "is", "in", "has", "have", "had", "and", "or",
              "at", "by", "for", "on", "to", "yes", "years", "year", "yrs", "months", "days", "hours", "dollars", "usd",
              "kg", "cm", "respondents", "participants", "people", "persons", "sample", "all", "any"}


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


def _count(cell: dict | None) -> int | None:
    """A printed count: "1,234", "1 234", and "1.234" or "1'234" as thousands (a count is never a fraction)."""
    if not cell:
        return None
    raw = str(cell.get("raw") or "").strip()
    if THOUSANDS.match(raw):
        return int(re.sub(r"\D", "", raw))
    v = cell.get("value")
    return int(v) if v is not None and float(v).is_integer() and v > 0 else None


def _row_ns(table: dict) -> tuple[dict[int, list[tuple[int | None, str]]], list[str]]:
    """For each row index, the N of each column and where it came from: the N row of the row's own group, else the
    table's only ungrouped N row, else "N = …" in the column header. Ambiguous cases get no N."""
    cols = table.get("columns") or []
    rows = table.get("rows") or []
    notes: list[str] = []

    def ns_of(r: dict) -> list[int | None]:
        vals = r.get("values") or []
        return [_count(vals[i]) if i < len(vals) else None for i in range(len(cols))]

    def is_n(ri: int, r: dict) -> bool:
        if r.get("kind") != "value" or not _is_n_row(r.get("label", "")):
            return False
        if not any(n for n in ns_of(r)) or any(c.get("value") is not None and not float(c["value"]).is_integer()
                                               and _count(c) is None for c in r.get("values") or []):
            return False  # an N is a whole number ("Number of children 2.1" is a mean)
        if re.match(r"(?i)number of", r.get("label", "").strip()):
            # "Number of children" is a characteristic unless it opens its group, as an N row does.
            first = next((i for i, x in enumerate(rows) if x.get("kind") == "value" and x.get("group") == r.get("group")), None)
            return first == ri
        return True
    n_rows = [(ri, r) for ri, r in enumerate(rows) if is_n(ri, r)]
    by_group: dict[str | None, list[tuple[int, dict]]] = {}
    for ri, r in n_rows:
        by_group.setdefault(r.get("group"), []).append((ri, r))
    found_all = [[int(re.sub(r"\D", "", x)) for x in HEADER_N.findall(h or "")] for h in cols]
    header = []
    for i, found in enumerate(found_all):
        # "Men (N = 5466) T2DM (N = 207)": the outer group's N is printed over several columns, the inner one is this
        # column's. Several N that are all its own ("Households (N = 300) Individuals (N = 1,200)", "N = 200; n = 25
        # lost to follow-up") say nothing certain: no N.
        others = {n for j, f in enumerate(found_all) if (cols[j] or "") != (cols[i] or "") for n in f}  # (an n and a % column
        # under one heading have the same text: one heading)
        own = [n for n in found if n not in others] if len(found) > 1 else found
        header.append(own[0] if len(own) == 1 else (found[0] if len(set(found)) == 1 else None))
        if len(found) > 1 and len(own) != 1 and len(set(found)) > 1:
            notes.append(f"The heading “{cols[i]}” gives several N, so its column was not checked against an N.")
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


def _col(profile: dict | None, name: str | None) -> dict:
    return next((c for c in (profile or {}).get("columns", []) if c["name"] == name), {}) if name else {}


def _integer_column(profile: dict | None, name: str | None) -> bool:
    c = _col(profile, name)
    return bool((c.get("stats") or {}).get("is_integer")) and c.get("kind") in {"numeric", "binary", "year"}


UNIT_WORDS = re.compile(r"\b(schools?|districts?|countries|country|firms?|companies|company|hospitals?|clinics?|"
                        r"counties|county|states?|cities|city|regions?|villages?|municipalit\w*|plants?|classes|"
                        r"classrooms?|establishments?|units?|sites?|markets?|provinces?)\b", re.I)
N_PCT_LABEL = re.compile(r"\b(n|no\.?|number|count|freq\.?)\s*\(\s*(weighted\s*)?%\s*\)|\(\s*n\s*,?\s*(weighted\s*)?%\s*\)|"
                         r"n\s*/\s*%", re.I)
DESIGN_WORDS = re.compile(r"survey design|sampling design|complex (survey|sampl\w*)|design[- ]based|design[- ]corrected|"
                          r"population estimates?|adjusted for the (complex )?(survey|sampling|sample) design|post-?stratif|"
                          r"(?<!not )representative of (the )?(\w+ ){0,3}(population|adults|residents|households|children|people)|"
                          r"population[- ]representative|sampling probabilit|selection probabilit|probabilit\w* of selection|"
                          r"\bsvy\w*|surveyfreq|surveymeans|\boversampl\w*|calibrated to", re.I)
# Weighting, never a bare "weight" ("height and weight were measured", "BMI = weight/height²"): "weighted",
# "weighting", "reweighted", or "weights" with a sampling word or a weighting verb.
WEIGHTING = re.compile(r"\b(re)?weighted\b(?!\s+(kappa|least squares|sum|average of|mean of the))|\bweighting\b|"
                       r"\b(survey|sampling|sample|design|person|household|population|replicate|calibrat\w*|final|"
                       r"probability|post-?stratif\w*|inverse[- ]probability|base|cross-?sectional|longitudinal|"
                       r"individual|respondent|analysis)\s+weights?\b|\bweights?\s+(were|was|are|is|have been|had been)\s+"
                       r"(applied|used)\b|\b(using|with|applying)\s+(the\s+)?(survey\s+)?weights\b|\bweights\s+"
                       r"(from|provided|supplied)\b", re.I)


USE_WEIGHTS = re.compile(r"\b(use|uses|used|using|apply|applies|applied|applying|account(s|ed)? for|incorporat\w*)\b"
                         r"[^.;]{0,40}?\bweights\b|\bwe weight\b|\bweight(ed|ing) (the )?(estimates?|percentages?|data|"
                         r"sample)\b|\b(survey|sampling|sample|analysis|person|household|final|interview|examination|mec|"
                         r"design|probability)\s+weight variable\b|\bwt[a-z]{2,}[0-9a-z]*\b|^\s*weights?\s*:|[.;]\s*weights?\s*:",
                         re.I)
# Physical weight around a weighting-looking word: "body weights over 150 kg", "with birth weights below 500 g".
PHYSICAL = re.compile(r"(body|birth|infant|newborn|baby|maternal|fetal|foetal|gestational)\s+weights?\b|"
                      r"\bweights?\s+(over|below|under|above|of|between|from|at|<|>|≥|≤)\s*[\d<>≥≤]|"
                      r"\bweights?\s+(data|recorded|measured|missing|were (missing|measured|recorded))\b|"
                      r"\bweights?\s+(below|above|under|over)\s+the\b|\bweights?\s*:\s*(\w+\s+){0,4}(kg|kilo\w*|g\b|grams?|lbs?|"
                      r"pounds|mean|measured)|\bweights?\s+(in|and)\s+(kg|kilo\w*|grams?|pounds|lbs?|heights?)|"
                      r"(dumbbell|free|ankle|hand|wrist|self-reported|reported|measured|pre-pregnancy|pregnancy|delivery|"
                      r"admission|discharge|baseline|target|ideal)\s+weights?\b", re.I)


def _weighted(text: str) -> bool:
    """Figures that are weighted: survey or sampling weights, weights applied to the estimates, or survey-design
    wording; never a bare "weight", and never physical weight ("body weights over 150 kg", "birth weight")."""
    for m in DESIGN_WORDS.finditer(text):
        before = text[max(0, text.rfind(".", 0, m.start()) + 1):m.start()]
        if not re.search(r"(?i)\b(no|not|never|without)\b", before):  # "The sample is not population-representative"
            return True
    for rx in (WEIGHTING, USE_WEIGHTS):
        for m in rx.finditer(text):
            if re.search(r"(?i)\breweight", m.group(0)):
                return True  # "Reweighted to the census"
            if re.search(r"(?i)weighted|weighting", m.group(0)):
                start = max(text.rfind(".", 0, m.start()), text.rfind(";", 0, m.start())) + 1
                end = min([x for x in (text.find(".", m.end()), text.find(";", m.end())) if x != -1] or [len(text)])
                sentence = text[start:end]
                # "Percentages are weighted", "weighted estimates": about the figures (not "weighted blankets")
                about = re.search(r"(?i)percent|%|proportion|prevalence|estimat|figures|statistic|sample|data|results|"
                                  r"analys|means?\b|totals?|numbers|counts|frequenc|distribution|survey|population|"
                                  r"nationally|representative|characteristics|probabilit|treatment", sentence) \
                    or len(sentence.split()) <= 2  # "Weighted."
                negated = re.search(r"(?i)\b(not|no|never|none)\b[^.;]{0,25}$", text[start:m.start()]) or \
                    text[max(0, m.start() - 2):m.start()].lower() == "un"
                if about and not negated:
                    return True
                continue
            around = text[max(0, m.start() - 25):m.end() + 30]
            before = text[max(0, text.rfind(".", 0, m.start()) + 1):m.start()]
            if not PHYSICAL.search(around) and not re.search(r"(?i)\b(no|not|never|none|without|did not)\b", before):
                return True
    return False


# Weighted figures (not "body weight" or "birth weight"); kept for the row-level "n (weighted %)".
WEIGHTED = re.compile(r"\bweighted\b|\bweighting\b|\b(survey|sampling|sample|design|population|probability|post-?"
                      r"stratification|inverse[- ]probability) weights?\b|\bweights? (were|are|was|is) (applied|used)\b|"
                      r"\busing (the )?weights\b|\bpopulation estimates?\b|\bsurvey design\b|\bcomplex (survey|sample)",
                      re.I)
ROW_PCT = re.compile(r"\brows?\s*(percent\w*|%|proportions?)|\bof the row total|\bacross (each|every|the) row|"
                     r"\beach row (sums|adds|totals)|\brows? (sum|add) (up )?to 100", re.I)
# Not a share of the N: rates, survival and other estimated percentages (for n/N (%) cells too).
RATE_WORDS = re.compile(r"\bper\s+[\d,]+|person[- ]?(years?|months?|time)|kaplan|meier|\bKM\b|cumulative incidence|"
                        r"\bincidence rate|\badjusted\s*(%|percent)|\(\s*adjusted|standardi[sz]ed\s*(%|percent|rate)|"
                        r"\bestimated\s*(%|percent)|\brate per\b", re.I)


# Anything that could make printed percentages other than count / N: weights of any kind, adjustment, modelling,
# estimation. Matched widely, because it only ever turns a flag into a note.
QUALIFIERS = re.compile(r"\bunweighted (counts|numbers|n\b|frequencies)|\b(age|sex|covariate|population|risk|multivariable)[- ](adjusted|standardi[sz]ed)\b|"
                        r"\b(percentages?|proportions?|prevalences?|rates?|estimates?|figures|shares?|numbers?)\s+(are|were|"
                        r"is|was)?\s*(adjusted|standardi[sz]ed|estimated|imputed|calibrated|modell?ed|raked|smoothed)\b|"
                        r"\badjusted (percentages?|proportions?|prevalences?|rates?|estimates?)\b|\b(raked?|raking|iptw|"
                        r"oversampl\w*|calibrated to|svy\w*|surveyfreq|nationally representative|post-?stratif\w*)\b|"
                        r"\b(valid|available)[- ]case|\bvalid percent|\bexclude[sd]? missing|multipl[ey][- ]imputed|"
                        r"\bimputations?\b|\bimputed\b|averaged over|rounded means|%\s+of\s+(?!(the\s+)?(patients|participants|"
                        r"respondents|people|persons|total|sample|cases|all|those|n\b|column|row|randomi[sz]ed|children|adults|"
                        r"subjects|individuals|households|students|group|cohort|population)\b)\w+", re.I)


# Sentences about other things (p-values, ratios): not about the percentages. (A sentence about the percentages that
# names a model, "Percentages were estimated from a multilevel model", still counts.)
NOT_ABOUT_PERCENTAGES = re.compile(r"\bp[- ]?values?\b|\bp\s*[<=]|hazard ratios?|odds ratios?", re.I)


def _qualifier(label: str, heading: str, title: str, note: str) -> str | None:
    """A sentence saying the percentages are weighted, adjusted, estimated, imputed, or of those who answered (so a
    percentage need not equal the printed count over the printed N), from the row's label, its heading, the caption or
    the note; returned whole, to be quoted. Physical weight, adjusted p-values or hazard ratios, sentences about other
    tables, and "of patients" do not count; "answered" wording only from the caption or note ("Responded, n/N (%)" is
    a count of responders), and not when negated ("there were no missing values")."""
    for where, text in (("label", label), ("heading", heading), ("title", title), ("note", note)):
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z(])", text or ""):
            if not sentence.strip() or NOT_ABOUT_PERCENTAGES.search(sentence):
                continue
            if re.search(r"(?i)\b(no|not|never|none|without)\b[^.;]*\b(imput|weight|adjust|missing|estimat|complete|model|"
                         r"standardi|answer|issue)", sentence) or re.fullmatch(r"(?i)\s*unweighted\W*", sentence) \
                    or re.search(r"(?i)complete data were available|no (data|values) were missing", sentence):
                continue  # "No values were imputed", "Missing values were not imputed": the opposite
            if _tables_named(sentence) and where == "note":
                continue  # "… are shown in Table 3": about another table
            if _weighted(sentence) or QUALIFIERS.search(sentence) or re.search(
                    r"(?i)\b(model|regression)[- ]?(adjusted|based|estimated|derived)|mixed[- ]effects|multilevel", sentence) or (
                    where in {"title", "note"} and (_answered_match(sentence) or re.search(
                        r"(?i)\banswering\b|\bwith (complete|available|non-missing) data\b|complete[- ]cases?\b", sentence))):
                return sentence.strip()
    return None


def _rate_said(label: str, heading: str, title: str, note: str) -> str | None:
    """Wording that a row's percentages are rates, survival or adjusted estimates, not count / N: in the row's label,
    its column heading, the caption, or a sentence of the note about the percentages."""
    for text in (label, heading, title):
        m = RATE_WORDS.search(text or "")
        if m:
            return m.group(0)
    for sentence in re.split(r"(?<=[.;])\s+", note or ""):
        if re.search(r"(?i)percent|%", sentence):
            m = RATE_WORDS.search(sentence) or re.search(r"(?i)kaplan|meier|cumulative incidence|adjusted|estimates?\b",
                                                          sentence)
            if m:
                return m.group(0)
    return None
# A row for one category of a variable: counted, not measured ("Age ≥ 65", "30–39 years", "Low income").
CATEGORY_ROW = re.compile(r"[≥≤<>]|\bor (older|more|less|younger|above|below|over|under)\b|\b(below|above|under|over|"
                          r"at least|less than|more than|fewer than|up to)\b|\d\s*[–-]\s*\d|:|\b(low|high|medium|middle|"
                          r"normal|abnormal|none|any|yes|no)\b|\bmedication|\buse\b|\bhistory\b", re.I)


def _binary_column(profile: dict | None, name: str | None) -> bool:
    c = _col(profile, name)
    return bool(c) and (c.get("kind") == "binary" or c.get("n_unique") == 2)


def _data_mean(profile: dict | None, name: str | None) -> float | None:
    return (_col(profile, name).get("stats") or {}).get("mean")


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower().replace("_", " "))
    return {w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words} - MATCH_STOP


def _exact_match(label: str, var: str, variables: list[dict]) -> bool:
    """The row is that column by name, not by one shared word: "Smoker (%)" is smoker; "Time employed (%)" is not
    employed. Words in parentheses (units, "%") and words such as "share" or "mean" are left out."""
    lt = _tokens(re.sub(r"\(.*?\)|\[.*?\]", " ", label))
    if not lt:
        return False
    names = [var] + [v.get("label") or "" for v in variables if v.get("name") == var]
    return any(lt == _tokens(n) for n in names if n)


def _difference_column(cols: list[str], ci: int, rows: list[dict], ns: dict) -> bool:
    """A column of differences or estimates, by its header or its shape (signed values and no N of its own)."""
    if NOT_A_GROUP.search(cols[ci] or "") or RATIO_ABBR.search(cols[ci] or ""):
        return True
    signed = any((r.get("values") or [{}] * (ci + 1))[ci].get("value") is not None
                 and (r.get("values") or [{}] * (ci + 1))[ci]["value"] < 0
                 for r in rows if r.get("kind") == "value" and len(r.get("values") or []) > ci)
    no_n = not any(ci < len(v) and v[ci][0] for v in ns.values())
    return signed and no_n


def _fewer_answering(k: int, pct: float, dp: int, n: int, slack: float = 0.5) -> int | None:
    """The largest N' below n for which k / N' is within ``slack`` units of the last printed digit of the percentage
    (0.5: it rounds to it; 1.5: one in the last digit): some of the N did not answer."""
    u = _unit(dp) * slack
    if pct - u <= 0:
        return None
    hi = math.floor(100 * k / (pct - u) - 1e-9)
    lo = math.ceil(100 * k / (pct + u) - 1e-9)
    cand = min(hi, n - 1)
    return cand if cand >= max(lo, k, 1) else None


def _share_with_fewer(value: float, decimals: int, n: int, scale: float) -> tuple[int, int] | None:
    """A count k out of the largest N' < n that gives the printed share: what missing answers could explain."""
    u = _unit(decimals) / 2
    for nn in range(n - 1, 0, -1):
        k = round(value * nn / scale)
        if 0 <= k <= nn and abs(scale * k / nn - value) <= u + 1e-9:
            return k, nn
    return None


def _quote(text: str, m: re.Match) -> str:
    """The sentence around a match: sentences end at ". " (or at the end), not at the point in "p<.01"."""
    starts = [x.end() for x in re.finditer(r"[.;!?](?=\s)", text[:m.start()])]
    start = starts[-1] if starts else 0
    after = re.search(r"[.;!?](?=\s|$)", text[m.end():])
    end = m.end() + after.start() if after else -1
    q = re.sub(r"(?i)^notes?\s*:\s*", "", text[start:end if end != -1 else len(text)].strip())
    return q if len(q) <= 200 else q[:197] + "…"


def _answered_match(text: str) -> re.Match | None:
    """Wording that some figures are of those who answered, not negated ("there were no missing data", "missing values
    were imputed", "no item non-response")."""
    for m in ANSWERED.finditer(text):
        before, after = text[max(0, m.start() - 30):m.start()], text[m.end():m.end() + 30]
        if re.search(r"(?i)\b(no|not|without|none|zero|nor)\b[^.;]*$", before) or \
                re.search(r"(?i)^[^.;]*\b(imputed|replaced|filled)\b", after):
            continue
        return m
    return None


def _answered_for(note: str, label: str, labels: list[str]) -> re.Match | None:
    """The note's "of those who answered" sentence, if it is about this row: it names the row, or names no row."""
    m = _answered_match(note)
    if not m:
        return None
    sentence = set(_tokens(_quote(note, m)))
    if sentence & _tokens(re.sub(r"\(.*?\)", " ", label)):
        return m
    others = set().union(*[_tokens(re.sub(r"\(.*?\)", " ", x)) for x in labels if x != label]) if labels else set()
    return None if sentence & others else m


def _short_quote(text: str, m: re.Match, width: int = 70) -> str:
    """The words around a match in text that has no sentences (headings): not the whole line."""
    a, b = max(0, m.start() - width), min(len(text), m.end() + width)
    return ("…" if a else "") + text[a:b].strip() + ("…" if b < len(text) else "")


def _test_wording(target: dict, document: dict | None, panel: str | None = None) -> str | None:
    """Where the paper says its tests are one-sided, adjusted or not normal-based: the note, caption, headings and
    the row's own panel name first, then any sentence of the paper. Returned as where: “words”. Another panel's
    name ("Panel B: Wild bootstrap") says nothing about this panel."""
    table = target.get("table") or {}
    heads = [h for h in list(table.get("header_lines") or []) + list(table.get("columns") or [])
             if not re.search(r"(?i)\bpanel\s+[A-Z0-9]\b", h or "")]
    places = [("the note", " ".join([target.get("note") or ""] + list(table.get("notes") or [])), True),
              ("the caption", target.get("title") or "", True),
              ("the table's headings", " ".join(heads), False),
              ("the panel heading", panel or "", False)]
    for where, text, sentences in places:
        m = OTHER_TESTS.search(text)
        if m:
            return f"{where}: “{_quote(text, m) if sentences else _short_quote(text, m)}”"
        m = _other_null(text) if sentences else None
        if m:
            return f"{where}: “{_quote(m.string, m)}”"
    me = _own_table_id(re.sub(r",\s*panel\s+\w+$", "", target.get("label") or "", flags=re.I))
    for sent in (document or {}).get("sentences", []):
        text = sent.get("text") or ""
        m = OTHER_TESTS.search(text) or (_other_null(text, body=True) if _names_table(text, me) else None)
        if m:
            return f"p. {sent.get('page')}: “{_quote(m.string, m)}”"
    return None


TABLE_ID = r"(?:[A-Z]{1,2}[.\-]?\s?)?\d+(?:\.\d+)?[A-Za-z]?\b|[IVXLC]{1,6}\b"
TABLE_REF = re.compile(r"\b(appendix\s+|supplementary\s+|online\s+|e)?(?i:tables?)\s+((?:" + TABLE_ID + r")(?:\s*(?:,|and|&|"
                       r"to|through|thru|–|-)\s*(?:" + TABLE_ID + r"))*)", re.I)


def _table_id(text: str) -> str:
    """"S2", "2A", "A2" (also "A.2"), "3.1", "II", compared without case."""
    return re.sub(r"(?<=[A-Z])[.\-\s]+", "", text.strip().upper())


def _own_table_id(base: str) -> str | None:
    """This table's identifier from its label: "Table S2" → S2, "eTable 2" → E2, "Appendix Table 2" → A2."""
    m = re.search(r"(?i)(appendix\s+|\be)?tables?\s+(" + TABLE_ID + r")\s*$", base or "")
    if not m:
        return None
    ident, pre = _table_id(m.group(2)), (m.group(1) or "").lower()
    if ident[:1].isdigit() and pre:
        ident = ("A" if pre.startswith("appendix") else "E") + ident
    return ident


# A table named only to compare with: "unlike Table 5", "compared with the estimates in Table 5", "relative to the
# results reported in Table 5", "differs from Table 5", "(versus Table 5)", "larger than those in Table 5", "rather than
# Table 5". The words between stop at a verb ("Coefficients that differ from zero are starred in Table 5" is about it).
CONTRAST_BEFORE = re.compile(
    r"(?i)(\b(unlike|compared\s+(with|to)|in\s+comparison\s+(with|to)|in\s+contrast\s+(with|to)|contrary\s+to|"
    r"as\s+opposed\s+to|relative\s+to|differ(s|ent|ing)?\s+from|versus|vs\.?)"
    r"(\s+(?!(tables?|are|is|were|was|be|been|being|reports?|shows?|presents?)\b)[\w'’-]+){0,6}"
    r"|\b(rather\s+than|instead\s+of)(\s+the)?"
    r"|\bthan(\s+(the\s+)?(those|ones?|estimates?|coefficients?|results?|values?|figures?))?"
    r"(\s+(reported|shown|presented|given))?\s+in(\s+the)?)\s*$")


def _names_table(text: str, me: str | None) -> bool:
    """The text names this table other than to contrast it ("Unlike Table 5, Table 6 reports standard errors" is not
    about Table 5)."""
    return bool(me) and any(me in ids and not CONTRAST_BEFORE.search(text[max(0, pos - 60):pos])
                            for pos, ids in _tables_named(text))


def _clauses_about(text: str, me: str | None) -> str:
    """A sentence that names this table and others: only its clauses that name this table (not to contrast it).
    "While Table 5 reports t-statistics, Table 6 reports standard errors in parentheses" says nothing about Table 5's
    brackets. Clauses that name no table are left out too, since which table they describe is unclear."""
    named = {i for _, ids in _tables_named(text) for i in ids}
    if not me or named <= {me}:
        return text
    parts = re.split(r"(?i)\s*(?:[,;:]|\bwhile\b|\bwhereas\b|\bbut\b|\band\s+(?=its\b|it\b|those\b|they\b))\s*", text)
    return ". ".join(p for p in parts if p and _names_table(p, me)) + "."


def _tables_named(text: str) -> list[tuple[int, set[str]]]:
    """Where text names tables, and which: "Tables 1 and 2" → {"1", "2"}; "Tables 1–3" → {"1", "2", "3"};
    "Table S2" → {"S2"}; "Table 2.1" → {"2.1"} (not 2)."""
    out = []
    for m in TABLE_REF.finditer(text):
        ids = {_table_id(x) for x in re.findall(TABLE_ID, m.group(2))}
        # ranges: "Tables 2–4", "Tables 2 through 4", "Tables S1–S3", "A1 to A4"
        for rng in re.finditer(r"\b([A-Z]{0,2})(\d+)\s*(?:to|through|thru|–|-)\s*\1?(\d+)\b", m.group(2)):
            a, b = int(rng.group(2)), int(rng.group(3))
            if 0 < b - a < 20:
                ids |= {f"{rng.group(1).upper()}{k}" for k in range(a, b + 1)}
        prefix = (m.group(1) or "").lower()
        if prefix.startswith("appendix") or prefix == "e":
            # "Appendix Table 2" is A2 (or E2), not the main Table 2
            ids = {(("A" if prefix.startswith("appendix") else "E") + x) if x[:1].isdigit() else x for x in ids}
        out.append((m.start(), ids))
    return out


def _ratios_said(document: dict | None, base: str) -> bool:
    """The paper says this table reports odds (or hazard, rate) ratios: in a sentence naming it ("Tables 1 and 2
    report odds ratios"), or in the sentence right after one ("Table 2 presents the logistic results. All
    coefficients are odds ratios."). The whole identifier is compared ("Table S2", "2A", "3.1", "II"; "Table 2.1" is
    not Table 2). A ratio named in a clause about another table ("odds ratios are in Appendix Table A3") does not
    count."""
    me = _own_table_id(base)
    if not me:
        return False
    sents = [x.get("text") or "" for x in (document or {}).get("sentences", [])]
    prev_mine = False
    for text in sents:
        named = _tables_named(text)
        mine = any(me in ids for _, ids in named)
        if RATIOS.search(text):
            clause = next((c for c in re.split(r"[;:]|,\s*(?:and|while|whereas|but)\b", text) if RATIOS.search(c)), text)
            in_clause = _tables_named(clause)
            if in_clause:
                if any(me in ids for _, ids in in_clause):
                    return True
            elif mine or (not named and prev_mine):
                return True
        prev_mine = mine
    return False


def _sums_to_100(cells_raw: list[str], skip_cols: set[int]) -> bool:
    """Row percentages, shown by the numbers: each percentage is its count out of the row's total count ("195 (3.8)
    | 4952 (96.2)"), so they add up to 100. Two groups whose shares merely add up to about 100 (48.5% and 52.2%) are
    column percentages and stay checked."""
    pairs: list[tuple[int, float, int]] = []
    vals = [x.strip() for x in cells_raw]
    for i, x in enumerate(vals):
        if i in skip_cols:
            continue
        m = N_PCT_CELL.match(x)
        if m:
            p = m.group(2).replace(",", ".").replace("·", ".")
            pairs.append((int(re.sub(r"\D", "", m.group(1))), float(p), len(p.split(".")[1]) if "." in p else 0))
        elif i + 1 < len(vals) and (THOUSANDS.match(x) or re.fullmatch(r"\d+", x)) \
                and re.fullmatch(r"\(\s*\d+(?:[.,]\d+)?\s*%?\s*\)", vals[i + 1]):
            p = re.sub(r"[^\d.,]", "", vals[i + 1]).replace(",", ".")
            pairs.append((int(re.sub(r"\D", "", x)), float(p), len(p.split(".")[1]) if "." in p else 0))
    total = sum(k for k, _, _ in pairs)
    return len(pairs) >= 2 and total > 0 and all(abs(100 * k / total - p) <= 1.5 * _unit(d) + 1e-9 for k, p, d in pairs)


def _note_says_mean(note: str, label: str) -> bool:
    """The note names this row among those printed as mean (SD) / median: "age and blood pressure are mean (SD)"."""
    words = _tokens(re.sub(r"\(.*?\)|,.*$", " ", label))
    if not words:
        return False
    for sentence in re.split(r"(?<=[.;])\s+", note):
        if re.search(r"(?i)\bmeans?\b|\bmedians?\b|\bsd\b|±|standard deviation|\biqr\b", sentence) \
                and words & _tokens(sentence):
            return True
    return False


def _said_of_brackets(note: str, bracketed: bool = False) -> tuple[set[str], set[str]]:
    """What the text says the numbers under the coefficients are: (said of the table's own kind of bracket, said of
    "below the estimates"). Every statistic named before a container in its clause counts ("Standard errors are
    clustered by firm and t-statistics are reported in parentheses" names both), and one named right after it
    ("… the numbers in parentheses are t-statistics"); a negated one ("not standard errors") does not."""
    found: set[str] = set()
    below: set[str] = set()
    for sentence in _note_sentences(note):
        stats = sorted((m.start(), m.end(), name) for name, rx in STAT_NAMES for m in rx.finditer(sentence))
        conts = []
        for m in CONTAINERS.finditer(sentence):
            word = m.group(0).lower()
            mine = word.startswith("bracket") if bracketed else word.startswith("parenthes")
            conts.append((m.start(), m.end(), mine or not word.startswith(("parenthes", "bracket")),
                          not word.startswith(("parenthes", "bracket"))))
        for i, (cs, ce, ours, is_below) in enumerate(conts):
            if not ours:
                continue
            into = below if is_below else found
            prev_end = conts[i - 1][1] if i else 0
            next_start = conts[i + 1][0] if i + 1 < len(conts) else len(sentence)
            negated = {st for st in stats if re.search(r"(?i)\b(not|rather\s+than|instead\s+of)\s+(the\s+)?$",
                                                         sentence[max(0, st[0] - 16):st[0]])}
            before = [st for st in stats if prev_end <= st[0] and st[1] <= cs and st not in negated]
            after = [st for st in stats if ce <= st[0] and st[1] <= next_start and st not in negated]
            into |= {st[2] for st in before}
            if after and (not before or re.fullmatch(r"(?i)\s*(are|is|:|contain|contains|show|shows|give|gives)\s*(the\s+)?"
                                                     r"(\w+\s+)?", sentence[ce:after[0][0]])):
                into.add(after[0][2])  # "… in parentheses are t-statistics" (not "… are based on standard errors")
    return found, below


def _parentheses_hold(note: str, bracketed: bool = False) -> str | None:
    """One answer, for callers that need one: "standard errors" when only they are named, else another statistic."""
    found, below = _said_of_brackets(note, bracketed)
    said = found or below
    if not said:
        return None
    return "standard errors" if said == {"standard errors"} else sorted(said - {"standard errors"})[0]


# Statistic names (not outcomes: "BMI z-score", "T-score", "z-scores of earnings", a "t-test sample")
T_NAMES = re.compile(r"\bt[- ]?(stat\w*|values?|ratios?)\b|\|t\||student'?s t\b", re.I)
Z_NAMES = re.compile(r"\bz[- ]?(stat\w*|values?)\b|\|z\|", re.I)
SE_NAMES = re.compile(r"standard errors?|std\.? ?err\w*|\bs\.e\.", re.I)
P_NAMES = re.compile(r"\bp[- ]?values?\b|probability values?", re.I)
# "Coef. (t)", "b (t)", "ME (z)", "Probit (z)", "OLS (t)": a bare t or z in brackets after an estimate or model word
# (a bare "(z)" anywhere; "(t)" not after a variable, "log wage (t)" being a time)
COEF_T = re.compile(r"(?i)(?<!panel )(?<!column )\b(coef\w*|estimates?|est|b|β|beta|effects?|me|ame|dy/dx|marginal effects?|ols|iv|2sls|probit|"
                    r"logit|tobit|poisson|regressions?|results|models?|\(\d\))\.?\s*[(\[]\s*(t|z)\s*[)\]]")
BARE_Z = re.compile(r"[(\[]\s*z\s*[)\]]", re.I)
COEF_SE = re.compile(r"(?i)(?<!panel )(?<!column )\b(coef\w*|estimates?|est|b|β|beta|effects?|me)\.?\s*[(\[]\s*(robust\s+)?(se|s\.e\.)\s*[)\]]")
NEGATED_MENTION = re.compile(r"(?i)\b(not|rather than|instead of|no|without)\s+(the\s+)?$")
OMITTED_AFTER = re.compile(r"(?i)^\s*(are\s+|were\s+)?(available|omitted|not (shown|reported)|on request|in brackets)")


def _named_in_text(text: str, where: str, bracketed: bool = False) -> set[str]:
    """Statistics a caption, heading or note names for the numbers under the coefficients without a bracket statement:
    a caption or heading naming t or z statistics ("OLS estimates with t-statistics", "(t-statistics clustered by
    firm)", "(|t|)"), "Coef. (t)", "Probit (z)", "Estimate (SE)"; a parenthetical in a note that is only a statistic's
    name ("OLS coefficients (t statistics)"), or a note naming only t statistics. Not outcomes ("BMI z-score"),
    negated or set-aside mentions ("not t-statistics", "t-statistics available on request", "t-statistics in
    brackets" when the table uses parentheses), a method ("clustered standard errors"), or legend parentheticals."""
    out: set[str] = set()
    if not text:
        return out

    def mentions(rx: re.Pattern, t: str) -> bool:
        for m in rx.finditer(t):
            if NEGATED_MENTION.search(t[max(0, m.start() - 15):m.start()]) or OMITTED_AFTER.match(t[m.end():m.end() + 25]):
                continue
            return True
        return False
    m = COEF_T.search(text)
    if m:
        out.add("t statistics" if m.group(2).lower() == "t" else "z statistics")
    if BARE_Z.search(text) and where in {"caption", "headings"}:
        out.add("z statistics")
    if COEF_SE.search(text):
        out.add("standard errors")
    if where in {"caption", "headings"}:
        # "(standard errors, not t-statistics)", "(robust standard errors)": a caption's brackets that name them
        for mb in re.finditer(r"[(\[]([^()\[\]]{1,60})[)\]]", text):
            inner = mb.group(1)
            if re.search(r"(?i)\b(means?|averages?)\s*$", text[:mb.start()]):
                continue  # "Mean (S.E.)", "means (standard errors)": the standard errors of the means
            if re.match(r"(?i)\s*((robust|clustered|heteroskedasticity-robust|bootstrapped)\s+)*(standard errors?|"
                        r"std\.? ?errors?|s\.e\.)(\W|$)", inner) or re.fullmatch(r"\s*(robust|Robust)\s+SEs?\s*", inner):
                out.add("standard errors")
        if CONTAINERS.search(text):
            return out  # a caption that says what is in which bracket: read by the bracket statement instead
        for rx, name in ((T_NAMES, "t statistics"), (Z_NAMES, "z statistics")):
            if mentions(rx, text):
                out.add(name)
        if re.search(r"(?i)[(\[]\s*p[- ]?values?\s*[)\]]", text):
            out.add("p-values")
        return out
    for sentence in _note_sentences(text):
        legend = bool(re.search(r"p\s*[<>=≤]|\*", sentence))
        for inner in re.findall(r"[(\[]([^()\[\]]{1,40})[)\]]", sentence):
            inner = inner.strip().rstrip(".")
            if re.search(r"\d|[<>=]|\b(are|is|were|similar|of|in|below|from|for|not|rather|available|omitted)\b", inner, re.I):
                continue
            for rx, name in ((T_NAMES, "t statistics"), (Z_NAMES, "z statistics"), (P_NAMES, "p-values")):
                if rx.search(inner) and not (legend and name == "p-values") and "sided" not in inner.lower():
                    out.add(name)  # (in a legend, "(two-sided p-values)" describes the legend's levels)
        if legend:
            continue
        # A note sentence naming t or z statistics and no standard errors ("Absolute t-statistics.", "Robust
        # t-statistics clustered by firm."): what the numbers are. ("t-statistics based on robust standard errors"
        # names both.)
        if not CONTAINERS.search(sentence):
            for rx, name in ((T_NAMES, "t statistics"), (Z_NAMES, "z statistics")):
                if mentions(rx, sentence):
                    out.add(name)
                    if SE_NAMES.search(sentence):
                        out.add("standard errors")
        if re.search(r"(?i)\bnot\s+(the\s+)?standard errors?\b|do(es)? not contain standard errors?", sentence):
            out.add("not standard errors")
    return out


def _named_in_parens(text: str, bracketed: bool = False) -> str | None:  # kept for callers: a single answer
    said = _named_in_text(text, "caption", bracketed)
    return sorted(said)[0] if said else None


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def _skip_lines(why: dict) -> list[str]:
    """Specific reasons for rows that were not checked, one line per reason."""
    text = {
        "rate": ("{n} row{s} {is_are} a rate, change, ratio or other percentage that is not a share of people, so {it_they} "
                 "{was_were} not checked as {a}share{s}."),
        "unit": ("{n} row{s} of percentages in a table whose N counts units (schools, countries, firms …): such percentages "
                 "are usually averages or rates of each unit's own figures, so {it_they} {was_were} not checked within "
                 "0–100 or against N."),
        "units": "{n} mean{s} printed in other units than the data (thousands, logs, per capita …) {was_were} not checked "
                 "for whole numbers.",
        "sd": ("{n} percentage row{s} printed with a standard deviation (a mean of a measurement, not a share) {was_were} "
               "not checked against N."),
        "weighted": "{n} row{s} of weighted percentages {was_were} not checked against N.",
        "pct_minmax": ("{n} row{s} whose mean is in percent while the minimum and maximum are proportions {was_were} not "
                       "checked (the statistics are in different units)."),
        "not_integer": ("{n} mean{s} of {a}column{s} that {is_are} not whole numbers in the data {was_were} not checked "
                        "(GRIM applies to whole numbers only)."),
        "no_column": "{n} mean{s} could not be matched to a column of the data, so {it_they} {was_were} not checked.",
        "mean_sd": ("{n} row{s} under an “n (%)” heading or note read{verb2} as measurements (a mean or median with its "
                    "spread, or a cell over 100%), so {it_they} {was_were} not checked as counts."),
        "mean_with_sd": ("{n} row{s} of means with their standard deviation {was_were} not checked: GRIM needs the mean of "
                         "a column of whole numbers in the attached data."),
        "row_pct": ("{n} row{s} of row percentages (each row adds up to 100%) {was_were} not checked against the column "
                    "N."),
        "unplaced": ("{n} row{s} print{verb} n/N (%) cells that could not be lined up with their columns (they were read "
                     "into the row's label), so {it_they} {was_were} not checked; see the page."),
        "fractional": ("{n} row{s} print{verb} fractional counts (“10.5/200”: weighted counts, not whole people), so "
                       "{it_they} {was_were} not checked as n/N."),
        "zero_n": "{n} row{s} print{verb} an N of 0, so {it_they} {was_were} not checked.",
        "count_gt_n": ("{n} row{s} print{verb} a count larger than its N (perhaps the cells are of another kind), so "
                       "{it_they} {was_were} not checked as n (%)."),
        "nothing": ("{n} row{s} had nothing these checks apply to: not a share marked “%” or “share”, an n (%) cell, or a "
                    "mean."),
    }
    out = []
    for key, n in why.items():
        if n and key in text:
            out.append(text[key].format(n=n, s="" if n == 1 else "s", is_are=_plural(n, "is", "are"),
                                        it_they=_plural(n, "it", "they"), was_were=_plural(n, "was", "were"),
                                        verb=_plural(n, "s", ""), verb2=_plural(n, "s", ""),
                                        a=_plural(n, "a ", "")))
    return out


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
    # Weighted figures, said in the note, the caption or the headings ("Weighted sample characteristics", "weighted %").
    context = " ".join([note, target.get("title") or ""] + list(cols) + list(table.get("header_lines") or []))
    weighted = _weighted(context)
    row_pct = bool(ROW_PCT.search(context))
    labels = [r.get("label", "") for r in rows if r.get("kind") == "value"]
    # Columns headed "n %" or "n (%)": each row prints a count and its percentage, unless it is a mean.
    header_n_pct = any(re.search(r"\b(n|no\.?)\s*[(,/]?\s*%|\b(n|no\.?)\s*\(\s*(row|col(umn)?)?\s*%\s*\)", c or "", re.I)
                       for c in cols) or bool(re.search(r"\bn\s*\(\s*%\s*\)", note, re.I))  # (a note "Data are n (%)")
    unit_n = {ri: any(UNIT_WORDS.search(src) for _, src in v) for ri, v in ns.items()}
    ran: set[str] = set()
    why: dict[str, int] = {}
    diff_cols = {ci for ci in range(len(cols)) if _difference_column(cols, ci, rows, ns)}

    def skip(reason: str) -> None:
        why[reason] = why.get(reason, 0) + 1

    for ri, r in enumerate(rows):
        label = r.get("label", "")
        if r.get("kind") != "value" or _is_n_row(label):
            continue
        full = f"{r['group']} {label}" if r.get("group") else label
        if re.search(r"\d\s*/\s*\d[\d,]*\s*\(\s*\d", label):
            skip("unplaced")  # "Smoker, n/N (%) 30/190 (15.8) 27/180": cells the parser could not line up
            continue
        row_weighted = weighted or bool(re.search(r"(?i)\bweighted\b", label))
        cells_raw = [str(c.get("raw") or "") for c in r.get("values") or []]
        slash = [i for i, x in enumerate(cells_raw) if N_SLASH_CELL.match(x)]
        slash_rows_seen = bool(slash)
        if slash and row_weighted:
            skip("weighted")  # weighted percentages beside unweighted counts: not k / N
            continue
        if slash and any(_rate_said(full, cols[i] if i < len(cols) else "", target.get("title") or "", note) for i in slash):
            skip("rate")  # "n/N (rate per 100 person-years)", Kaplan–Meier or adjusted percentages: not k / N
            continue
        if slash:  # "12/40 (30.0)": each cell prints its own N, so the check is exact
            for ci in slash:
                if ci >= len(cols) or ci in diff_cols:
                    continue
                m2 = N_SLASH_CELL.match(cells_raw[ci])
                a_raw, b_raw = m2.group(1).strip(), m2.group(2).strip()
                k, nn = int(re.sub(r"\D", "", a_raw)), int(re.sub(r"\D", "", b_raw))
                fractional = any(re.fullmatch(r"\d+[.,]\d{1,2}", x) for x in (a_raw, b_raw)) or (
                    re.fullmatch(r"\d+[.,]\d{3}", a_raw) and k > nn and float(a_raw.replace(",", ".")) <= nn)
                if fractional:
                    skip("fractional")  # "10.5/200", "10.125/200": weighted counts, not whole people
                    continue
                pct_raw = m2.group(3).replace(",", ".").replace("·", ".")
                dp = len(pct_raw.split(".")[1]) if "." in pct_raw else 0
                if nn == 0:
                    skip("zero_n")
                    continue
                if k > nn:
                    skip("count_gt_n")
                    continue
                out["n_checked"] += 1
                ran.add("n/N (%) cells")
                gap = abs(100 * k / nn - float(pct_raw))
                if gap > _unit(dp) / 2 + 1e-9:
                    near = gap <= 1.5 * _unit(dp)
                    qual = _qualifier(full, cols[ci], target.get("title") or "", note)  # anywhere about the table
                    # Always a note: an n/N percentage can be weighted, imputed or of those who answered too, said in
                    # wording no list covers.
                    out["flags"].append(_flag(
                        "grim", "note", ri, ci, label, cols[ci], cells_raw[ci],
                        f"{k}/{nn} is {100 * k / nn:.{dp + 2}f}%, not the printed {pct_raw}%"
                        + (" (one in the last digit: perhaps another rounding rule)." if near else
                           f". The table says “{qual}”: if the percentages are weighted, adjusted, estimated or of "
                           "those who answered, they need not equal the count over N." if qual else
                           ": unless the percentages are weighted, imputed or of those who answered, it is a typo or a "
                           "different count."),
                        f"{k} / {nn} × 100 = {100 * k / nn:.{dp + 3}f}"))
            continue
        own_n_pct = bool(N_PCT_LABEL.search(label))  # the row's own label says n (%)
        # (the note's "n (%)" covers a "(%)" row only when the note names no means: "n (%) or mean (SD)" is mixed)
        label_n_pct = own_n_pct or bool(re.search(r"\bn\s*\(\s*%\s*\)", note, re.I) and PCT_LABEL.search(label)
                                        and not MEAN_WORDS.search(note))
        # A column headed "n (%)" covers the rows of counts, not the measurements printed under it as mean (SD).
        header_only = header_n_pct and not label_n_pct
        if header_only and (EXPLICIT_MEAN.search(label) or NOT_MEAN.search(label) or "±" in label):
            skip("mean_with_sd" if EXPLICIT_MEAN.search(label) else "nothing")
            continue
        def measured_cell(i: int) -> bool:
            """A mean (SD): "54.2 (12.1)" in one cell, or "54.2 | (12.1)" across two; not the percentage half of a
            count pair ("195 | 94.2") and not a count with European thousands ("1.044 (52.2)")."""
            x = cells_raw[i].strip()
            if "±" in x:
                return True
            first = x.split("(")[0].strip()
            if not re.fullmatch(r"\d+\.\d+", first) or THOUSANDS.match(first):
                return False
            prev = cells_raw[i - 1].strip() if i > 0 else ""
            if re.fullmatch(r"\d[\d,.' ]*", prev) and (THOUSANDS.match(prev) or prev.isdigit()):
                return False  # the % column of "195 | 94.2"
            nxt = cells_raw[i + 1].strip() if i + 1 < len(cells_raw) else ""
            return "(" in x or nxt.startswith("(")
        def over_100(i: int) -> bool:  # a "count (x)" pair whose x is over 100: a mean (SD) under an n (%) heading
            m_ = N_PCT_CELL.match(cells_raw[i])
            if m_:
                return float(m_.group(2).replace(",", ".").replace("·", ".")) > 100
            nxt_ = cells_raw[i + 1].strip() if i + 1 < len(cells_raw) else ""
            return bool(re.fullmatch(r"\d+", cells_raw[i].strip()) and re.fullmatch(r"\(\s*\d+(\.\d+)?\s*\)", nxt_)
                        and float(nxt_.strip("() ")) > 100)
        if header_only and (_note_says_mean(note, label) or any(measured_cell(i) or over_100(i) for i in range(len(cells_raw)))
                            or (MEANISH.search(label) and not CATEGORY_ROW.search(
                                " ".join([label] + [x for x in cells_raw if x and not re.match(r"\s*[\d(]", x)])))):
            skip("mean_sd")
            continue
        n_pct_row = label_n_pct or header_only
        if n_pct_row and row_pct:
            skip("row_pct")  # said: the percentages of the row add up to 100
            continue
        row_sums_100 = n_pct_row and _sums_to_100(cells_raw, diff_cols)  # shown by the numbers: used on a mismatch
        # A row labelled "n (%)" checks its n (%) pairs only; other cells in it are not shares.
        plain_share = (bool(PCT_LABEL.search(label)) or bool(PROP_LABEL.search(label))) and not label_n_pct
        marked = plain_share or n_pct_row
        if marked and NOT_A_SHARE.search(full):
            skip("rate")
            continue
        share = marked
        if share and unit_n.get(ri) and not n_pct_row:
            skip("unit")
            continue
        answered = _answered_for(note, label, labels)
        var = _variable_for_row(full, variables, data_cols) if data_cols else None
        exact = var is not None and _exact_match(full, var, variables)
        missing = _col(profile, var).get("n_missing") if var else None
        mean_var = None
        if not share:
            if EXPLICIT_MEAN.search(label) and not NOT_MEAN.search(label):
                if OTHER_UNITS.search(re.sub(r"(?i)\b(mean|average)\b", "", full)):
                    skip("units")
                    continue
                if profile is None:
                    continue  # said once below: no data attached
                if not var:
                    skip("no_column")
                    continue
                if not _integer_column(profile, var):
                    skip("not_integer")
                    continue
                mean_var = var
            else:
                skip("nothing")
                continue
        proportions = share and not n_pct_row and all((c.get("value") is None or 0 <= c["value"] <= 1)
                                                      for c in r.get("values") or [])
        cells = r.get("values") or []
        row_reason: str | None = None
        row_checks = 0
        for ci, cell in enumerate(cells):
            if ci >= len(cols) or ci in diff_cols:
                continue
            v, d, raw = cell.get("value"), cell.get("decimals") or 0, str(cell.get("raw") or "")
            n, n_src = (ns.get(ri) or [(None, "")] * len(cols))[ci] if ci < len(ns.get(ri) or []) else (None, "")
            col = cols[ci]
            nxt = cells[ci + 1] if ci + 1 < len(cells) else {}
            prev = cells[ci - 1] if ci > 0 else {}
            # n and its % in one cell "140 (77.8)", or in two columns "97 | (48.5)" / "97 | 48.5"
            prev_raw, nxt_raw = str(prev.get("raw") or "").strip(), str(nxt.get("raw") or "").strip()
            if n_pct_row and ci > 0 and ci - 1 not in diff_cols and not prev_raw.startswith("(") \
                    and _count(prev) is not None and (prev.get("_paired") or raw.startswith("(")
                                                       or (v is not None and v <= 100 and _count(prev) > v)):
                continue  # the percentage half of a pair, checked with its n
            m = N_PCT_CELL.match(raw) if n_pct_row else None
            k_cell = _count(cell) if n_pct_row and not raw.startswith(("(", "[")) else None
            if not m and n_pct_row and k_cell is not None and nxt.get("value") is not None and (
                    nxt_raw.startswith("(") or (0 <= nxt["value"] <= 100 and nxt["value"] <= k_cell * 100)):
                m = N_PCT_CELL.match(f"{k_cell} ({str(nxt['raw']).strip('()%')})")
                cell["_paired"] = True
                if n is None and ci + 1 < len(ns.get(ri) or []):
                    n, n_src = ns[ri][ci + 1]
            if m:
                k = int(re.sub(r"\D", "", m.group(1)))
                pct_raw = m.group(2).replace(",", ".").replace("·", ".")
                pct = float(pct_raw)
                dp = len(pct_raw.split(".")[1]) if "." in pct_raw else 0
                if pct > 100 + _unit(dp) / 2:
                    if n and k > n:
                        row_reason = "count_gt_n"  # "350 (180)" under an n (%) heading: not a count and its share
                        continue
                    if not own_n_pct:
                        row_reason = "mean_sd"  # only a heading or note says n (%): a measurement, "185 (120)"
                        continue
                    out["n_checked"] += 1
                    row_checks += 1
                    sure = True  # the row itself says n (%): no count and N can give over 100%
                    out["flags"].append(_flag(
                        "percent", "flag" if sure else "note", ri, ci, label, col, raw,
                        f"A percentage of {pct_raw}% is above 100%: no count and N can give it."
                        + ("" if sure else " Found only because the column heading says “n (%)”: if this row is a "
                                           "measurement printed as mean (SD), the check does not apply.")))
                    continue
                if row_weighted:
                    row_reason = "weighted"
                    continue
                if not n:
                    continue
                if k > n:
                    row_reason = "count_gt_n"
                    continue
                out["n_checked"] += 1
                row_checks += 1
                ran.add("n (%) cells against n / N")
                gap = abs(100 * k / n - pct)
                if gap > _unit(dp) / 2 + 1e-9:
                    if row_sums_100:
                        out["n_checked"] -= 1
                        row_checks -= 1
                        row_reason = "row_pct"  # each percentage is its count out of the row's total
                        continue
                    near = gap <= 1.5 * _unit(dp)
                    confirmed = exact and _binary_column(profile, var) and missing == 0
                    # A smaller denominator can explain a higher percentage: people who did not answer, or a subgroup
                    # of the N ("pregnant", as a share of women) even when the data has no missing values.
                    fewer = _fewer_answering(k, pct, dp, n) if pct > 100 * k / n else None
                    fewer_near = (None if fewer or pct <= 100 * k / n else _fewer_answering(k, pct, dp, n, 1.5))
                    text = f"{k} out of N = {n:,} (from {n_src}) is {100 * k / n:.{dp + 2}f}%, not the printed {pct_raw}%"
                    if near:
                        text += " (one in the last digit: perhaps another rounding rule)."
                    elif fewer or fewer_near:
                        nn = fewer or fewer_near
                        text += (f". It is {k} out of {nn:,} ({100 * k / nn:.{dp + 2}f}%"
                                 + ("" if fewer else ", within one in the last digit") + "): the printed percentage fits "
                                 + (f"a subgroup of {nn:,} of the {n:,} (for example a share among women or among the "
                                    "employed), since the data shows no missing values." if confirmed else
                                    f"if {n - nn:,} of the {n:,} did not answer (missing values), or a subgroup of "
                                    f"{nn:,}."))
                    elif answered:
                        text += f". The note says some figures are of those who answered: “{_quote(note, answered)}”."
                    elif missing:
                        text += f". {var} has {missing:,} missing values in the data, so this row's N may be smaller."
                    elif confirmed:
                        text += (f". {var} is a yes/no column with no missing values in the data, and no smaller "
                                 "group of the N gives this percentage: unless the percentages are weighted or "
                                 "adjusted, a typo or a different count.")
                    else:
                        text += ". Possible explanations: a different N for this row, weights, or a typo."
                    if header_only:
                        text += (" Found only because the column heading says “n (%)”: if this row is a measurement "
                                 "printed as mean (SD), the check does not apply.")
                    # Always a note: which N a percentage is of (a subgroup, those who answered, a weighted total)
                    # cannot be confirmed from the table, or even from the data.
                    out["flags"].append(_flag("grim", "note", ri, ci, label, col, raw, text,
                                              f"{k} / {n} × 100 = {100 * k / n:.{dp + 3}f}"))
                continue
            if v is None or raw.lstrip().startswith(("(", "[")):
                continue  # a standard deviation, interval or statistic printed beside the value
            if share and not plain_share:
                continue  # a cell of an n (%) row that is not an n (%) pair: nothing to check
            if share:
                if str(nxt.get("raw") or "").lstrip().startswith(("(", "[")) and ci + 1 not in diff_cols:
                    row_reason = "sd"
                    continue
                out["n_checked"] += 1
                row_checks += 1
                ran.add("shares within 0–100")
                top = 1.0 if proportions else 100.0
                if v < 0:
                    out["flags"].append(_flag("percent", "note", ri, ci, label, col, raw,
                                              f"A share cannot be negative ({raw}). If this row is a rate, balance or "
                                              "change rather than a share of people, the check does not apply."))
                    continue
                if v > top:
                    out["flags"].append(_flag("percent", "note", ri, ci, label, col, raw,
                                              f"A share of {raw}{'' if proportions else '%'} is above "
                                              f"{'1' if proportions else '100%'}: impossible for a share of people. If "
                                              "this row is a percentage of something else (of a reference value, a "
                                              "coverage or a ratio), the check does not apply."))
                    continue
                if n and not row_weighted:
                    scale = 1.0 if proportions else 100.0
                    ok = grim_possible(float(v), d, n, scale)
                    if ok is not None:
                        ran.add("shares against the row's N (GRIM)")
                        if not ok:
                            # A flag only when the data shows the yes/no column behind the row, by name, with no
                            # missing values, and nothing says the share is of those who answered.
                            fewer = _share_with_fewer(float(v), d, n, scale)
                            # (a subgroup of the N, "among women", can explain it even with no missing values)
                            sure = False  # (a share's N cannot be confirmed: a subgroup, weights) always a note
                            confirmed = exact and _binary_column(profile, var) and missing == 0 and not answered \
                                and not fewer
                            shown = f"{raw}{'' if proportions else '%'}"
                            if confirmed:
                                text = (f"No count out of N = {n:,} (from {n_src}) gives {shown} once rounded to {d} "
                                        f"decimal{'s' if d != 1 else ''}, and no smaller group does either; {var} is a "
                                        "yes/no column with no missing values in the data. Unless the figures are "
                                        "weighted or adjusted, a typo or a different count.")
                            else:
                                text = (f"No count out of N = {n:,} (from {n_src}) gives {shown} once rounded to {d} "
                                        f"decimal{'s' if d != 1 else ''}, if it is a share of all N.")
                                if fewer:
                                    text += (f" It fits {fewer[0]:,} out of {fewer[1]:,}, so it may be a share of "
                                             "those who answered, or of a subgroup of the N.")
                                if answered:
                                    text += f" The note says: “{_quote(note, answered)}”."
                                elif var and missing:
                                    text += f" {var} has {missing:,} missing values in the data."
                                elif var and not exact and _binary_column(profile, var):
                                    text += (f" The row was matched to {var} only by a shared word; if it is an "
                                             "average of each one's own percentage, this check does not apply.")
                                elif not var:
                                    text += (" If it is an average of each one's own percentage, this check does not "
                                             "apply.")
                            out["flags"].append(_flag(
                                "grim", "flag" if sure else "note", ri, ci, label, col, raw, text,
                                "Nearest possible values: " + _nearest_counts(float(v), d, n, scale)
                                + (f"; matched to the data's column {var}" if var else "")))
            elif mean_var and n and not row_weighted:
                dm = _data_mean(profile, mean_var)
                if dm and abs(float(v) - dm) > 0.5 * abs(dm) + 1:
                    row_reason = "units"  # printed in other units than the data (thousands, a log)
                    continue
                ok = grim_possible(float(v), d, n)
                if ok is not None:
                    out["n_checked"] += 1
                    row_checks += 1
                    ran.add("means of whole-number columns against the row's N (GRIM)")
                    if not ok:
                        out["flags"].append(_flag(  # a note: the mean's N (a subgroup, weights) cannot be confirmed
                            "grim", "note", ri, ci, label, col, raw,
                            f"No total of {n:,} whole numbers ({mean_var}, whole numbers in the data; N from {n_src}) "
                            f"has a mean of {raw} once rounded to {d} decimal{'s' if d != 1 else ''}. "
                            + (f"{mean_var} has {missing:,} missing values in the data, so this row's N may be smaller."
                               if missing else
                               f"The note says: “{_quote(note, answered)}”." if answered else
                               f"The row was matched to {mean_var} only by a shared word." if not exact else
                               f"Possible explanations: this row's N differs ({'a subgroup' if missing == 0 else 'missing values or a subgroup'}), weights, or a typo."),
                            "Nearest possible values: " + _nearest_counts(float(v), d, n, 1.0)))
        if row_reason and row_checks <= 0:
            skip(row_reason)
    for r in rows:
        for c in r.get("values") or []:
            c.pop("_paired", None)
    out["checks"] += sorted(ran)
    out["skipped"] += _skip_lines(why)
    if diff_cols:
        out["skipped"].append("Columns of differences, estimates, tests or totals were not checked as group statistics.")
    if weighted:
        out["skipped"].append("The table's note, caption or headings say the figures are weighted, so shares were not "
                              "checked against N.")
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
            vals = [c for c in r.get("values") or [] if c.get("value") is not None]
            if vals and _count(vals[0]):
                overall_n = _count(vals[0])
    variables = (walkthrough or {}).get("variables", [])
    data_cols = [c["name"] for c in (profile or {}).get("columns", [])]
    ran: set[str] = set()
    why: dict[str, int] = {}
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
            n = _count(cnt) or overall_n
            own_n = _count(cnt)  # the SD limit uses only the row's own N (another row's N could be larger)
            if lo and hi and mean and 0 <= lo["value"] and hi["value"] <= 1 < mean["value"] <= 100 \
                    and lo["value"] - 0.005 <= mean["value"] / 100 <= hi["value"] + 0.005:
                why["pct_minmax"] = why.get("pct_minmax", 0) + 1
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
                    factor = math.sqrt(own_n / (own_n - 1)) if own_n and own_n > 1 else math.sqrt(2)  # √2: any N
                    most = span / 2 * factor + _unit(sd["decimals"] or 0) / 2
                    if sd["value"] > most:
                        out["flags"].append(_flag(
                            "range", "flag", ri, si, label, cols[si], sd["raw"],
                            f"No data between {lo['raw']} and {hi['raw']} can have a standard deviation of {sd['raw']}"
                            + (f" (N = {own_n:,})." if own_n and own_n > 1 else " (for any N)."),
                            f"Largest possible: half the range × {'√(N/(N−1))' if own_n and own_n > 1 else '√2'} = "
                            f"{span:.4g}/2 × {factor:.4g} = {most:.4g}"))
                    elif not own_n and n and n > 1 and sd["value"] > span / 2 * math.sqrt(n / (n - 1)) + _unit(sd["decimals"] or 0) / 2:
                        # Impossible with the table's N, possible only if this row has very few observations: a note.
                        at_n = span / 2 * math.sqrt(n / (n - 1)) + _unit(sd["decimals"] or 0) / 2
                        out["flags"].append(_flag(
                            "range", "note", ri, si, label, cols[si], sd["raw"],
                            f"With N = {n:,} (the table's N), no data between {lo['raw']} and {hi['raw']} can have a "
                            f"standard deviation of {sd['raw']} (at most {at_n:.4g}); it is possible only if this row "
                            "has very few observations.",
                            f"Largest possible: half the range × √(N/(N−1)) = {span:.4g}/2 × {math.sqrt(n / (n - 1)):.4g}"))
            if mean and n and profile is not None:
                var = _variable_for_row(label.replace(":", " "), variables, data_cols) if data_cols else None
                if not var or not _integer_column(profile, var):
                    continue
                if OTHER_UNITS.search(label):
                    why["units"] = why.get("units", 0) + 1
                    continue
                dm = _data_mean(profile, var)
                if dm and abs(float(mean["value"]) - dm) > 0.5 * abs(dm) + 1:
                    why["units"] = why.get("units", 0) + 1
                    continue  # printed in other units than the data
                d = mean["decimals"] or 0
                ok = grim_possible(float(mean["value"]), d, n)
                if ok is not None:
                    out["n_checked"] += 1
                    ran.add("means of whole-number columns against N (GRIM)")
                    if not ok:
                        exact = _exact_match(label.replace(":", " "), var, variables)
                        missing = _col(profile, var).get("n_missing")
                        out["flags"].append(_flag(  # a note: the mean's N (a subgroup, weights) cannot be confirmed
                            "grim", "note", ri, mi, label, cols[mi], mean["raw"],
                            f"No total of {n:,} whole numbers ({var}, whole numbers in the data) has a mean of "
                            f"{mean['raw']} once rounded to {d} decimal{'s' if d != 1 else ''}. "
                            + (f"{var} has {missing:,} missing values in the data, so this row's N may be smaller."
                               if missing else
                               f"The row was matched to {var} only by a shared word." if not exact else
                               f"Possible explanations: this row's N differs ({'a subgroup' if missing == 0 else 'missing values or a subgroup'}), weights, or a typo."),
                            "Nearest possible values: " + _nearest_counts(float(mean["value"]), d, n, 1.0)))
    out["checks"] += sorted(ran)
    out["skipped"] += _skip_lines(why)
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
    bracketed = all(str((r.get("se") or [{}])[0].get("raw") or "").strip().startswith("[") for _, r in rows)
    # Under every starred estimate a number of at least 1.6 (the smallest |t| any star needs): t statistics.
    under = [float(((r.get("se") or [])[ci] or {}).get("value") or 0)
             for _, r in rows for ci, c in enumerate(r.get("values") or [])
             if (c.get("stars") or 0) > 0 and ci < len(r.get("se") or []) and ((r.get("se") or [])[ci] or {}).get("value")]
    looks_like_t = bool(under) and all(abs(x) >= 1.6 for x in under)
    base_id = re.sub(r",\s*panel\s+\w+$", "", target.get("label") or "", flags=re.I)
    me_ = _own_table_id(base_id)
    about = [_clauses_about(x.get("text") or "", me_) for x in (document or {}).get("sentences", [])
             if _names_table(x.get("text") or "", me_)]
    brk: set[str] = set()
    brk_where: dict[str, str] = {}
    below_brk: set[str] = set()
    other_brk: set[str] = set()
    sources = (("note", " ".join([note] + list(table.get("notes") or []))), ("caption", target.get("title") or ""),
               ("headings", " ".join(list(table.get("header_lines") or []) + list(table.get("columns") or []))),
               ("text", " ".join(about)))
    for where, text in sources:
        found, below = _said_of_brackets(text, bracketed)
        named = _named_in_text(text, where, bracketed) if where != "text" else set()
        for name in found | named:
            brk.add(name)
            brk_where.setdefault(name, where)
        below_brk |= below
        other_brk |= _said_of_brackets(text, not bracketed)[0]
    if not brk:
        brk = set(below_brk)  # "below the estimates", only when nothing is said of the brackets themselves
        for name in brk:
            brk_where.setdefault(name, "note")
    if not brk and other_brk == {"standard errors"}:
        brk = {"standard errors"}  # "Standard errors in parentheses" over bracketed cells: the only thing said
        brk_where.setdefault("standard errors", "note")
    if not brk and other_brk & {"t statistics", "z statistics"} and looks_like_t:
        brk = other_brk & {"t statistics", "z statistics"}  # said of the other kind of bracket; t-like numbers
        for name in brk:
            brk_where.setdefault(name, "note")
    if "not standard errors" in brk:
        brk.discard("not standard errors")
        brk.discard("standard errors")
        brk = brk or {"something other than standard errors"}
        for name in brk:
            brk_where.setdefault(name, "note")
    held = ("standard errors" if brk == {"standard errors"} else
            None if not brk else "ambiguous" if "standard errors" in brk else sorted(brk)[0])
    if held == "ambiguous":
        # Both named: if every star fits the numbers read as t statistics (and not as standard errors), they are.
        def fits_t() -> bool:
            any_cell = False
            for _, r_ in rows:
                for ci_, c_ in enumerate(r_.get("values") or []):
                    se_ = ((r_.get("se") or [])[ci_] or {}) if ci_ < len(r_.get("se") or []) else {}
                    if c_.get("value") is None or se_.get("value") is None:
                        continue
                    any_cell = True
                    p_t = _p_normal(abs(float(se_["value"])))
                    if (c_.get("stars") or 0) > (stars_for(p_t, legend_levels) or 0):
                        return False
            return any_cell
        legend_levels = significance_legend(document, [note] + list(table.get("notes") or []), target.get("page"),
                                            base_id)["levels"]
        if fits_t():
            out["skipped"].append("The table's text names both standard errors and t statistics for the numbers under "
                                  "the coefficients, and every star fits them read as t statistics, so stars were not "
                                  "checked against them as standard errors.")
            return
    if held and held not in {"standard errors", "ambiguous"}:
        where = brk_where.get(held, "note")
        out["skipped"].append(f"The {where if where != 'text' else 'paper'} {'say' if where == 'headings' else 'says'} the "
                              f"numbers under the coefficients are {held}, not standard errors, so stars were not "
                              "checked against them.")
        return
    panels = [r.get("panel") or "" for r in all_rows] + list(table.get("panels") or [])
    groups = [r.get("group") or "" for r in all_rows] + [r.get("label") or "" for r in all_rows if r.get("kind") != "value"]
    heads = " ".join(list(table.get("header_lines") or []) + list(table.get("columns") or []) + panels + groups)
    base = re.sub(r",\s*panel\s+\w+$", "", target.get("label") or "", flags=re.I)
    said = _ratios_said(document, base)
    if said or RATIOS.search(" ".join([note, target.get("title") or "", heads])) or re.search(r"\b(OR|HR|IRR|RR)\b", heads):
        out["skipped"].append("The table reports ratios (odds, hazard or rate ratios): they are tested against 1, and "
                              "the printed standard error may be of the ratio or of its logarithm, so stars were not "
                              "checked.")
        return
    coefs = [c.get("value") for _, r in rows if not re.search(r"(?i)\bmean\b|\baverage\b|\bbaseline\b", r.get("label", ""))
             for c in r.get("values") or [] if c.get("value") is not None]  # (the constant counts: negative = log-odds)
    me_id = _own_table_id(base)

    def about_other(sentence: str) -> bool:
        """A note sentence that puts results in another table ("Logistic results are in Table 3", "Table 3 reports …"),
        not one that compares with it ("as in Table 1")."""
        for pos, ids in _tables_named(sentence):
            if me_id in ids:
                return False
            before, after = sentence[max(0, pos - 30):pos].lower(), sentence[pos:pos + 60].lower()
            if re.search(r"\b(are|is|appear\w*|reported|shown|presented|given)\s+in\s+(the\s+)?(appendix\s+)?$", before) \
                    or re.search(r"^\S*\s*tables?\s+\S+\s+(reports?|presents?|shows?|contains?|gives?)\b", after):
                return True
        return False
    own_note = " ".join(x for x in re.split(r"(?<=[.;])\s+", note) if not about_other(x))
    if re.search(r"(?i)\blogistic|\blogit\b", " ".join([own_note, target.get("title") or "", heads])) and coefs \
            and all(v > 0 for v in coefs):
        out["skipped"].append("A logistic model whose estimates are all positive: they may be odds ratios (tested against "
                              "1), so stars were not checked.")
        return
    if not any((c.get("stars") or 0) > 0 or "†" in (c.get("raw") or "") for _, r in rows for c in r.get("values") or []):
        out["skipped"].append("The table prints no significance stars, so there were none to check.")
        return
    base_label = re.sub(r",\s*panel\s+\w+$", "", target.get("label") or "", flags=re.I)
    legend = significance_legend(document, [note] + list(table.get("notes") or []), target.get("page"), base_label)
    levels = legend["levels"]
    table_test = _test_wording(target, document)
    reordered = bool(legend.get("reordered"))
    starred = [(abs(float(c["value"])), float(((r.get("se") or [])[ci] or {}).get("value") or 0))
               for _, r in rows for ci, c in enumerate(r.get("values") or [])
               if c.get("value") is not None and (c.get("stars") or 0) > 0 and ci < len(r.get("se") or [])
               and ((r.get("se") or [])[ci] or {}).get("value")]
    if held == "ambiguous":
        # The table's text names standard errors and another statistic for the numbers under the coefficients.
        names = sorted(brk)
        named = ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else names[0]
        table_test = table_test or (f"the table's text, which names {named} for the numbers under the coefficients, "
                                    "so what they are is not certain")
    elif held is None:
        # Nothing says what the numbers under the coefficients are: read as standard errors (the usual case), but as
        # notes only, since unread wording ("Probit (z)", "Robust t-statistics.") could say otherwise.
        table_test = table_test or ("the table's text, which does not say that the numbers under the coefficients are "
                                    "standard errors")
    if len(starred) >= 2 and all(b < s_ for b, s_ in starred) and held != "standard errors":
        # Every starred estimate is smaller than the number under it: those numbers are probably t statistics or
        # p-values (said in words the checks do not know), not standard errors.
        table_test = table_test or ("the numbers under the coefficients: every starred estimate is smaller than the "
                                    "number under it, so they are probably not standard errors")
    level_text = ", ".join(f"{star_text(lv['stars'])} p<{lv['p']}" for lv in levels if lv["stars"] > 0)
    used = (f"the conventional levels ({level_text}), as no legend was found" if legend.get("assumed") else
            f"the legend from {legend.get('where_text') or 'the paper'} ({level_text})")
    zero_se = 0
    skipped_rows = 0
    tests_seen: set[str] = set()
    for ri, r in rows:
        if NOT_COEF_ROW.search(r.get("label", "").strip()):
            if any((c.get("stars") or 0) > 0 for c in r.get("values") or []):
                skipped_rows += 1
            continue
        other_test = table_test or (_test_wording({"table": {}}, None, r.get("panel")) if r.get("panel") else None)
        if other_test:
            tests_seen.add(other_test)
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
            half = "†" in raw_c or re.search(r"[\d)]\+$", raw_c)
            # A dagger or "+" is a significance mark only when the legend defines one ("† Coefficient × 100" is not)
            dagger_level = any(lv["stars"] == 0.5 for lv in levels)
            printed = (c.get("stars") or 0) or (0.5 if half and dagger_level else 0)
            out["n_checked"] += 1
            col = cols[ci] if ci < len(cols) else str(ci + 1)
            arith = (f"|coefficient| / SE = {b:g} / {s:g} = {b / s:.2f}; at any value they round from, z is "
                     f"{z_lo:.2f}–{z_hi:.2f}, two-sided p = {_p_normal(z_hi):.3g}–{_p_normal(z_lo):.3g}; levels: {used}")
            because = (f" See {other_test}: the stars may not rest on a two-sided test that the printed estimate is "
                       "zero." if other_test else "")
            top = max((lv["stars"] for lv in levels), default=0)
            defined = {lv["stars"] for lv in levels}
            if 0 < printed <= top and printed not in defined:
                out["flags"].append(_flag(
                    "stars", "note", ri, ci, r.get("label", ""), col, c.get("raw") or "",
                    f"{_cap(star_text(printed))} printed, but the legend defines no level for {star_text(printed)}: "
                    "check the table's legend.", arith))
                continue
            if printed > top and most >= top:
                # The legend stops below the printed level (no *** where it ends at **) and the estimate reaches its
                # top level: what *** means is not stated, so a note. (Below the top level, the stars are impossible
                # under the paper's own legend: a flag, below.)
                out["flags"].append(_flag(
                    "stars", "note", ri, ci, r.get("label", ""), col, c.get("raw") or "",
                    f"{_cap(star_text(printed))} printed, but the legend defines no level for {star_text(printed)} "
                    f"(it goes up to {star_text(top)}): check the table's legend.", arith))
                continue
            if printed > most:
                # A flag only with the paper's own legend and nothing that says the tests are of another kind.
                sure = not legend.get("assumed") and not other_test and not reordered
                out["flags"].append(_flag(
                    "stars", "flag" if sure else "note", ri, ci, r.get("label", ""), col, c.get("raw") or "",
                    f"{_cap(star_text(printed))} printed, but the coefficient and its standard error "
                    + (f"give at most {star_text(most)}" if most else "are not significant at any level of the legend")
                    + ("." + because if other_test else
                       ". Possible explanations: a one-sided test, a test against a value other than zero (one, or "
                       "another column's estimate), a standard error other than the one printed, or a typo." + (" No legend was found, so the conventional levels were assumed."
                                  if legend.get("assumed") else
                                  " The paper's legend lists more stars beside weaker levels; it was read in the usual "
                                  "order (more stars, smaller p), but it may mean what it says." if reordered else "")),
                    arith))
            elif printed < least:
                # Always a note: few degrees of freedom or clusters, adjusted p-values or another test all give larger
                # p-values than the normal approximation.
                out["flags"].append(_flag(
                    "stars", "note", ri, ci, r.get("label", ""), col, c.get("raw") or "",
                    f"{_cap(star_text(printed))} printed, but the coefficient and its standard error give at least "
                    f"{star_text(least)} with a normal approximation. A t distribution with few degrees of freedom, "
                    "standard errors clustered with few clusters, or p-values adjusted for multiple tests give larger "
                    "p-values and could explain it." + because, arith))
    out["checks"].append(f"stars against the printed coefficient and standard error ({used})")
    for t in sorted(tests_seen):
        out["skipped"].append(f"Star findings are notes only, since the tests may be one-sided, adjusted or of another "
                              f"kind ({t}).")
    if reordered:
        out["skipped"].append(f"The legend lists more stars beside weaker levels (“{legend.get('source')}”): read in the "
                              "usual order, with star findings as notes only.")
    if skipped_rows:
        out["skipped"].append(f"{skipped_rows} row{'s' if skipped_rows != 1 else ''} of means, constants or sample "
                              f"descriptions {'was' if skipped_rows == 1 else 'were'} not checked for stars.")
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
    rows = table.get("rows") or []
    for f in out["flags"]:  # the row's group, so findings on rows with the same label can be told apart
        g = rows[f["row_index"]].get("group") if f["row_index"] < len(rows) else None
        if g and not str(f["row"]).startswith(f"{g}:"):
            f["group"] = g
    out["n_flags"] = sum(1 for f in out["flags"] if f["severity"] == "flag")
    out["n_notes"] = len(out["flags"]) - out["n_flags"]
    return out


def flag_key(target_id: str, f: dict) -> str:
    """A dismissal holds for one finding: the same cell, check and severity (a note that becomes a flag, when data is
    attached, is shown again)."""
    return f"{target_id}|{f['row_index']}|{f['col_index']}|{f['kind']}|{f['severity']}"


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
