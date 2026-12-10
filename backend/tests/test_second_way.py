"""7.1 Computed two ways: lining up the two computations, and what a disagreement does to a reproduction's verdict."""
from app.services.execution import second_way
from app.services.papers.reproduction import compare


def _outputs(values: dict, second: dict, skipped: dict | None = None) -> dict:
    return {"values": values, "second": {"values": second, "how": {k: "test" for k in second}, "skipped": skipped or {}}}


def test_numbers_agree_within_one_part_in_a_million_and_differ_beyond():
    cc = second_way.compare(_outputs(
        {"coef:(1):x": 0.123456789, "se:(1):x": 0.05, "n:(1)": 400, "p:(1):x": None, "r2:(1)": 0.2},
        {"coef:(1):x": 0.123456789 * (1 + 3e-7), "se:(1):x": 0.05 * 1.0025, "n:(1)": 400, "p:(1):x": None,
         "r2:(1)": None, "extra": 1.0}))
    by = {r["key"]: r for r in cc["rows"]}
    assert by["coef:(1):x"]["status"] == "agree"
    assert by["se:(1):x"]["status"] == "differ"  # HC1 for HC0 at n = 400, k = 2 differs by 0.25%
    assert by["n:(1)"]["status"] == "agree"
    assert by["p:(1):x"]["status"] == "agree" and by["p:(1):x"]["note"] == "Not defined either way."
    assert by["r2:(1)"]["status"] == "differ" and "Only the main computation" in by["r2:(1)"]["note"]
    assert by["extra"]["status"] == "unpaired"
    assert cc["n_differ"] == 2 and cc["n_agree"] == 3
    assert sorted(cc["differ_keys"]) == ["r2:(1)", "se:(1):x"]
    assert cc["summary"].startswith("2 of 5 headline numbers came out differently")


def test_no_second_computation_means_no_crosscheck_and_unrecomputed_numbers_are_counted():
    assert second_way.compare({"values": {"x": 1}}) is None
    assert second_way.compare(None) is None
    out = _outputs({"mean:a": 1.0, "silhouette": 0.4, "n_used": 300}, {"mean:a": 1.0},
                   {"silhouette": "Not recomputed: sampled."})
    out["metrics"] = [{"name": "Silhouette score", "value": 0.4}, {"name": "Cross-validated R² (train)", "value": 0.3},
                      {"name": "Mean", "value": 1.0}]
    cc = second_way.compare(out, "analysis")
    assert cc["n_agree"] == 1 and cc["skipped"] == [{"key": "silhouette", "label": "Silhouette score",
                                                     "why": "Not recomputed: sampled."}]
    assert cc["unchecked"] == [{"key": "silhouette", "label": "Silhouette score", "why": "Not recomputed: sampled."}]
    assert cc["summary"] == ("The one headline number recomputed came out the same when computed a second way. 1 other "
                             "headline number could not be computed a second way: sampled.")
    assert {m["name"] for m in cc["shown_only"]} == {"Silhouette score", "Cross-validated R² (train)", "Mean"}
    assert next(m for m in cc["shown_only"] if m["name"].startswith("Cross"))["why"] == "a refit on resampled training rows"
    # A model that could not be recomputed: every number of it is counted, with the model's reason
    out = _outputs({"coef:(1):x": 0.5, "se:(1):x": 0.1, "n:(1)": 40, "coef:(2):x": 0.4, "n:sample": 40},
                   {"coef:(2):x": 0.4}, {"(1):": "Not recomputed: separation."})
    cc = second_way.compare(out, "reproduction")
    assert {u["key"] for u in cc["unchecked"]} == {"coef:(1):x", "se:(1):x", "n:(1)"}
    assert cc["skipped"][0]["label"] == "Model (1)" and cc["n_unchecked"] == 3


def test_a_coefficient_that_is_zero_either_way_is_judged_against_its_standard_error():
    out = _outputs({"coef:d": 3.59e-07, "se:d": 2.8e7, "coef:x": 1.0, "se:x": 1e-9, "p:d": 1e-140},
                   {"coef:d": -4.13e-08, "coef:x": 1.0001, "p:d": 1.2e-140})
    cc = second_way.compare(out, "analysis")
    by = {r["key"]: r["status"] for r in cc["rows"]}
    assert by == {"coef:d": "agree", "coef:x": "differ", "p:d": "agree"}


def test_labels_name_what_each_number_is():
    assert second_way.label("coef:(1):educ", "reproduction") == "Coefficient on educ, model (1)"
    assert second_way.label("coef:Q1: score", "analysis") == "Coefficient on Q1: score"
    assert second_way.label("se:C(region)[T.West]", "analysis") == "Standard error of C(region)[T.West]"
    assert second_way.label("n:(2)") == "Observations, model (2)"
    assert second_way.label("r:age:income") == "Correlation of age and income"
    assert second_way.label("stat:mean:age|female=1") == "Mean of age (female=1)"
    assert second_way.label("stat:pct:education:Bachelor's") == "Percent of education = Bachelor's"
    assert second_way.label("stat:count:_|g=1") == "Count (g=1)"
    assert second_way.label("top_mean") == "Highest group value"
    # A label the program gives (it knows the column names) is used as it is
    out = _outputs({"r:Q1:x:y": 0.5}, {"r:Q1:x:y": 0.5})
    out["second"]["labels"] = {"r:Q1:x:y": "Correlation of Q1:x and y"}
    assert second_way.compare(out, "analysis")["rows"][0]["label"] == "Correlation of Q1:x and y"


def _plan(keys_and_reported):
    return {"comparisons": [{"id": f"c{i}", "label": k, "key": k, "kind": "coef", "reported": rep,
                             "tolerance": {"type": "abs", "value": 0.0005}} for i, (k, rep) in enumerate(keys_and_reported)]}


def test_a_value_whose_computations_differ_is_never_counted_as_a_match():
    plan = _plan([("coef:(1):x", 0.5), ("se:(1):x", 0.1)])
    values = {"coef:(1):x": 0.5001, "se:(1):x": 0.1001}
    ok = compare(plan, {"values": values, "crosscheck": {"differ_keys": []}}, "succeeded")
    assert ok["verdict"] == "matched" and ok["n_matched"] == 2
    bad = compare(plan, {"values": values, "crosscheck": {"differ_keys": ["se:(1):x"]}}, "succeeded")
    se = next(r for r in bad["rows"] if r["key"] == "se:(1):x")
    assert se["status"] == "not_checked" and se["disputed"] and "computed a second way" in se["reason"]
    assert bad["verdict"] == "partial" and bad["n_matched"] == 1 and bad["n_checked"] == 1 and bad["n_disputed"] == 1
    assert bad["summary"] == ("The one judged value matches the paper, but 1 value came out differently when computed "
                              "a second way, so not all were judged.")
    # A mismatching value elsewhere: the dispute is still said once
    plan2 = _plan([("coef:(1):x", 0.9), ("se:(1):x", 0.1)])
    mixed = compare(plan2, {"values": values, "crosscheck": {"differ_keys": ["se:(1):x"]}}, "succeeded")
    assert mixed["verdict"] == "not_matched" and mixed["summary"].count("second way") == 1
    # Every value disputed: nothing can be judged
    alld = compare(plan, {"values": values, "crosscheck": {"differ_keys": ["coef:(1):x", "se:(1):x"]}}, "succeeded")
    assert alld["verdict"] == "could_not_check" and "none could be judged" in alld["summary"]
    assert "could not be checked" not in alld["summary"]


def test_unrecomputed_values_are_said_and_disputed_p_values_withhold_the_conclusion_check():
    plan = _plan([("coef:(1):x", 0.5), ("coef:(2):x", 0.4)])
    values = {"coef:(1):x": 0.5001, "se:(1):x": 0.1, "p:(1):x": 0.001, "coef:(2):x": 0.4001, "se:(2):x": 0.1,
              "p:(2):x": 0.06}
    cmp = compare(plan, {"values": values, "crosscheck": {"differ_keys": ["p:(2):x"], "unchecked_keys": ["coef:(1):x"]}},
                  "succeeded")
    r1, r2 = cmp["rows"]
    assert r1["status"] == "match" and r1["not_recomputed"] and cmp["n_not_recomputed"] == 1
    assert "1 compared value could not be computed a second way" in cmp["summary"]
    assert r2["status"] == "match" and "checks" not in r2 and "not judged" in r2["checks_withheld"]
    assert "checks" in r1
    assert "1 more coefficient was not judged" in (cmp["conclusion"] or {}).get("text", "")


def test_values_resting_on_estimates_that_do_not_exist_are_never_judged():
    plan = _plan([("coef:(1):x", 0.5), ("coef:(2):x", 0.4)])
    values = {"coef:(1):x": 0.5001, "se:(1):x": 0.1, "p:(1):x": 0.001, "coef:(2):x": 0.4001, "se:(2):x": 0.1,
              "p:(2):x": 0.001}
    why = "some rows are predicted perfectly (separation): the logit estimates do not exist"
    cc = {"differ_keys": [], "unchecked_keys": ["coef:(2):x", "se:(2):x", "p:(2):x"],
          "unreliable": [{"key": k, "label": k, "why": why} for k in ("coef:(2):x", "se:(2):x", "p:(2):x")]}
    cmp = compare(plan, {"values": values, "crosscheck": cc}, "succeeded")
    r1, r2 = cmp["rows"]
    assert r1["status"] == "match" and r2["status"] == "not_checked" and r2["unreliable"] and not r2.get("not_recomputed")
    assert r2["reason"].startswith("Not judged: some rows are predicted perfectly")
    assert cmp["verdict"] == "partial" and "rests on estimates that do not exist" in cmp["summary"]
    # The second computation's own record of them
    out = _outputs({"coef:(2):x": 0.4, "r2:(2)": 1.0}, {}, {"(2):": "Not recomputed: " + why + "."})
    out["second"]["unreliable"] = {"coef:(2):x": why, "r2:(2)": why, "se:(2):gone": why}
    res = second_way.compare(out, "reproduction")
    assert {u["key"] for u in res["unreliable"]} == {"coef:(2):x", "r2:(2)"}    # only numbers the run reported
    assert "rest on estimates that are not reliable" in res["summary"]
    assert {u["why"] for u in res["unchecked"]} == {"Not recomputed: " + why + "."}  # n and R² keep the model's reason
