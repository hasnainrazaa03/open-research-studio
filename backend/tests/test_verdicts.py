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
        assert cmp["conclusion"]["verdict"] == "same" and cmp["legend"]["assumed"] is True
        coef = [r for r in cmp["rows"] if r["kind"] == "coef"]
        assert coef and all(r["checks"]["sign"] == "same" for r in coef)
        rob = cmp["robustness"]
        assert rob and rob["n_runs"] >= 2 and all(v["n"] >= 2 for v in rob["rows"].values())
    finally:
        for p in client.get("/api/workspace").json()["projects"]:
            if p["id"] not in before:
                client.delete(f"/api/projects/{p['id']}")
