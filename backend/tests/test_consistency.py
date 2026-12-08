"""Consistency checks on a paper's printed numbers (GRIM, impossible percentages, ranges, stars against coefficient
and standard error): flags with their arithmetic, never verdicts, and skips that say why."""
from __future__ import annotations

from app.services.papers.consistency import grim_possible, table_checks


def _cell(raw: str) -> dict:
    stars = raw.count("*")
    num = raw.replace("*", "").replace("(", "").replace(")", "").replace(",", "")
    dec = len(num.split(".")[1]) if "." in num else 0
    return {"raw": raw, "value": float(num), "decimals": dec, "stars": stars}


def _row(label: str, *raws: str, se: list[str] | None = None) -> dict:
    r = {"label": label, "kind": "value", "page": 2, "values": [_cell(x) for x in raws]}
    if se:
        r["se"] = [_cell(x) for x in se]
    return r


def test_grim_arithmetic():
    assert grim_possible(50.1, 1, 645, 100.0) is True       # 323/645 = 50.08 %
    assert grim_possible(33.4, 1, 12, 100.0) is False       # k/12 gives 33.3 or 41.7, never 33.4
    assert grim_possible(3.48, 2, 25) is True               # 87/25 = 3.48
    assert grim_possible(3.47, 2, 25) is False              # 86/25 = 3.44, 87/25 = 3.48: never 3.47
    assert grim_possible(44.6, 1, 645) is None              # a step of 1/645 is finer than 0.1: says nothing


def test_shares_and_whole_number_means_against_the_column_n():
    target = {"label": "Table 1", "page": 2, "table": {
        "classification": "descriptive", "layout": "columns", "columns": ["Control", "Treated (N = 12)"],
        "rows": [_row("Respondents (N)", "20", "12"), _row("Female (%)", "45.0", "33.4"),
                 _row("Employed (%)", "104.2", "50.0"), _row("Children (mean)", "1.35", "2.47")]}}
    profile = {"columns": [{"name": "children", "kind": "numeric", "stats": {"is_integer": True}}]}
    walkthrough = {"variables": [{"name": "children", "label": "children", "role": "control"}]}
    res = table_checks(target, None, walkthrough, profile)
    kinds = {(f["kind"], f["row"], f["column"]) for f in res["flags"]}
    assert ("grim", "Female (%)", "Treated (N = 12)") in kinds          # 33.4 % of 12 is impossible
    assert ("percent", "Employed (%)", "Control") in kinds             # above 100
    assert ("grim", "Children (mean)", "Treated (N = 12)") in kinds    # 2.47 × 12 = 29.64: no whole total
    assert ("grim", "Female (%)", "Control") not in kinds              # 9/20 = 45.0 %
    flag = next(f for f in res["flags"] if f["row"] == "Female (%)")
    assert "4/12" in flag["arithmetic"] and "missing values" in flag["text"]
    # Without data, means are not checked (whole numbers are unknown), and the skip says so.
    res = table_checks(target, None, walkthrough, None)
    assert not any(f["row"] == "Children (mean)" for f in res["flags"])
    assert any("No data attached" in s for s in res["skipped"])


def test_summary_statistics_ranges():
    target = {"label": "Table 1", "page": 1, "table": {
        "classification": "descriptive", "layout": "statistics_in_columns", "columns": ["Mean", "SD", "Min", "Max"],
        "column_stats": ["mean", "sd", "min", "max"],
        "rows": [_row("Age", "71.2", "9.1", "18", "65"), _row("Score", "50.0", "60.0", "0", "100"),
                 _row("Income", "4.1", "1.2", "1", "9"), _row("Observations", "400")]}}
    res = table_checks(target, None, {}, None)
    texts = [(f["row"], f["kind"]) for f in res["flags"]]
    assert ("Age", "range") in texts                                     # mean above the maximum
    assert ("Score", "range") in texts                                   # SD 60 impossible within 0–100
    assert not any(r == "Income" for r, _ in texts)


def test_stars_against_coefficient_and_standard_error():
    note = "Robust standard errors in parentheses. * p<0.10, ** p<0.05, *** p<0.01."
    target = {"label": "Table 2", "page": 2, "note": note, "table": {
        "classification": "regression", "layout": "columns", "columns": ["(1)", "(2)"],
        "rows": [_row("Treatment", "0.097***", "0.020***", se=["(0.026)", "(0.015)"]),
                 _row("Age", "0.150", "0.010*", se=["(0.020)", "(0.006)"]), _row("Observations", "1,500", "1,500")]}}
    res = table_checks(target, None, None, None)
    flagged = {(f["row"], f["column"], f["severity"]) for f in res["flags"]}
    assert ("Treatment", "(2)", "flag") in flagged      # z ≈ 1.3: *** is impossible
    assert ("Age", "(1)", "flag") in flagged            # z ≈ 7.5 yet no star, with N = 1,500
    assert not any(r == "Treatment" and c == "(1)" for r, c, _ in flagged)   # z ≈ 3.7: *** is right
    assert "legend from the note under Table 2" in res["checks"][0]
    # Numbers in parentheses that are t statistics, or a table without stars: nothing checked, and why.
    t_note = {**target, "note": "t statistics in parentheses. * p<0.10."}
    assert table_checks(t_note, None, None, None)["skipped"]
    plain = {**target, "table": {**target["table"], "rows": [_row("Treatment", "0.097", se=["(0.026)"])]}}
    assert "no significance stars" in table_checks(plain, None, None, None)["skipped"][0]
