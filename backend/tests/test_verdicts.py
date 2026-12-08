"""Two verdicts per value: the numeric match, and whether the reproduction reaches the same conclusion (sign,
significance band from the table's own legend, relative size), with robustness across decision variants."""
from __future__ import annotations

import time

from app.services.papers.verdicts import conclusion_summary, legend_from, significance_legend, stars_for, value_checks

CONV = [{"stars": 1, "p": 0.10}, {"stars": 2, "p": 0.05}, {"stars": 3, "p": 0.01}]


def test_legends_are_read_in_their_common_forms():
    assert legend_from(["Robust standard errors in parentheses. * p < 0.10, ** p < 0.05, *** p < 0.01."])["levels"] == CONV
    assert legend_from(["* p<.05; ** p<.01; *** p<.001"])["levels"] == [
        {"stars": 1, "p": 0.05}, {"stars": 2, "p": 0.01}, {"stars": 3, "p": 0.001}]
    got = legend_from(["***, ** and * denote significance at the 1%, 5% and 10% levels, respectively."])
    assert got["levels"] == [{"stars": 1, "p": 0.10}, {"stars": 2, "p": 0.05}, {"stars": 3, "p": 0.01}]
    assert legend_from(["Standard errors clustered by district."]) is None


def test_without_a_legend_the_conventional_one_is_used_and_said_to_be_assumed():
    lg = significance_legend({"sentences": [{"text": "We estimate linear models.", "page": 2}]}, [], 2)
    assert lg["assumed"] and lg["levels"] == CONV
    lg = significance_legend({"sentences": [{"text": "Notes: * p<.05, ** p<.01, *** p<.001.", "page": 2}]}, [], 2)
    assert not lg["assumed"] and lg["levels"][0]["p"] == 0.05
    assert stars_for(0.003, CONV) == 3 and stars_for(0.04, CONV) == 2 and stars_for(0.2, CONV) == 0


def test_more_legend_forms_skipped_levels_and_daggers():
    for text in ["* significant at 10%; ** significant at 5%; *** significant at 1%",
                 "***, **, * Significant at the 1, 5, and 10 percent levels",
                 "Statistical significance: ***1%, **5%, *10%", "p-values: * < 0.10, ** < 0.05, *** < 0.01",
                 "***, ** and * indicate statistical significance at the 0.01, 0.05 and 0.10 levels"]:
        assert legend_from([text])["levels"] == CONV, text
    assert legend_from(["***, ** and * denote significance at the 0.1%, 1% and 5% levels"])["levels"] == [
        {"stars": 1, "p": 0.05}, {"stars": 2, "p": 0.01}, {"stars": 3, "p": 0.001}]
    skip = legend_from(["** p<0.01, *** p<0.001"])["levels"]
    assert stars_for(0.0005, skip) == 3 and stars_for(0.005, skip) == 2 and stars_for(0.03, skip) == 0
    dag = legend_from(["† p<0.10, * p<0.05, ** p<0.01"])["levels"]
    assert stars_for(0.07, dag) == 0.5
    ck = value_checks(_row(0.05, 0.05, 0) | {"reported_raw": "0.050†"}, {"p:(1):broadband": 0.07}, {"levels": dag})
    assert ck["band"] == "same" and ck["conclusion"] == "same"


def test_the_note_under_the_table_comes_first_and_its_place_is_named():
    doc = {"sentences": [{"text": "Throughout, * p<0.10, ** p<0.05, *** p<0.01.", "page": 1}]}
    lg = significance_legend(doc, ["Notes: * p<0.05, ** p<0.01, *** p<0.001."], 2, "Table 2")
    assert lg["where"] == "table_note" and lg["where_text"] == "the note under Table 2" and lg["levels"][0]["p"] == 0.05
    lg = significance_legend(doc, [""], 2, "Table 2")
    assert lg["where"] == "paper" and "p. 1" in lg["where_text"] and "table is on p. 2" in lg["where_text"]


def test_a_table_without_stars_and_estimates_that_are_not_significant_either_way():
    # No stars anywhere in the table: there is no band to compare, so a significant run is not "different".
    ck = value_checks(_row(0.30, 0.31, 0), {"p:(1):broadband": 0.001}, {"levels": CONV}, table_has_stars=False)
    assert ck["band"] == "n/a" and ck["conclusion"] == "unclear" and "no significance stars" in ck["unclear"][0]
    # A sign flip where neither the paper nor the run is significant is no different conclusion.
    ck = value_checks(_row(0.397, -0.397, 0), {"p:(1):broadband": 0.68}, {"levels": CONV})
    assert ck["conclusion"] == "same" and not ck["reasons"] and "neither estimate is significant" in ck["notes"][0]


def test_the_summary_names_each_coefficient_that_differs():
    a = _row(0.060, -0.010, 2) | {"label": "Tutoring, column (1)"}
    b = _row(0.200, 0.200, 3, key="coef:(1):size", status="match") | {"label": "Class size, column (1)"}
    rows = [a | {"checks": value_checks(a, {"p:(1):broadband": 0.6}, {"levels": CONV})},
            b | {"checks": value_checks(b, {"p:(1):size": 0.07}, {"levels": CONV})}]
    s = conclusion_summary(rows)
    assert s["verdict"] == "different" and "Tutoring, column (1): the sign is reversed" in s["text"]
    assert "Class size, column (1): *** in the paper, * in this run" in s["text"]


def _row(reported, computed, stars, key="coef:(1):broadband", status="mismatch"):
    return {"kind": "coef", "key": key, "reported": reported, "computed": computed, "stars": stars, "status": status}


def test_a_value_can_miss_numerically_yet_support_the_same_conclusion():
    ck = value_checks(_row(0.097, 0.091, 3), {"p:(1):broadband": 0.0004}, {"levels": CONV})
    assert ck["sign"] == "same" and ck["band"] == "same" and ck["conclusion"] == "same"
    assert abs(ck["ratio"] - 0.938) < 0.01


def test_a_reversed_sign_or_another_band_is_a_different_conclusion():
    ck = value_checks(_row(0.060, -0.010, 2), {"p:(1):broadband": 0.6}, {"levels": CONV})
    assert ck["sign"] == "opposite" and ck["band"] == "different" and ck["conclusion"] == "different"
    assert "the sign is reversed" in ck["reasons"]
    ck = value_checks(_row(0.060, 0.060, 2, status="match"), {"p:(1):broadband": 0.07}, {"levels": CONV})
    assert ck["conclusion"] == "different" and ck["band"] == "different"  # matches to the digit, one star fewer
    assert value_checks({"kind": "n", "key": "n:(1)", "reported": 1500, "computed": 1500}, {}, {"levels": CONV}) is None


def test_the_second_verdict_over_all_coefficients():
    rows = [_row(0.097, 0.091, 3) | {"checks": value_checks(_row(0.097, 0.091, 3), {"p:(1):broadband": 0.0004}, {"levels": CONV})},
            _row(0.060, 0.060, 2, key="coef:(2):broadband", status="match")
            | {"checks": value_checks(_row(0.060, 0.060, 2, key="coef:(2):broadband"), {"p:(2):broadband": 0.03}, {"levels": CONV})}]
    s = conclusion_summary(rows)
    assert s["verdict"] == "same" and "although 1 differs numerically" in s["text"]
    assert conclusion_summary([{"kind": "n"}]) is None


def test_runs_carry_both_verdicts_and_robustness_across_variants(client):
    from app.samples.seed import seed_samples

    before = {p["id"] for p in client.get("/api/workspace").json()["projects"]}
    seed_samples(only_missing=True)
    end = time.time() + 120
    ws = client.get("/api/workspace").json()
    while any(r["status"] in {"queued", "running"} for r in ws["runs"]) and time.time() < end:
        time.sleep(0.5)
        ws = client.get("/api/workspace").json()
    try:
        main = next(r for r in ws["runs"] if r["title"] == "Reproduce Table 2" and r["status"] == "succeeded")
        cmp = client.get(f"/api/runs/{main['id']}").json()["comparison"]
        # The sample table's note prints its legend ("*** p<0.01, ** p<0.05, * p<0.1."), and it is read from there.
        assert cmp["conclusion"]["verdict"] == "same" and cmp["legend"]["assumed"] is False
        assert cmp["legend"]["where"] == "table_note" and cmp["legend"]["levels"] == CONV
        coef = [r for r in cmp["rows"] if r["kind"] == "coef"]
        assert coef and all(r["checks"]["sign"] == "same" for r in coef)
        rob = cmp["robustness"]
        assert rob and rob["n_runs"] >= 2 and all(v["n"] >= 2 for v in rob["rows"].values())
    finally:
        for p in client.get("/api/workspace").json()["projects"]:
            if p["id"] not in before:
                client.delete(f"/api/projects/{p['id']}")


def test_legends_in_reverse_and_parenthesised_forms_and_assumed_levels_never_say_different():
    five = [{"stars": 1, "p": 0.05}, {"stars": 2, "p": 0.01}, {"stars": 3, "p": 0.001}]
    for text in ["Significance at the 5%, 1% and 0.1% levels is denoted by *, ** and ***, respectively.",
                 "Coefficients significant at the 5% (*), 1% (**) and 0.1% (***) levels.",
                 "* p-value < 0.05, ** p-value < 0.01, *** p-value < 0.001"]:
        assert legend_from([text])["levels"] == five, text
    assert legend_from(["Significance levels: * = 10%, ** = 5%, *** = 1%"])["levels"] == CONV
    # Decimal levels stay decimals when a "95%" follows later in the note.
    got = legend_from(["***, ** and * indicate significance at the 0.01, 0.05 and 0.10 levels (95% intervals)."])
    assert got["levels"] == CONV
    # The quote is the legend itself, even at the end of a long note.
    long = legend_from(["Notes. " + "Controls include many things. " * 20 + "* p<0.05, ** p<0.01."])
    assert "* p<0.05, ** p<0.01" in long["source"]
    # Only the conventional levels, because no legend was found: a band difference is unclear, not different.
    assumed = {"levels": CONV, "assumed": True}
    ck = value_checks(_row(0.060, 0.060, 2, status="match"), {"p:(1):broadband": 0.07}, assumed)
    assert ck["conclusion"] == "unclear" and not ck["reasons"] and "legend was not found" in ck["unclear"][0]


def test_tables_without_stars_report_the_sign_and_robustness_counts_judged_runs_only():
    from app.services.papers.verdicts import robustness_sentence

    a = _row(0.30, 0.31, 0) | {"label": "Tutoring, column (1)"}
    rows = [a | {"checks": value_checks(a, {"p:(1):broadband": 0.001}, {"levels": CONV}, table_has_stars=False)}]
    s = conclusion_summary(rows)
    assert s["verdict"] == "unclear" and "sign agrees with the paper for 1 of 1" in s["text"]
    rob = {"n_runs": 4, "rows": {"coef:(1):t": {"label": "Tutoring", "n": 4, "n_judged": 0, "same_sign": 4,
                                                 "same_band": 0, "same_conclusion": 0, "min": 1.0, "max": 1.0}}}
    text = robustness_sentence(rob)
    assert "could not be judged" in text and "sign agrees with the paper in 4 of 4" in text and "not for" not in text
