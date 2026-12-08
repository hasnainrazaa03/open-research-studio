"""Consistency checks on a paper's printed numbers (GRIM, impossible percentages, ranges, stars against coefficient
and standard error): flags with their arithmetic, never verdicts, and skips that say why."""
from __future__ import annotations

from app.services.papers.consistency import grim_possible, table_checks


def _cell(raw: str) -> dict:
    if not raw:
        return {"raw": "", "value": None, "decimals": 0, "stars": 0}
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
    # Without data showing a yes/no variable, the share may be an average of percentages: only a note.
    assert flag["severity"] == "note" and "4/12" in flag["arithmetic"] and "if it is a share" in flag["text"]
    yes_no = {"columns": profile["columns"] + [{"name": "female", "kind": "binary", "n_unique": 2, "stats": {}}]}
    wt = {"variables": walkthrough["variables"] + [{"name": "female", "label": "female", "role": "control"}]}
    flag = next(f for f in table_checks(target, None, wt, yes_no)["flags"] if f["row"] == "Female (%)")
    assert flag["severity"] == "flag" and "missing values" in flag["text"]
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


def test_no_false_flags_on_ordinary_tables():
    """The tester's false flags: rates, changes, percentiles and differences are not shares; odds ratios, p-values in
    parentheses, constants and clustered errors are not star errors; each row takes its own group's N."""
    rates = {"label": "Table 2", "page": 2, "table": {
        "classification": "descriptive", "layout": "columns", "columns": ["Control", "Treated", "Difference", "p-value"],
        "rows": [_row("Schools (N)", "20", "12", "", ""),
                 _row("Attendance rate (%)", "93.7", "91.4", "-2.3", "0.21"),
                 _row("Teacher turnover (%)", "12.3", "18.9", "6.6", "0.04"),
                 _row("Change in enrolment since 2015 (%)", "-4.1", "112.5", "116.6", "0.01"),
                 _row("Test score percentile (mean)", "55.3", "61.8", "6.5", "0.30"),
                 _row("Gap (percentage points)", "-3.4", "2.0", "5.4", "0.5"),
                 _row("Female (%)", "45.0", "50.0", "5.0", "0.7")]}}
    res = table_checks(rates, None, {}, None)
    assert res["flags"] == [], res["flags"]
    grouped = {"label": "Table 1", "page": 2, "table": {
        "classification": "descriptive", "layout": "columns", "columns": ["No tutoring", "Tutoring"],
        "rows": [_row("Students (N)", "20", "15") | {"group": "Boys"}, _row("Passed (%)", "45.0", "60.0") | {"group": "Boys"},
                 _row("Students (N)", "30", "7") | {"group": "Girls"}, _row("Passed (%)", "43.3", "57.1") | {"group": "Girls"}]}}
    assert table_checks(grouped, None, {}, None)["flags"] == []          # 13/30 and 4/7, each against its own N
    spaces = {"label": "Table 5", "page": 2, "table": {
        "classification": "descriptive", "layout": "columns", "columns": ["Men (N = 1 234)", "Women (N = 2 001)"],
        "rows": [_row("Respondents with a degree (%)", "45.0", "52.0"), _row("Employed (%)", "61.3", "57.8")]}}
    assert table_checks(spaces, None, {}, None)["flags"] == []           # N = 1,234 and 2,001; no N from the % row
    npct = {"label": "Table 1", "page": 2, "table": {
        "classification": "descriptive", "layout": "columns", "columns": ["All (N = 180)"],
        "rows": [{"label": "Female, n (%)", "kind": "value", "values": [{"raw": "140 (77.8)", "value": 140.0, "decimals": 0}]},
                 {"label": "Smoker, n (%)", "kind": "value", "values": [{"raw": "30 (20.0)", "value": 30.0, "decimals": 0}]}]}}
    res = table_checks(npct, None, {}, None)
    assert [f["row"] for f in res["flags"]] == ["Smoker, n (%)"]          # 30/180 is 16.7 %, not 20.0
    assert "16.667" in res["flags"][0]["text"] and "the column header" in res["flags"][0]["text"]

    note = "Odds ratios reported. Robust standard errors in parentheses. * p<0.10, ** p<0.05, *** p<0.01."
    reg = {"label": "Table 3", "page": 2, "title": "Logit estimates (odds ratios)", "note": note, "table": {
        "classification": "regression", "layout": "columns", "columns": ["(1)"],
        "rows": [_row("Treatment", "1.523**", se=["(0.287)"])]}}
    assert table_checks(reg, None, None, None)["flags"] == [] and "ratios" in table_checks(reg, None, None, None)["skipped"][0]
    pv = {**reg, "title": "OLS", "note": "p-values are reported in parentheses. * p<0.10, ** p<0.05, *** p<0.01."}
    assert table_checks(pv, None, None, None)["flags"] == []
    cl = {"label": "Table 2", "page": 2, "title": "OLS", "note": "Standard errors clustered at the school level in "
          "parentheses. * p<0.10, ** p<0.05, *** p<0.01.", "table": {
        "classification": "regression", "layout": "columns", "columns": ["(1)"],
        "rows": [_row("Treatment", "0.200*", se=["(0.080)"]), _row("Constant", "45.123", se=["(2.001)"]),
                 _row("Mean of dep. var.", "45.2", se=["(12.1)"]), _row("Observations", "686")]}}
    res = table_checks(cl, None, None, None)
    assert res["n_flags"] == 0 and all(f["severity"] == "note" for f in res["flags"])   # z = 2.5 with clustering


def test_flags_point_at_their_own_cell_and_ranges_do_not_cascade():
    grouped = {"label": "Table 1", "page": 2, "table": {
        "classification": "descriptive", "layout": "columns", "columns": ["A", "B"],
        "rows": [_row("Students (N)", "20", "12") | {"group": "Boys"}, _row("Passed (%)", "45.0", "50.0") | {"group": "Boys"},
                 _row("Students (N)", "12", "12") | {"group": "Girls"}, _row("Passed (%)", "33.4", "50.0") | {"group": "Girls"}]}}
    f = table_checks(grouped, None, {}, None)["flags"]
    assert [(x["row_index"], x["col_index"]) for x in f] == [(3, 0)]
    summ = {"label": "Table 3", "page": 3, "table": {
        "classification": "descriptive", "layout": "statistics_in_columns", "columns": ["Mean", "SD", "Min", "Max"],
        "column_stats": ["mean", "sd", "min", "max"], "rows": [_row("Age", "16.5", "1.0", "18", "15")]}}
    f = table_checks(summ, None, {}, None)["flags"]
    assert len(f) == 1 and "above the maximum" in f[0]["text"]


def test_second_round_of_false_flags_stays_quiet():
    """The re-check's correct tables: difference columns, unit-level shares, a person's own percentages, mean (SD)
    cells, ratio headers, outcome means, two-level headers and weighted percentages raise no flags."""
    diff = {"label": "Table 1", "page": 1, "table": {"classification": "descriptive", "layout": "columns",
            "columns": ["Control (N = 40)", "Treated (N = 40)", "(2) − (1)"],
            "rows": [_row("Female (%)", "45.0", "41.5", "-3.5")]}}
    schools = {"label": "Table 2", "page": 1, "table": {"classification": "descriptive", "layout": "columns",
               "columns": ["Urban", "Rural"],
               "rows": [_row("Number of schools", "12", "7"), _row("Free-lunch students (%)", "43.7", "51.2")]}}
    own = {"label": "Table 3", "page": 1, "note": "Values are mean (SD) or n (%).", "table": {
        "classification": "descriptive", "layout": "columns", "columns": ["Patients (N = 45)"],
        "rows": [_row("HbA1c (%)", "7.43"), {"label": "Ejection fraction (%)", "kind": "value",
                                             "values": [{"raw": "55 (10)", "value": 55.0, "decimals": 0}]}]}}
    weighted = {"label": "Table 4", "page": 1, "note": "Percentages are weighted to the population.", "table": {
        "classification": "descriptive", "layout": "columns", "columns": ["All (N = 180)"],
        "rows": [{"label": "Smoker, n (%)", "kind": "value", "values": [{"raw": "30 (20.0)", "value": 30.0, "decimals": 0}]}]}}
    two = {"label": "Table 6", "page": 4, "table": {"classification": "descriptive", "layout": "columns",
           "columns": ["Men (N = 5466) T2DM (N = 207)"],
           "rows": [{"label": "Employed, n (%)", "kind": "value", "values": [{"raw": "195 (94.2)", "value": 195.0, "decimals": 0}]}]}}
    for t in (diff, schools, own, weighted, two):
        res = table_checks(t, None, {}, None)
        assert res["n_flags"] == 0, (t["label"], res["flags"])
    ratios = {"label": "Table 4", "page": 2, "title": "Logistic regression", "note": "* p<0.10, ** p<0.05, *** p<0.01.",
              "table": {"classification": "regression", "layout": "columns", "columns": ["Model 1"],
                        "header_lines": ["OR"], "rows": [_row("Treatment", "1.523**", se=["(0.287)"])]}}
    assert table_checks(ratios, None, None, None)["flags"] == []
    means = {"label": "Table 5", "page": 2, "title": "OLS", "note": "* p<0.10, ** p<0.05, *** p<0.01.",
             "table": {"classification": "regression", "layout": "columns", "columns": ["(1)"],
                       "rows": [_row("Mean (control group)", "45.2", se=["(12.1)"]), _row("Outcome mean", "3.1", se=["(0.2)"])]}}
    assert table_checks(means, None, None, None)["flags"] == []
    one_sided = {**means, "note": "One-sided tests. * p<0.10, ** p<0.05, *** p<0.01.",
                 "table": {**means["table"], "rows": [_row("Treatment", "0.040***", se=["(0.020)"])]}}
    assert table_checks(one_sided, None, None, None)["n_flags"] == 0
