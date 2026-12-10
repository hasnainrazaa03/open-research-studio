"""Consistency checks on a paper's printed numbers (GRIM, impossible percentages, ranges, stars against coefficient
and standard error): flags with their arithmetic, never verdicts, and skips that say why."""
from __future__ import annotations

from app.services.papers.consistency import grim_possible, table_checks


def _typo(res: dict) -> bool:
    """An n/N mismatch: a note (never a flag) that names a typo or a different count."""
    return res["n_flags"] == 0 and any("a typo or a different" in f["text"] for f in res["flags"])


def _cell(raw: str) -> dict:
    if not raw:
        return {"raw": "", "value": None, "decimals": 0, "stars": 0}
    stars = raw.count("*")
    num = raw.replace("*", "").replace("†", "").replace("(", "").replace(")", "").replace("[", "").replace("]", "").replace(",", "")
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
    yes_no = {"columns": profile["columns"] + [{"name": "female", "kind": "binary", "n_unique": 2, "n_missing": 0,
                                                "stats": {}}]}
    wt = {"variables": walkthrough["variables"] + [{"name": "female", "label": "female", "role": "control"}]}
    flag = next(f for f in table_checks(target, None, wt, yes_no)["flags"] if f["row"] == "Female (%)")
    assert flag["severity"] == "note" and "no missing values" in flag["text"]   # named, but a note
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
    assert ("Age", "(1)", "note") in flagged            # z ≈ 7.5 yet no star: fewer stars is always a note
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
                 {"label": "Smoker, n (%)", "kind": "value", "values": [{"raw": "30 (12.0)", "value": 30.0, "decimals": 0}]}]}}
    res = table_checks(npct, None, {}, None)
    # 30/180 is 16.7 %, not 12.0: a note without the data, a flag when the data confirms the denominator
    assert [(f["row"], f["severity"]) for f in res["flags"]] == [("Smoker, n (%)", "note")]
    assert "16.667" in res["flags"][0]["text"] and "the column header" in res["flags"][0]["text"]
    smoker = {"columns": [{"name": "smoker", "kind": "binary", "n_unique": 2, "n_missing": 0, "stats": {}}]}
    res = table_checks(npct, None, {"variables": [{"name": "smoker", "label": "smoker"}]}, smoker)
    assert [(f["row"], f["severity"]) for f in res["flags"]] == [("Smoker, n (%)", "note")] and "yes/no column" in res["flags"][0]["text"]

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


def test_third_round_of_false_flags_stays_quiet():
    """The second re-check's correct tables: adjusted or one-sided tests stated anywhere, shares of those who
    answered, loosely matched columns, odds ratios named in a panel heading, means in other units, rates in tables of
    countries or firms, European thousands, and standard errors beside p-values in brackets."""
    legend = " * p<0.1, ** p<0.05, *** p<0.01."

    def reg(note: str, *rows, title: str = "OLS", panel: str | None = None) -> dict:
        rr = list(rows) or [_row("Cash transfer", "0.500**", "0.600*", se=["(0.100)", "(0.120)"])]
        if panel:
            rr = [r | {"panel": panel} for r in rr]
        return {"label": "Table 5", "page": 3, "title": title, "note": note, "table": {
            "classification": "regression", "layout": "columns", "columns": ["(1)", "(2)"], "rows": rr}}
    for words in ("Stars reflect p-values adjusted for multiple hypothesis testing (Benjamini-Hochberg).",
                  "P-values are corrected for multiple comparisons (Šidák).", "Family-wise error rate corrected p-values.",
                  "Fisher exact p-values.", "Jackknife standard errors in parentheses."):
        res = reg("Standard errors in parentheses. " + words + legend)
        assert res and table_checks(res, None, None, None)["n_flags"] == 0, words
    more = _row("Cash transfer", "0.180**", "0.170**", se=["(0.100)", "(0.095)"])      # z = 1.8: at most *
    assert table_checks(reg("Standard errors in parentheses." + legend, more), None, None, None)["n_flags"] == 2
    doc = {"sentences": [{"page": 1, "text": "All hypothesis tests in this paper are one-tailed, because each "
                                              "hypothesis is directional."}]}
    res = table_checks(reg("Standard errors in parentheses." + legend, more), doc, None, None)
    assert res["n_flags"] == 0 and "one-tailed" in res["flags"][0]["text"] and "p. 1" in res["skipped"][0]
    capt = reg("Standard errors in parentheses." + legend, more, title="One-sided tests of the transfer")
    assert table_checks(capt, None, None, None)["n_flags"] == 0
    odds = reg("Standard errors in parentheses." + legend, _row("Cash transfer", "1.523**", "1.498**",
                                                                 se=["(0.287)", "(0.281)"]),
               title="Logistic regression of employment", panel="Panel A: Odds ratios")
    assert table_checks(odds, None, None, None)["flags"] == []
    brackets = reg("Standard errors in parentheses, p-values in brackets." + legend, more)
    assert table_checks(brackets, None, None, None)["n_checked"] == 2           # parentheses are standard errors
    ci = reg("Standard errors in parentheses; 95% confidence intervals in brackets." + legend, more)
    assert table_checks(ci, None, None, None)["n_checked"] == 2
    tstat = reg("Absolute t statistics in parentheses." + legend, more)
    assert "t statistics, not standard errors" in table_checks(tstat, None, None, None)["skipped"][0]

    # Shares: missing values in the column, a note saying "who answered", a column matched by one shared word.
    people = {"label": "Table 1", "page": 2, "note": "Smoker (%) is the share among heads who answered the question.",
              "table": {"classification": "descriptive", "layout": "columns", "columns": ["Control", "Treatment"],
                        "rows": [_row("Households (N)", "20", "20"), _row("Female (%)", "60.0", "55.0"),
                                 _row("Smoker (%)", "11.1", "27.8"), _row("Time employed (%)", "55.8", "47.9")]}}
    prof = {"columns": [{"name": "female", "kind": "binary", "n_unique": 2, "n_missing": 0, "stats": {}},
                        {"name": "smoker", "kind": "binary", "n_unique": 2, "n_missing": 4, "stats": {}},
                        {"name": "employed", "kind": "binary", "n_unique": 2, "n_missing": 0, "stats": {}}]}
    wt = {"variables": [{"name": c, "label": c, "role": "control"} for c in ("female", "smoker", "employed")]}
    res = table_checks(people, None, wt, prof)
    assert res["n_flags"] == 0 and res["n_notes"] == 4, res["flags"]
    smoker = next(f for f in res["flags"] if f["row"] == "Smoker (%)")
    assert "2 out of 18" in smoker["text"] and "who answered the question" in smoker["text"]
    assert "matched to employed only by a shared word" in next(
        f for f in res["flags"] if f["row"] == "Time employed (%)")["text"]
    no_note = {**people, "note": ""}
    smoker = next(f for f in table_checks(no_note, None, wt, prof)["flags"] if f["row"] == "Smoker (%)")
    assert smoker["severity"] == "note" and "4 missing values" in smoker["text"]
    sure = {"columns": [dict(c, n_missing=0) for c in prof["columns"]]}
    # 1 of 9 and 5 of 18 fit a subgroup of the 20 (a share among women, say), even with no missing values: notes
    res = table_checks(no_note, None, wt, sure)
    assert res["n_flags"] == 0 and "subgroup" in next(f for f in res["flags"] if f["row"] == "Smoker (%)")["text"]
    planted = {**no_note, "table": {**no_note["table"], "rows": [_row("Households (N)", "20", "20"),
                                                                  _row("Female (%)", "52.0", "55.0")]}}
    assert "no smaller group" in table_checks(planted, None, wt, sure)["flags"][0]["text"]   # 52.0% fits no N up to 20
    npct = {"label": "Table 2", "page": 2, "table": {"classification": "descriptive", "layout": "columns",
            "columns": ["Control", "Treatment"], "rows": [
                _row("Patients (N)", "200", "180"),
                {"label": "Smoker, n (%)", "kind": "value", "values": [{"raw": "30 (15.8)", "value": 30.0, "decimals": 0},
                                                                     {"raw": "27 (15.0)", "value": 27.0, "decimals": 0}]}]}}
    f = table_checks(npct, None, {}, None)["flags"]
    assert [(x["severity"], x["col_index"]) for x in f] == [("note", 0)] and "10 of the 200 did not answer" in f[0]["text"]

    # Units, rates and thousands.
    summ = {"label": "Table 1", "page": 1, "table": {
        "classification": "descriptive", "layout": "statistics_in_columns", "columns": ["Mean", "SD", "Min", "Max", "N"],
        "column_stats": ["mean", "sd", "min", "max", "count"],
        "rows": [_row("Log of household income", "10.82", "0.49", "9.74", "11.39", "20"),
                 _row("Household income (thousands)", "55.10", "22.75", "16.97", "88.37", "20"),
                 _row("Income per capita", "18.37", "7.58", "5.66", "29.46", "20")]}}
    inc = {"columns": [{"name": "income", "kind": "numeric", "n_missing": 0, "stats": {"is_integer": True, "mean": 55100}}]}
    res = table_checks(summ, None, {"variables": [{"name": "income", "label": "household income"}]}, inc)
    assert res["flags"] == [] and any("other units" in x for x in res["skipped"])
    countries = {"label": "Table 1", "page": 1, "table": {"classification": "descriptive", "layout": "columns",
                 "columns": ["OECD", "Non-OECD"], "rows": [
                     _row("Countries (N)", "30", "25"), _row("Inflation (%)", "1.4", "-0.4"),
                     _row("Current account balance (%)", "0.8", "-2.3"), _row("Urban population (%)", "78.2", "55.1")]}}
    firms = {"label": "Table 2", "page": 1, "table": {"classification": "descriptive", "layout": "columns",
             "columns": ["Manufacturing", "Services"], "rows": [
                 _row("Firms (N)", "120", "85"), _row("Profit margin (%)", "-1.8", "6.2")]}}
    for t in (countries, firms):
        res = table_checks(t, None, {}, None)
        assert res["flags"] == [] and res["skipped"], (t["label"], res)
    assert any("1 row is a rate" in x and "as a share." in x for x in table_checks(firms, None, {}, None)["skipped"])
    euro = {"label": "Table 3", "page": 1, "table": {"classification": "descriptive", "layout": "columns",
            "columns": ["Men (N = 1.234)", "Men (N = 1.234)", "Women (N = 2.001)", "Women (N = 2.001)"],
            "rows": [_row("Employed, n (%)", "598", "(48.5)", "", "(52.2)")]}}
    euro["table"]["rows"][0]["values"][2] = {"raw": "1.044", "value": 1.044, "decimals": 3}
    res = table_checks(euro, None, {}, None)
    assert res["n_checked"] == 2 and res["flags"] == [], res

    # Rows checked now, or skipped with a reason; standard deviations beside a percentage are not shares.
    misc = {"label": "Table 4", "page": 1, "table": {"classification": "descriptive", "layout": "columns",
            "columns": ["All (N = 25)"], "rows": [
                _row("Share female", "0.48"), _row("% of students passing", "64.0"),
                {"label": "Employed, n (weighted %)", "kind": "value",
                 "values": [{"raw": "30 (58.1)", "value": 30.0, "decimals": 0}]},
                _row("Region", "3")]}}
    res = table_checks(misc, None, {}, None)
    assert res["n_checked"] == 2 and res["flags"] == []
    assert any("weighted" in x for x in res["skipped"]) and any("1 row had nothing" in x for x in res["skipped"])
    sd = {"label": "Table 3", "page": 1, "table": {"classification": "descriptive", "layout": "columns",
          "columns": ["Cases", "Cases (N = 45)"], "rows": [_row("Adherence (%)", "55", "(10)")]}}
    res = table_checks(sd, None, {}, None)
    assert res["flags"] == [] and any("standard deviation" in x for x in res["skipped"])


def test_dismissals_hold_for_one_severity():
    from app.services.papers.consistency import apply_dismissals, flag_key

    res = {"flags": [{"kind": "grim", "severity": "note", "row_index": 2, "col_index": 0}], "n_flags": 0, "n_notes": 1}
    dismissed = {flag_key("t1", res["flags"][0]): {"reason": "", "at": "now"}}
    assert apply_dismissals(res, "t1", dismissed)["n_dismissed"] == 1
    became_flag = {"flags": [{"kind": "grim", "severity": "flag", "row_index": 2, "col_index": 0}]}
    out = apply_dismissals(became_flag, "t1", dismissed)
    assert out["n_dismissed"] == 0 and out["n_flags"] == 1                    # shown again once it is a flag


def test_fourth_round_of_false_flags_stays_quiet():
    """The third re-check's correct tables: measurements printed as mean (SD) under an "n (%)" column heading, odds
    ratios under a plain heading or named in the text, weighting said outside the note (and "body weight" is not
    weighting), legends listed in reverse, "Ns vary", row percentages, and n/N (%) cells checked exactly."""
    def cell(raw: str) -> dict:
        first = raw.split()[0].replace(",", "") if raw else ""
        return {"raw": raw, "value": float(first.split("/")[0]) if first[:1].isdigit() else None, "decimals": 0}
    clin = {"label": "Table 1", "page": 1, "note": "Values are n (%) unless otherwise indicated; age and body weight are "
            "mean (SD), blood pressure mean ± SD.", "table": {
        "classification": "descriptive", "layout": "columns",
        "columns": ["Control (N = 200) n (%)", "Treatment (N = 180) n (%)"],
        "rows": [{"label": "Female", "kind": "value", "values": [cell("97 (48.5)"), cell("140 (77.8)")]},
                 {"label": "Age, years", "kind": "value", "values": [cell("54 (12)"), cell("55 (11)")]},
                 {"label": "Systolic blood pressure, mmHg", "kind": "value", "values": [cell("128.4 ± 15.2"), cell("131.0 ± 16.1")]},
                 {"label": "Body weight, kg", "kind": "value", "values": [cell("82 (10)"), cell("80 (11)")]},
                 {"label": "Children", "kind": "value", "values": [cell("54 (12)"), cell("55 (11)")]}]}}
    res = table_checks(clin, None, {}, None)
    assert res["n_flags"] == 0 and res["n_checked"] == 4, res          # Female, and Children (as notes)
    assert any("under an “n (%)” heading or note" in x for x in res["skipped"])
    # A count found only through the heading is never a sure flag ("Children 54 (12)" is 27% of 200).
    no_note = {**clin, "note": ""}
    kids = [f for f in table_checks(no_note, None, {}, None)["flags"] if f["row"] == "Children"]
    assert kids and all(f["severity"] == "note" for f in kids) and "column heading" in kids[0]["text"]

    legend = " * p<0.1, ** p<0.05, *** p<0.01."
    ors = {"label": "Table 1", "page": 2, "title": "Estimates of employment", "note": "Standard errors in "
           "parentheses." + legend, "table": {"classification": "regression", "layout": "columns", "columns": ["(1)"],
                                               "rows": [_row("Training", "0.100***", se=["(0.040)"]) | {"group": "Odds ratios"}]}}
    assert table_checks(ors, None, None, None)["flags"] == []
    text = {"sentences": [{"page": 2, "text": "We report odds ratios from logistic models in Table 1."}]}
    plain = {**ors, "table": {**ors["table"], "rows": [_row("Training", "0.100***", se=["(0.040)"])]}}
    assert table_checks(plain, text, None, None)["flags"] == [] and table_checks(plain, None, None, None)["n_flags"] == 1
    for note in ("*, ** and *** denote significance at the 1%, 5% and 10% levels respectively.",
                 "Significance levels: * 1%, ** 5%, *** 10%."):
        rev = {**plain, "note": "Standard errors in parentheses. " + note,
               "table": {**plain["table"], "rows": [_row("Training", "0.170***", se=["(0.100)"])]}}
        res = table_checks(rev, None, None, None)
        assert res["n_flags"] == 0 and any("weaker levels" in x for x in res["skipped"]), (note, res)

    female = {"columns": [{"name": "female", "kind": "binary", "n_unique": 2, "n_missing": 0, "stats": {}}]}
    wt = {"variables": [{"name": "female", "label": "female"}]}

    def share_table(**kw) -> dict:
        t = {"label": "Table 1", "page": 1, "note": "", "title": "Sample characteristics", "table": {
            "classification": "descriptive", "layout": "columns", "columns": ["Men (N = 20)"],
            "rows": [_row("Female (%)", "52.0")]}}
        t.update({k: v for k, v in kw.items() if k != "columns"})
        if "columns" in kw:
            t["table"]["columns"] = kw["columns"]
        return t
    assert len(table_checks(share_table(), None, wt, female)["flags"]) == 1          # planted: 52.0% of 20 is impossible
    for t in (share_table(title="Weighted sample characteristics"), share_table(columns=["Men (N = 20) weighted %"]),
              share_table(note="Percentages are population estimates using the survey design.")):
        assert table_checks(t, None, wt, female)["flags"] == [], t               # weighted: not checked against N
    for t in (share_table(note="Ns vary due to missing data."), share_table(note="Item non-response varies.")):
        f = table_checks(t, None, wt, female)["flags"]
        assert len(f) == 1 and "The note says" in f[0]["text"], t                  # of those who answered
    bw = {"label": "Table 2", "page": 1, "note": "Body weight is the mean in kilograms.", "table": {
        "classification": "descriptive", "layout": "columns", "columns": ["All (N = 180)"],
        "rows": [{"label": "Low birth weight, n (%)", "kind": "value", "values": [cell("30 (16.7)")]}]}}
    res = table_checks(bw, None, {}, None)
    assert res["n_checked"] == 1 and not any("weighted" in x for x in res["skipped"])   # not weighting

    rowpct = {"label": "Table 2", "page": 1, "note": "Row percentages; each row sums to 100%.", "table": {
        "classification": "descriptive", "layout": "columns", "columns": ["T2DM (N = 207) n (%)", "Other (N = 5259) n (%)"],
        "rows": [{"label": "Employed", "kind": "value", "values": [cell("195 (3.8)"), cell("4952 (96.2)")]}]}}
    res = table_checks(rowpct, None, {}, None)
    assert res["flags"] == [] and any("row percentages" in x for x in res["skipped"])
    slash = {"label": "Table 2", "page": 1, "table": {"classification": "descriptive", "layout": "columns",
             "columns": ["Control", "Treatment"], "rows": [
                 {"label": "Smoker, n/N (%)", "kind": "value", "values": [cell("30/190 (15.8)"), cell("27/180 (15.0)")]},
                 {"label": "Readmitted, n/N (%)", "kind": "value", "values": [cell("20/200 (10.0)"), cell("18/180 (12.0)")]}]}}
    res = table_checks(slash, None, {}, None)
    assert res["n_checked"] == 4 and [(f["row"], f["col_index"], f["severity"]) for f in res["flags"]] == [
        ("Readmitted, n/N (%)", 1, "note")]                                      # 18/180 is 10.0%, not 12.0
    inner = {"label": "Table 6", "page": 1, "table": {"classification": "descriptive", "layout": "columns",
             "columns": ["T2DM (n = 207) men (N = 5,466)"],
             "rows": [{"label": "Married, n (%)", "kind": "value", "values": [cell("157 (75.8)")]}]}}
    assert table_checks(inner, None, {}, None)["flags"] == []                   # 157 of 207, the inner group


def test_fifth_round_survey_weights_ratio_sentences_categories_and_rates():
    """The fourth re-check: survey-weight wording of every kind, odds ratios named for several tables or in the next
    sentence (and not for another table), row percentages said anywhere or shown by the numbers, n/N cells that are
    rates, category rows under an "n (%)" heading, negated missing-data wording, headings with several N, a heading
    "n (%) or mean (SD)", and a legend with no lead word."""
    def cell(raw: str) -> dict:
        first = raw.split()[0].replace(",", "") if raw else ""
        try:
            v = float(first.split("/")[0])
        except ValueError:
            v = None
        return {"raw": raw, "value": v, "decimals": 0}

    def npct(note="", title="", cols=("All (N = 200)",), rows=(("Female, n (%)", ("97 (40.0)",)),)) -> dict:
        return {"label": "Table 1", "page": 1, "note": note, "title": title, "table": {
            "classification": "descriptive", "layout": "columns", "columns": list(cols),
            "rows": [{"label": lab, "kind": "value", "values": [cell(x) for x in vals]} for lab, vals in rows]}}
    female = {"columns": [{"name": "female", "kind": "binary", "n_unique": 2, "n_missing": 0, "stats": {}}]}
    wt = {"variables": [{"name": "female", "label": "female"}]}
    planted = table_checks(npct(), None, wt, female)["flags"]                  # planted: 97 of 200 is 48.5%, not 40.0
    assert len(planted) == 1 and "yes/no column" in planted[0]["text"]
    sub = npct(rows=(("Pregnant, n (%)", ("10 (10.0)",)),))
    preg = {"columns": [{"name": "pregnant", "kind": "binary", "n_unique": 2, "n_missing": 0, "stats": {}}]}
    f = table_checks(sub, None, {"variables": [{"name": "pregnant", "label": "pregnant"}]}, preg)["flags"]
    assert [x["severity"] for x in f] == ["note"] and "subgroup" in f[0]["text"]   # a share of the 100 women
    for note in ("Percentages use person weights; counts are unweighted.", "household weights were applied",
                 "Final weights provided by the survey were used.", "Calibrated weights applied.", "Replicate weights.",
                 "Estimates account for the complex sampling design.", "Reweighted to the census.",
                 "Percentages are adjusted for the sampling design."):
        assert table_checks(npct(note=note), None, wt, female)["flags"] == [], note   # weighted: not checked
    for note in ("Body weight is the mean in kilograms.", "Weight (kg) is mean (SD).", "Low birth weight is < 2,500 g."):
        assert len(table_checks(npct(note=note), None, wt, female)["flags"]) == 1, note   # not weighting
    for note in ("There were no missing data.", "No missing values.", "Missing values were imputed.",
                 "Complete cases only; no item non-response."):
        f = table_checks(npct(note=note), None, wt, female)["flags"]
        assert len(f) == 1 and "The note says" not in f[0]["text"], note          # not "of those who answered"
    for kw in ({"title": "Employment by status (row %)"}, {"title": "Row percentages"},
               {"cols": ("T2DM (N = 207) n (row %)", "Other (N = 5259) n (row %)")},
               {"note": "Percentages are of the row total."}, {"note": "Percentages sum to 100% across each row."}):
        t = npct(**{"cols": ("T2DM (N = 207) n (%)", "Other (N = 5259) n (%)"), **kw},
                 rows=(("Employed", ("195 (3.8)", "4952 (96.2)")),))
        res = table_checks(t, None, {}, None)
        assert res["flags"] == [] and any("row percentages" in x for x in res["skipped"]), kw
    unlabelled = npct(cols=("A (N = 207) n (%)", "B (N = 5259) n (%)"), rows=(("Employed", ("195 (3.8)", "4952 (96.2)")),))
    assert table_checks(unlabelled, None, {}, None)["flags"] == []              # shown by the numbers
    two_n = npct(cols=("Households (N = 300) Individuals (N = 1,200)",), rows=(("Female, n (%)", ("150 (12.5)",)),))
    res = table_checks(two_n, None, {}, None)
    assert res["flags"] == [] and any("several N" in x for x in res["skipped"])
    rates = npct(cols=("Control", "Treatment"), rows=(("Infections, n/N (rate per 100 person-years)", ("12/400 (6.2)", "9/380 (4.9)")),
                                                   ("Events, n/N (Kaplan–Meier %)", ("45/900 (8.1)", "40/880 (7.6)"))))
    res = table_checks(rates, None, {}, None)
    assert res["flags"] == [] and any("rate" in x for x in res["skipped"])
    cats = npct(cols=("Control (N = 200) n (%)",), rows=(("Age ≥ 65", ("45 (12.0)",)), ("Low income", ("60 (30.0)",)),
                                                         ("2–4 years of college", ("80 (40.0)",)), ("Age, years", ("54 (12)",))))
    res = table_checks(cats, None, {}, None)
    found = {f["row"]: f["severity"] for f in res["flags"]}
    assert found == {"Age ≥ 65": "note"}, found                                # planted: 45 of 200 is 22.5%
    either = npct(cols=("Control (N = 200) n (%) or mean (SD)",), rows=(("Female", ("97 (12.0)",)),))
    res = table_checks(either, None, {}, None)
    assert [f["severity"] for f in res["flags"]] == ["note"] and not any("differences" in x for x in res["skipped"])
    bp = npct(cols=("All (N = 200)",), rows=(("Systolic BP, n (%)", ("128.4 ± 15.2",)), ("Smoker, n (%)", ("150.0",))))
    assert table_checks(bp, None, {}, None)["flags"] == []                      # not n (%) pairs: not shares
    euro = npct(cols=("Men (N = 2.001) n (%)",), rows=(("Employed", ("1.044 (52.2)",)),))
    assert table_checks(euro, None, {}, None)["n_checked"] == 1                 # a count, not a measurement

    legend = "Standard errors in parentheses. "
    reg = {"label": "Table 2", "page": 2, "title": "Estimates", "note": legend + "* 10%, ** 5%, *** 1%.", "table": {
        "classification": "regression", "layout": "columns", "columns": ["(1)"],
        "rows": [_row("Training", "0.180**", se=["(0.100)"])]}}
    res = table_checks(reg, None, None, None)
    assert res["n_flags"] == 1 and "no legend was found" not in str(res)       # a legend with no lead word
    for sentences in (["Tables 1 and 2 report odds ratios."], ["Tables 2 and 3 show odds ratios."],
                      ["Table 2 presents the logistic regression results.", "All coefficients are reported as odds ratios."]):
        doc = {"sentences": [{"page": 2, "text": t} for t in sentences]}
        assert table_checks(reg, doc, None, None)["flags"] == [], sentences
    other = {"sentences": [{"page": 2, "text": "Table 2 reports marginal effects; odds ratios are in Appendix Table A3."}]}
    assert table_checks(reg, other, None, None)["n_flags"] == 1                # the ratios are another table's
    logistic = {**reg, "title": "Logistic regression of employment",
                "table": {**reg["table"], "rows": [_row("Training", "1.523**", se=["(0.287)"])]}}
    assert table_checks(logistic, None, None, None)["flags"] == []              # only positive estimates: maybe ratios


def test_sixth_round_identifiers_physical_weight_and_rates_in_notes():
    """The fifth re-check: tables labelled S2, 2A, 3.1, A.2 or II named in the text; "Table 2.1" is not Table 2;
    physical weight is not weighting; rate words elsewhere in a note leave n/N cells checked; n (%) above 100 is a
    flag; a negative constant shows log-odds; silent skips get reasons."""
    def cell(raw: str) -> dict:
        first = raw.split()[0].replace(",", "") if raw else ""
        try:
            v = float(first.split("/")[0])
        except ValueError:
            v = None
        return {"raw": raw, "value": v, "decimals": 0}

    def reg(label: str, rows=None, title="Estimates", note="Standard errors in parentheses. * p<0.1, ** p<0.05, "
                                                            "*** p<0.01.") -> dict:
        return {"label": label, "page": 2, "title": title, "note": note, "table": {
            "classification": "regression", "layout": "columns", "columns": ["(1)"],
            "rows": rows or [_row("Training", "0.300***", se=["(0.130)"])]}}
    for label in ("Table S2", "Table 2A", "Table B2", "Table 3.1", "Table A.2", "Table II"):
        ident = label.split(" ", 1)[1]
        doc = {"sentences": [{"page": 2, "text": f"Table {ident} reports odds ratios."}]}
        assert table_checks(reg(label), doc, None, None)["flags"] == [], label
        assert table_checks(reg(label), None, None, None)["n_flags"] == 1, label   # without the sentence: checked
    other = {"sentences": [{"page": 2, "text": "Table 2.1 reports odds ratios."}]}
    assert table_checks(reg("Table 2"), other, None, None)["n_flags"] == 1          # Table 2.1 is another table
    logit = reg("Table 2", title="Logistic regression of employment",
                rows=[_row("Training", "1.523**", se=["(0.287)"]), _row("Constant", "-2.10***", se=["(0.30)"])])
    assert not any("odds ratios" in x for x in table_checks(logit, None, None, None)["skipped"])  # log-odds

    def npct(note="", rows=(("Female, n (%)", ("97 (40.0)",)),), cols=("All (N = 200)",), title="") -> dict:
        return {"label": "Table 1", "page": 1, "note": note, "title": title, "table": {
            "classification": "descriptive", "layout": "columns", "columns": list(cols),
            "rows": [{"label": lab, "kind": "value", "values": [cell(x) for x in vals]} for lab, vals in rows]}}
    female = {"columns": [{"name": "female", "kind": "binary", "n_unique": 2, "n_missing": 0, "stats": {}}]}
    wt = {"variables": [{"name": "female", "label": "female"}]}
    for note in ("Height and weight were measured.", "BMI = weight/height².", "Mean weight was 72 kg.",
                 "Body mass index (weight in kg / height in m²).", "Agreement used weighted kappa.",
                 "The index weights items equally."):
        assert len(table_checks(npct(note=note), None, wt, female)["flags"]) == 1, note   # not weighting
    slash = npct(rows=(("Readmitted, n/N (%)", ("30/190 (12.0)",)),), cols=("Treatment",))
    assert _typo(table_checks(slash, None, {}, None))                     # planted: 30/190 is 15.8%
    for note in ("P values were adjusted for multiple comparisons.", "Estimated with chi-square tests.",
                 "Response probability was low."):
        assert _typo(table_checks({**slash, "note": note}, None, {}, None)), note
    for label in ("Response rate, n/N (%)", "Changed job, n/N (%)"):
        t = npct(rows=((label, ("30/190 (12.0)",)),), cols=("Treatment",))
        assert _typo(table_checks(t, None, {}, None)), label              # still k / N
    km = {**slash, "note": "Percentages are Kaplan–Meier estimates."}
    assert table_checks(km, None, {}, None)["flags"] == []
    over = npct(rows=(("Smoker, n (%)", ("30 (112.0)",)),))
    assert [f["severity"] for f in table_checks(over, None, {}, None)["flags"]] == ["flag"]   # above 100%
    balanced = npct(rows=(("Female, n (%)", ("50 (50.0)", "50 (50.0)")),), cols=("A (N = 100)", "B (N = 100)"))
    assert table_checks(balanced, None, {}, None)["n_checked"] == 2                # consistent either way: checked
    big = npct(rows=(("Smoker, n (%)", ("230 (12.0)",)),))
    assert any("larger than its N" in x for x in table_checks(big, None, {}, None)["skipped"])
    rev = npct(rows=(("Readmitted, n/N (%)", ("190/30 (15.8)",)),), cols=("Treatment",))
    assert any("larger than its N" in x for x in table_checks(rev, None, {}, None)["skipped"])
    euro = npct(rows=(("Readmitted, n/N (%)", ("1.234/5.678 (21.7)",)),), cols=("Treatment",))
    assert table_checks(euro, None, {}, None)["n_checked"] == 1                    # 1234/5678 = 21.7%
    jama = npct(cols=("Control (N = 200) No. (%)",), rows=(("Female", ("97 (48.5)",)),))
    assert table_checks(jama, None, {}, None)["n_checked"] == 1
    kids = {"label": "Table 1", "page": 1, "note": "", "title": "", "table": {
        "classification": "descriptive", "layout": "columns", "columns": ["All (N = 200)"],
        "rows": [_row("Number of children", "2.1"), {"label": "Female, n (%)", "kind": "value", "values": [cell("97 (48.5)")]}]}}
    assert table_checks(kids, None, {}, None)["n_checked"] == 1                    # "Number of children 2.1" is no N
    nolevel = reg("Table 2", rows=[_row("Training", "0.600***", se=["(0.100)"])],
                  note="Standard errors in parentheses. * p<.05, ** p<.01.")
    res = table_checks(nolevel, None, None, None)
    assert res["n_flags"] == 0 and "defines no level" in res["flags"][0]["text"]


def test_seventh_round_only_arithmetic_is_a_flag():
    """Flags are arithmetic that holds whoever was counted (ranges, impossible stars, n/N cells, an n (%) row over
    100%); every finding that depends on which N a percentage or mean is of is a note, with data or without."""
    def cell(raw: str) -> dict:
        first = raw.split()[0].replace(",", "") if raw else ""
        try:
            v = float(first.strip("()").split("/")[0])
        except ValueError:
            v = None
        return {"raw": raw, "value": v, "decimals": 0}

    def tab(rows, cols=("Control (N = 200)", "Treatment (N = 180)"), note="", title="") -> dict:
        return {"label": "Table 2", "page": 1, "note": note, "title": title, "table": {
            "classification": "descriptive", "layout": "columns", "columns": list(cols),
            "rows": [{"label": lab, "kind": "value", "values": [cell(x) for x in vals]} for lab, vals in rows]}}
    smoker = {"columns": [{"name": "smoker", "kind": "binary", "n_unique": 2, "n_missing": 0, "stats": {}}]}
    wt = {"variables": [{"name": "smoker", "label": "smoker"}]}
    for note in ("Percentages use NHANES examination (MEC) weights; counts are unweighted.", "Statistics use weights.",
                 "We weight the estimates to national population totals.", "Percentages are adjusted for age and sex."):
        res = table_checks(tab([("Smoker, n (%)", ("30 (12.4)", "27 (13.1)"))], note=note), None, wt, smoker)
        assert res["n_flags"] == 0, (note, res["flags"])
    res = table_checks(tab([("Smoker, n (%)", ("30 (12.4)", "27 (13.1)"))], title="Age-adjusted prevalence of smoking"),
                       None, wt, smoker)
    assert res["n_flags"] == 0
    heading = ("Control (N = 200), n (%)", "Treatment (N = 180), n (%)")
    for label, vals in (("CD4 count, cells/µL", ("350 (180)", "340 (175)")), ("Daily steps", ("6540 (2310)", "6400 (2200)")),
                        ("Total cholesterol", ("195 (138)", "190 (130)"))):
        assert table_checks(tab([(label, vals)], cols=heading), None, {}, None)["n_flags"] == 0, label
    split = tab([("Female, n (%)", ("100", "(150.0)", "90", "(50.0)"))],
                cols=("Control (N = 200)", "Control (N = 200)", "Treatment (N = 180)", "Treatment (N = 180)"))
    f = table_checks(split, None, {}, None)["flags"]
    assert [(x["kind"], x["severity"], x["col_index"]) for x in f] == [("percent", "flag", 0)], f
    head_split = tab([("Female", ("100", "(150.0)", "90", "(50.0)"))], cols=heading[:1] * 2 + heading[1:] * 2)
    res = table_checks(head_split, None, {}, None)                              # only the heading says n (%):
    assert res["n_flags"] == 0 and any("measurements" in x for x in res["skipped"])   # over 100 is a measurement
    for label, raw in (("Income (% of poverty line)", "182.4"), ("Percent predicted FEV1", "102.3"),
                       ("Vaccination coverage (%)", "103.5")):
        assert table_checks(tab([(label, (raw, raw))]), None, {}, None)["n_flags"] == 0, label
    frac = tab([("Readmitted, n/N (%)", ("10.5/200 (5.3)", "12/180 (6.7)"))], cols=("Control", "Treatment"))
    res = table_checks(frac, None, {}, None)
    assert res["n_flags"] == 0 and any("fractional" in x for x in res["skipped"])
    rowpct = tab([("Smoker, n (%)", ("195 (3.8)", "4952 (96.2)"))], cols=("A (N = 207)", "B (N = 5259)"))
    res = table_checks(rowpct, None, {}, None)
    assert res["flags"] == [] and any("row percentages" in x for x in res["skipped"])
    once = tab([("Hypertension", ("30 (12.0)", "40 (22.2)"))], cols=heading)
    texts = [x["text"] for x in table_checks(once, None, {}, None)["flags"]]
    assert texts and all(t.count("Found only because") == 1 for t in texts)

    def reg(note: str, rows, label="Table 2", title="Estimates") -> dict:
        return {"label": label, "page": 2, "title": title, "note": note, "table": {
            "classification": "regression", "layout": "columns", "columns": ["(1)"], "rows": rows}}
    se = "Standard errors in parentheses. "
    assert table_checks(reg(se + "* p<0.05.", [_row("x", "0.300**", se=["(0.110)"])]), None, None, None)["n_flags"] == 0
    assert table_checks(reg(se + "* p<0.10.", [_row("x", "0.300**", se=["(0.140)"])]), None, None, None)["n_flags"] == 0
    assert table_checks(reg(se + "* p<0.05.", [_row("x", "0.500***", se=["(0.150)"])]), None, None, None)["n_flags"] == 0
    assert table_checks(reg(se + "* p<0.05.", [_row("x", "0.200**", se=["(0.150)"])]), None, None, None)["n_flags"] == 1
    plain = [_row("Training", "0.300***", se=["(0.130)"])]
    for label, sentence in (("Table S2", "Tables S1–S3 report odds ratios."), ("Table A3", "Appendix Tables A1–A4 report odds ratios."),
                            ("Table 3", "Tables 2 through 4 report odds ratios."), ("Table A2", "Table A-2 reports odds ratios.")):
        doc = {"sentences": [{"page": 2, "text": sentence}]}
        assert table_checks(reg(se + "* p<0.1, ** p<0.05, *** p<0.01.", plain, label=label), doc, None, None)["flags"] == [], label
    appendix = {"sentences": [{"page": 2, "text": "Appendix Table 2 reports odds ratios."}]}
    assert table_checks(reg(se + "* p<0.1, ** p<0.05, *** p<0.01.", plain), appendix, None, None)["n_flags"] == 1
    logit = reg(se + "Logit estimates, as in Table 1. * p<0.1, ** p<0.05, *** p<0.01.",
                [_row("Training", "1.523**", se=["(0.287)"])], label="Table 4")
    assert table_checks(logit, None, None, None)["flags"] == []                  # positive estimates of a logit


def test_eighth_round_what_is_under_the_coefficients_and_measurements_under_n_pct():
    """The seventh re-check: "above 100%" only for rows whose own label says n (%); t statistics or p-values under the
    coefficients said in other words (or shown by the numbers); confidence-level legends; physical weight never
    downgrades an n/N flag, while weighting or valid-percent wording anywhere in the note does; binary means printed
    in percent; an SD limit that depends on another row's N; Lancet decimals and brackets."""
    def cell(raw: str) -> dict:
        first = raw.split()[0].replace(",", "") if raw else ""
        try:
            v = float(first.strip("()[]").split("/")[0].replace("·", "."))
        except ValueError:
            v = None
        return {"raw": raw, "value": v, "decimals": 0}

    def tab(rows, cols=("Control (N = 200)", "Control (N = 200)", "Treatment (N = 180)", "Treatment (N = 180)"),
            note="", title="") -> dict:
        return {"label": "Table 1", "page": 1, "note": note, "title": title, "table": {
            "classification": "descriptive", "layout": "columns", "columns": list(cols),
            "rows": [{"label": lab, "kind": "value", "values": [cell(x) for x in vals]} for lab, vals in rows]}}
    for note in ("Values are n (%) or mean (standard deviation).", "Values are n (%) or mean (s.d.).",
                 "n (%) or M (SD).", "n (%) or median (IQR).", "n (%) or mean ± SD."):
        t = tab([("Income (% of poverty line)", ("185", "(120)", "176", "(110)"))], note=note)
        assert table_checks(t, None, {}, None)["n_flags"] == 0, note

    se_rows = [_row("Training", "0.180**", "0.170**", se=["(2.25)", "(2.10)"])]

    def reg(note="* p<0.1, ** p<0.05, *** p<0.01.", title="Estimates", rows=None, label="Table 3") -> dict:
        return {"label": label, "page": 2, "title": title, "note": note, "table": {
            "classification": "regression", "layout": "columns", "columns": ["(1)", "(2)"], "rows": rows or se_rows}}
    for kw in ({"note": "t statistics are reported below the estimates. * p<0.1, ** p<0.05, *** p<0.01."},
               {"note": "Probability values in parentheses. * p<0.1, ** p<0.05, *** p<0.01."},
               {"title": "Earnings regressions (p-values in parentheses)"},
               {"rows": [_row("Training", "0.180**", "0.170**", se=["[2.25]", "[2.10]"])],
                "note": "t-statistics in brackets. * p<0.1, ** p<0.05, *** p<0.01."}):
        assert table_checks(reg(**kw), None, None, None)["n_flags"] == 0, kw
    body = {"sentences": [{"page": 2, "text": "Table 3 reports the estimates, with t-statistics in parentheses."}]}
    assert table_checks(reg(), body, None, None)["n_flags"] == 0
    assert table_checks(reg(), None, None, None)["n_flags"] == 0          # every starred estimate < the number under it
    conf = reg(note="Standard errors in parentheses. Significantly different from zero at the 90% (*), 95% (**) and "
                    "99% (***) confidence levels.", rows=[_row("Training", "0.180***", se=["(0.100)"])], label="Table 6")
    res = table_checks(conf, None, None, None)
    assert res["n_flags"] == 1 and "p<0.01" in res["checks"][0]                # z = 1.8 cannot give ***

    slash = tab([("Readmitted, n/N (%)", ("30/190 (12.0)",))], cols=("Treatment",))
    for kw in ({"rows": [("Low birth weight, n/N (%)", ("30/190 (12.0)",))]}, {"title": "Outcomes by birth weight category"},
               {"rows": [("Estimated GFR < 60, n/N (%)", ("30/190 (12.0)",))]},
               {"note": "Percentages are of patients with a recorded weight."}):
        t = tab(**{"rows": [("Readmitted, n/N (%)", ("30/190 (12.0)",))], "cols": ("Treatment",), **kw})
        assert _typo(table_checks(t, None, {}, None)), kw              # planted, not weighting
    for note in ("Numbers are unweighted.", "All estimates use MEC examination weights.", "Valid percentages are shown.",
                 "Percentages exclude missing values.", "Estimates account for oversampling."):
        res = table_checks({**slash, "note": note}, None, {}, None)
        assert res["n_flags"] == 0 and (res["flags"] or any("weighted" in x for x in res["skipped"])), note
    women = tab([("Pregnant, n/N (% of women)", ("10/200 (10.0)",))], cols=("Treatment",))
    assert table_checks(women, None, {}, None)["n_flags"] == 0
    frac = tab([("Readmitted, n/N (%)", ("10.125/200 (5.1)",))], cols=("Treatment",))
    assert any("fractional" in x for x in table_checks(frac, None, {}, None)["skipped"])
    lancet = tab([("Smoker, n (%)", ("30 (15·0)",)), ("Diabetes, n (%)", ("40 [20.0]",))], cols=("All (N = 200)",))
    assert table_checks(lancet, None, {}, None)["n_checked"] == 2

    summ = {"label": "Table 2", "page": 1, "note": "Means of binary variables are shown in percent.", "table": {
        "classification": "descriptive", "layout": "statistics_in_columns", "columns": ["Mean", "SD", "Min", "Max"],
        "column_stats": ["mean", "sd", "min", "max"],
        "rows": [_row("Female", "48.5", "50.0", "0", "1"), _row("Treated", ".50", ".53", "0", "1"),
                 _row("Observations", "400")]}}
    res = table_checks(summ, None, {}, None)
    assert res["n_flags"] == 0, res["flags"]                                   # percent means; a row with few cases


def test_ninth_round_physical_weight_explicit_wording_and_level_legends():
    """The eighth re-check: physical weight never makes a table weighted; a note that says "standard errors" beats the
    numeric heuristic; the percent-mean exemption only when the percent reading fits; imputed or representative
    percentages are notes; "(t statistics)" in a caption or heading; "90%, 95%, 99% levels" legends; n/N flags that
    words about responders, p-values or other tables do not soften; Lancet and bracketed n/N cells."""
    def cell(raw: str) -> dict:
        first = raw.split()[0].replace(",", "") if raw else ""
        try:
            v = float(first.strip("()[]").split("/")[0].replace("·", "."))
        except ValueError:
            v = None
        return {"raw": raw, "value": v, "decimals": 0}

    def nn(note="", title="", label="Readmitted, n/N (%)", cells=("30/190 (12.0)",), cols=("Treatment",)) -> dict:
        return {"label": "Table 1", "page": 1, "note": note, "title": title, "table": {
            "classification": "descriptive", "layout": "columns", "columns": list(cols),
            "rows": [{"label": label, "kind": "value", "values": [cell(x) for x in cells]}]}}
    for note in ("Patients with body weights over 150 kg were excluded.", "Weight data were missing for 12 participants.",
                 "Infants with birth weights below 500 g were excluded.", "Children with weights below the 3rd centile were referred."):
        assert _typo(table_checks(nn(note=note), None, {}, None)), note        # planted, and not weighted
    assert _typo(table_checks(nn(title="Characteristics of infants with birth weights under 1500 g"), None, {}, None))
    for label in ("Responded, n/N (%)", "Answered all items, n/N (%)", "Non-response at 12 months, n/N (%)"):
        assert _typo(table_checks(nn(label=label), None, {}, None)), label
    for note in ("There were no missing values.", "P values are age-adjusted.", "Data are n/N (% of patients).",
                 "Multivariable-adjusted hazard ratios are shown in Table 3."):
        assert _typo(table_checks(nn(note=note), None, {}, None)), note
    for note in ("Values are averaged over 20 multiply imputed datasets.", "Percentages are representative of the US adult "
                 "population.", "Percentages are design-corrected.", "Percentages reflect sampling probabilities."):
        assert table_checks(nn(note=note), None, {}, None)["n_flags"] == 0, note
    for cells in (("30/190 (12·0)",), ("30/190 [12.0]",)):
        assert _typo(table_checks(nn(cells=cells), None, {}, None)), cells

    def reg(note, rows, title="Estimates", cols=("(1)", "(2)")) -> dict:
        return {"label": "Table 3", "page": 2, "title": title, "note": note, "table": {
            "classification": "regression", "layout": "columns", "columns": list(cols), "rows": rows}}
    one = [_row("Training", "0.12*", "0.05", se=["(0.15)", "(0.10)"])]
    assert table_checks(reg("Standard errors in parentheses. * p<0.10, ** p<0.05, *** p<0.01.", one), None, None, None)["n_flags"] == 1
    tstats = [_row("Training", "2.639**", "2.683***", se=["(2.25)", "(6.83)"])]
    assert table_checks(reg("* p<0.10.", tstats, title="Table 3. OLS estimates (t statistics)"), None, None, None)["n_flags"] == 0
    assert table_checks(reg("* p<0.10.", tstats, cols=("Coef. (t-stat)", "Coef. (t-stat)")), None, None, None)["n_flags"] == 0
    brk = [_row("Training", "2.639**", "2.683***", se=["[2.25]", "[6.83]"])]
    assert table_checks(reg("t statistics in parentheses. * p<0.10, ** p<0.05, *** p<0.01.", brk), None, None, None)["n_flags"] == 0
    se_paren = [_row("Training", "0.180**", "0.300***", se=["(0.100)", "(0.090)"])]
    res = table_checks(reg("p-values in brackets. * p<0.10, ** p<0.05, *** p<0.01.", se_paren), None, None, None)
    assert res["n_flags"] == 0 and res["flags"]                                  # nothing says "standard errors": notes
    planted = [_row("Training", "0.100**", se=["(0.100)"])]
    for legend in ("*, **, *** significant at the 90%, 95% and 99% levels.",
                   "*** significant at 99%, ** significant at 95%, * significant at 90%.",
                   "* 90% confidence; ** 95% confidence; *** 99% confidence."):
        res = table_checks(reg("Standard errors in parentheses. " + legend, planted, cols=("(1)",)), None, None, None)
        assert res["n_flags"] == 1 and "p<0.99" not in str(res), legend
    partial = [_row("Training", "0.270***", "0.250**", se=["(0.100)", "(0.100)"])]
    res = table_checks(reg("Standard errors in parentheses. * Statistically significant at the 95% level.", partial), None, None, None)
    assert res["n_flags"] == 0 and all("defines no level" in f["text"] for f in res["flags"])   # undefined levels: notes

    summ = {"label": "Table 2", "page": 1, "note": "", "table": {
        "classification": "descriptive", "layout": "statistics_in_columns", "columns": ["Mean", "SD", "Min", "Max", "N"],
        "column_stats": ["mean", "sd", "min", "max", "count"], "rows": [_row("Urban", "98.0", "0.30", "0.00", "0.50", "400")]}}
    assert table_checks(summ, None, {}, None)["n_flags"] >= 1                     # 0.98 is above the max of 0.50


def test_tenth_round_the_subject_decides_what_is_under_the_coefficients():
    """The ninth re-check: "t-statistics based on standard errors … in parentheses" is t statistics; "(by SES group)",
    "(two-sided p-values)" in a legend or "(p-value < 0.01)" in the text say nothing about the parentheses; "Coef. (t)"
    is t statistics; n/N mismatches are notes."""
    def reg(note, rows, title="Estimates", cols=("(1)", "(2)"), label="Table 1") -> dict:
        return {"label": label, "page": 2, "title": title, "note": note, "table": {
            "classification": "regression", "layout": "columns", "columns": list(cols), "rows": rows}}
    legend = " * p<0.10, ** p<0.05, *** p<0.01."
    tstats = [_row("Size", "0.023***", "0.015**", se=["(3.45)", "(2.10)"])]
    for note in ("t-statistics based on standard errors clustered by firm are reported in parentheses.",
                 "Robust t-statistics, computed from standard errors clustered by firm, in parentheses.",
                 "Numbers in parentheses are not standard errors but t-statistics."):
        assert table_checks(reg(note + legend, tstats), None, None, None)["n_flags"] == 0, note
    assert table_checks(reg("* p<0.10.", tstats, cols=("Coef. (t)", "Coef. (t)")), None, None, None)["n_flags"] == 0
    planted = [_row("Treatment", "0.100***", "0.090", se=["(0.100)", "(0.080)"])]
    for kw in ({"title": "Test scores (by SES group)"}, {"title": "Estimates (SE Asia sample)"},
               {"note": "Standard errors in parentheses. * p<0.10, ** p<0.05, *** p<0.01 (two-sided p-values)."}):
        t = reg(kw.get("note", "Standard errors in parentheses." + legend), planted, title=kw.get("title", "Estimates"))
        assert table_checks(t, None, None, None)["n_flags"] == 1, kw            # still standard errors: checked
    body = {"sentences": [{"page": 2, "text": "As Table 1 shows, the effect is large (p-value < 0.01)."}]}
    assert table_checks(reg("Standard errors in parentheses." + legend, planted), body, None, None)["n_flags"] == 1

    def cell(raw):
        return {"raw": raw, "value": float(raw.split("/")[0]), "decimals": 0}
    nn = {"label": "Table 2", "page": 1, "note": "", "title": "", "table": {"classification": "descriptive",
          "layout": "columns", "columns": ["Treatment"],
          "rows": [{"label": "Readmitted, n/N (%)", "kind": "value", "values": [cell("30/190 (12.0)")]}]}}
    res = table_checks(nn, None, {}, None)
    assert res["n_flags"] == 0 and _typo(res)                                    # a note: never a flag
    for note in ("Percentages are weighted (birth weight from records).", "Percentages were estimated from a multilevel model.",
                 "Missing data were imputed by chained equations.", "Estimates are representative of US adults.",
                 "Percentages are of those with complete data."):
        res = table_checks({**nn, "note": note}, None, {}, None)
        assert res["n_flags"] == 0 and not _typo(res), note                      # weighted skip, or a note quoting it


def test_eleventh_round_mixed_statements_are_ambiguous():
    """The tenth re-check: a note naming standard errors and t statistics for the parentheses is ambiguous (notes at
    most); t-statistic wording in captions and headings counts; a time index "(t)" does not; interval legends are read;
    a star level the legend does not define is a note."""
    def reg(note, rows, title="Estimates", cols=("(1)", "(2)")) -> dict:
        return {"label": "Table 1", "page": 2, "title": title, "note": note, "table": {
            "classification": "regression", "layout": "columns", "columns": list(cols), "rows": rows}}
    legend = " * p<0.10, ** p<0.05, *** p<0.01."
    tstats = [_row("Size", "0.120***", "2.639**", se=["(4.50)", "(2.25)"])]
    for note in ("Standard errors are clustered by firm and t-statistics are reported in parentheses.",
                 "Using standard errors clustered by firm, t-statistics are reported in parentheses.",
                 "Standard errors clustered by firm, t-statistics in parentheses.",
                 "With standard errors clustered by firm, the numbers in parentheses are t-statistics.",
                 "With clustered standard errors, t-values in parentheses."):
        assert table_checks(reg(note + legend, tstats), None, None, None)["n_flags"] == 0, note
    for title in ("OLS estimates (t-statistics clustered by firm)", "OLS estimates (t-stat.)", "OLS estimates (|t|)",
                  "OLS estimates with t-statistics", "Coefficients and t-statistics", "Probit (z-scores)"):
        assert table_checks(reg("* p<0.10.", tstats, title=title), None, None, None)["n_flags"] == 0, title
    planted = [_row("Wage", "0.100***", "0.090", se=["(0.100)", "(0.080)"])]
    for kw in ({"title": "Wages at time (t)"}, {"cols": ("log wage (t)", "log wage (t)")}, {"title": "Exports (SE Asia sample)"},
               {"title": "Returns to schooling (z-scores of earnings)"}, {"title": "Effects (t-test sample)"}):
        t = reg("Standard errors in parentheses." + legend, planted, title=kw.get("title", "Estimates"),
                cols=kw.get("cols", ("(1)", "(2)")))
        assert table_checks(t, None, None, None)["n_flags"] == 1, kw            # still standard errors: checked
    for lg in ("*0.01<p<0.05, **0.001<p<0.01, ***p<0.001.", "* 0.05 > p > 0.01; ** 0.01 > p > 0.001; *** p < 0.001."):
        ok = [_row("x", "0.220*", "0.350***", se=["(0.100)", "(0.100)"])]
        assert table_checks(reg("Standard errors in parentheses. " + lg, ok), None, None, None)["flags"] == [], lg
    only3 = [_row("x", "0.220*", se=["(0.100)"])]
    res = table_checks(reg("Standard errors in parentheses. *** p < 0.001.", only3, cols=("(1)",)), None, None, None)
    assert res["n_flags"] == 0 and "defines no level" in res["flags"][0]["text"]


def test_twelfth_round_star_flags_need_a_standard_error_statement():
    """The eleventh re-check: a star finding is a flag only when the table's own text says the numbers under the
    coefficients are standard errors (and names nothing else); otherwise it is a note. Outcomes named "z-score" are
    not statistics; negated or set-aside t mentions do not count; a bare "(z)" or "Probit (z)" is z statistics; a dagger
    the legend does not define is no star; interval legends with "P", "p-value" or "between"."""
    def reg(note, rows, title="Estimates", cols=("(1)", "(2)")) -> dict:
        return {"label": "Table 3", "page": 2, "title": title, "note": note, "table": {
            "classification": "regression", "layout": "columns", "columns": list(cols), "rows": rows}}
    legend = " * p<0.10, ** p<0.05, *** p<0.01."
    planted = [_row("x", "0.100***", "0.300***", se=["(0.100)", "(0.100)"])]   # 0.100*** is impossible; 0.300*** fits
    res = table_checks(reg(legend.strip(), planted), None, None, None)
    assert res["n_flags"] == 0 and res["flags"]                                  # nothing says "standard errors"
    assert table_checks(reg("Standard errors in parentheses." + legend, planted), None, None, None)["n_flags"] == 1
    for title in ("Associations with BMI z-score", "Reading z-scores", "OLS estimates (standard errors, not t-statistics)",
                  "OLS estimates (standard errors in parentheses; t-statistics in brackets)"):
        assert table_checks(reg("Standard errors in parentheses." + legend, planted, title=title), None, None, None)["n_flags"] == 1, title
    for note in ("Standard errors in parentheses (not t-statistics).", "Robust standard errors in parentheses "
                 "(t-statistics available on request).", "Outcomes are standardized (z-scores). Standard errors in parentheses."):
        assert table_checks(reg(note + legend, planted), None, None, None)["n_flags"] == 1, note
    tstats = [_row("x", "0.120***", "2.639**", se=["(4.50)", "(2.25)"])]
    for title in ("Probit (z)", "Probit marginal effects (Z)", "OLS regressions (t)", "Tobit (z)"):
        assert table_checks(reg(legend.strip(), tstats, title=title), None, None, None)["n_flags"] == 0, title
    for note in ("Robust t-statistics clustered by firm.", "Absolute t-statistics.", "Numbers in parentheses are not standard errors.",
                 "z-statistics in parentheses are based on standard errors clustered by firm."):
        assert table_checks(reg(note + legend, tstats), None, None, None)["n_flags"] == 0, note
    dag = [_row("x", "0.050†", se=["(0.100)"])]
    assert table_checks(reg("Standard errors in parentheses. † Coefficient multiplied by 100." + legend, dag,
                            cols=("(1)",)), None, None, None)["flags"] == []
    ok = [_row("x", "0.220*", "0.350***", se=["(0.100)", "(0.100)"])]
    for lg in ("*0.01<P<0.05, **0.001<P<0.01, ***P<0.001.", "* p between 0.01 and 0.05, ** p between 0.001 and 0.01, *** p < 0.001."):
        assert table_checks(reg("Standard errors in parentheses. " + lg, ok), None, None, None)["flags"] == [], lg


def test_gate_recheck_stars_said_to_test_another_hypothesis_and_tables_named_to_compare():
    """The Phase 6 gate re-check: other wordings of a test against one or against another column (in the note, the
    caption or a sentence naming the table) make star findings notes; a table named only to compare with is not
    described by the sentence; brackets after "mean" are the means' standard errors."""
    def reg(note, title="Table 2. Training and earnings", label="Table 2", rows=None) -> dict:
        return {"label": label, "page": 2, "title": title, "note": note, "table": {
            "classification": "regression", "layout": "columns", "columns": ["(1)", "(2)"],
            "rows": rows or [_row("Training", "0.300***", "0.020***", se=["(0.100)", "(0.015)"])]}}
    legend = " * p<0.10, ** p<0.05, *** p<0.01."
    base = "Robust standard errors in parentheses." + legend
    assert table_checks(reg(base), None, None, None)["n_flags"] == 1          # the control: 0.020 / 0.015 = 1.33
    for wording in ("Stars refer to a test of H0: beta = 1.", "Stars refer to tests that the coefficient is one.",
                    "Stars test whether the elasticity equals one.",
                    "Stars indicate whether the estimate differs significantly from column (1).",
                    "Significance stars refer to a test of equality with the estimate in column (1).",
                    "Stars mark estimates significantly different from the coefficient in column (1).",
                    "Stars denote significance of tests against column 1 estimates.",
                    "Stars indicate significant differences between groups."):
        res = table_checks(reg(base + " " + wording), None, None, None)
        assert res["n_flags"] == 0 and any("not rest on a two-sided test" in f["text"] for f in res["flags"]), wording
    # Not a statement about the stars: a column comparison in a sentence with no stars, significance or tests
    assert table_checks(reg(base + " Column (2) adds controls relative to column (1)."), None, None, None)["n_flags"] == 1
    # The same statements in the paper's text, in a sentence that names the table
    for sentence in ("In Table 2, stars indicate the significance of the difference from column 1.",
                     "Throughout Table 2, stars denote tests of the hypothesis that the coefficient equals one."):
        doc = {"sentences": [{"text": sentence, "page": 1}]}
        assert table_checks(reg(base), doc, None, None)["n_flags"] == 0, sentence
    doc = {"sentences": [{"text": "In Table 3, stars indicate the significance of the difference from column 1.", "page": 1}]}
    assert table_checks(reg(base), doc, None, None)["n_flags"] == 1          # about another table
    # A flag's possible explanations name a test against another value
    flag = next(f for f in table_checks(reg(base), None, None, None)["flags"] if f["severity"] == "flag")
    assert "a test against a value other than zero" in flag["text"]
    # Means with their standard errors: stars beside means test something else
    for title in ("Table 2. Earnings by group, Mean (S.E.)", "Table 2. Earnings by group, means (standard errors)"):
        assert table_checks(reg(legend.strip(), title=title), None, None, None)["n_flags"] == 0, title
    note = "Means with standard errors in parentheses. Stars indicate significant differences between groups." + legend
    assert table_checks(reg(note), None, None, None)["n_flags"] == 0
    # Table 5 prints t statistics and its note has only the legend; the text describes Table 6, comparing with Table 5
    t5 = [_row("Training", "0.097***", "0.120***", se=["(3.73)", "(4.10)"])]
    for sentence in ("Table 6 reports standard errors in parentheses, and its estimates are larger than those in Table 5.",
                     "Compared with the estimates in Table 5, those in Table 6 are larger; standard errors are in parentheses.",
                     "Table 6 differs from Table 5 in that it reports standard errors in parentheses.",
                     "Unlike Table 5, Table 6 reports standard errors in parentheses."):
        doc = {"sentences": [{"text": sentence, "page": 1}]}
        res = table_checks(reg(legend.strip(), title="Table 5. Earnings", label="Table 5", rows=t5), doc, None, None)
        assert res["n_flags"] == 0, sentence
    doc = {"sentences": [{"text": "Table 5 reports standard errors in parentheses.", "page": 1}]}
    assert table_checks(reg(legend.strip(), title="Table 5. Earnings", label="Table 5", rows=t5), doc, None, None)["n_flags"] > 0


def test_gate_recheck_two_ordinary_sentences_keep_real_flags_and_clauses_belong_to_their_table():
    """The second gate re-check: a results sentence is not a statement about the stars unless the stars are its subject;
    a row's mean is not the table's estimates; "is one of" is not a test against one; a contrast stops at a verb; in a
    sentence naming two tables, each clause belongs to the table it names."""
    def reg(note, label="Table 2", rows=None) -> dict:
        return {"label": label, "page": 2, "title": f"{label}. Training and earnings", "note": note, "table": {
            "classification": "regression", "layout": "columns", "columns": ["(1)", "(2)"],
            "rows": rows or [_row("Training", "0.300***", "0.020***", se=["(0.100)", "(0.015)"])]}}
    legend = " * p<0.10, ** p<0.05, *** p<0.01."
    base = "Robust standard errors in parentheses."
    keep = ["Column (2) tests robustness by adding controls relative to column (1).",
            "Mean (SE) of the dependent variable in the control group is in the bottom row.",
            "Means and standard errors of the dependent variable are reported at the bottom."]
    for extra in keep:
        assert table_checks(reg(base + " " + extra + legend), None, None, None)["n_flags"] == 1, extra
    for body in ("In Table 2, the training coefficient falls by half relative to column (1) but remains significant.",
                 "In Table 2, the coefficient in column (2) remains significant compared with column (1).",
                 "Table 2 shows significant differences between groups in weekly earnings.",
                 "In Table 2 we ask whether the training effect is one of the main drivers of earnings growth."):
        assert table_checks(reg(base + legend), {"sentences": [{"text": body, "page": 1}]}, None, None)["n_flags"] == 1, body
    for extra in ("Stars denote rejection of the null that the coefficient is one.",
                  "For the stars, the null hypothesis is that the coefficient equals one.",
                  "Stars denote the test that the coefficients in columns (1) and (2) are equal.",
                  "Stars denote p-values from tests of equality across treatment arms.",
                  "Stars indicate rejection of a unit elasticity."):
        assert table_checks(reg(base + " " + extra + legend), None, None, None)["n_flags"] == 0, extra
    assert table_checks(reg("Note: Means (standard errors in parentheses)." + legend), None, None, None)["n_flags"] == 0
    # Table 5 prints t statistics; Table 6's sentence compares with it
    t5 = [_row("Training", "0.097***", "0.120***", se=["(3.73)", "(4.10)"])]
    for sentence in ("In comparison with Table 5, Table 6 reports standard errors in parentheses.",
                     "Relative to the main baseline results reported in Table 5, Table 6 reports standard errors in parentheses.",
                     "Table 6 (versus Table 5) reports standard errors in parentheses.",
                     "While Table 5 reports t-statistics, Table 6 reports standard errors in parentheses."):
        doc = {"sentences": [{"text": sentence, "page": 1}]}
        assert table_checks(reg(legend.strip(), label="Table 5", rows=t5), doc, None, None)["n_flags"] == 0, sentence
        t6 = table_checks(reg(legend.strip(), label="Table 6"), doc, None, None)
        assert t6["n_flags"] == 1, sentence                                   # Table 6's own statement still counts
    for sentence in ("Rather than t-statistics, Table 5 reports standard errors in parentheses.",
                     "The numbers in parentheses are standard errors rather than t statistics in Table 5."):
        doc = {"sentences": [{"text": sentence, "page": 1}]}
        assert table_checks(reg(legend.strip(), label="Table 5", rows=t5), doc, None, None)["n_flags"] > 0, sentence
