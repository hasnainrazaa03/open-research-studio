"""Sample-flow ledger: the paper's stated sample sizes beside a reproduction run's row counts after every step, and
where they first diverge (services/papers/sample_flow.py)."""
from __future__ import annotations

import time

from app.services.papers.sample_flow import sample_flow, stated_sizes

DOC = {"sentences": [
    {"text": "Using a household survey of 1,500 rural respondents aged 25 to 64, we estimate employment.", "page": 1},
    {"text": "The public extract contains 2,600 respondents.", "page": 2},
    {"text": "We restrict the analytic sample to respondents aged 25 to 64, which leaves 1,633 respondents.", "page": 2},
    {"text": "In 2019, the survey was fielded in 1,204 villages across three provinces.", "page": 2},
    {"text": "The final analytic sample includes 1,500 respondents.", "page": 3},
]}
PLAN = {"sample": {
    "filters": [{"description": "Keep rows with age between 25 and 64", "column": "age", "op": "between",
                 "value": [25, 64], "evidence": "stated", "sources": [{"quote": "aged 25 to 64"}]}],
    "dropna": {"description": "Drop rows with missing values in any variable used by the model", "evidence": "stated",
               "sources": [{"quote": "We exclude observations with missing values on any covariate."}]},
    "transforms": [{"column": "household_income", "new_column": "log_income"}],
    "decisions": [{"id": "zero_household_income", "question": "Zero incomes before taking logs", "choice": "log1p",
                   "evidence": "inferred", "options": [{"label": "Drop rows with 0"}, {"label": "log(1 + x)"}]}]},
    "comparisons": [{"key": "n:(1)", "kind": "n", "reported": 1500, "label": "Observations"}]}


def _steps(*counts):
    labels = ["Loaded data", "Keep rows with age between 25 and 64",
              "Dropped rows with missing values in model variables", "Analytic sample"]
    return {"steps": [{"step": l, "rows": n} for l, n in zip(labels, counts)]}


def test_stated_sizes_are_read_and_classified():
    got = [(s["n"], s["stage"]) for s in stated_sizes(DOC)]
    assert (2600, "initial") in got and (1633, "after") in got and (1500, "final") in got
    assert (1204, "mention") in got and not any(n == 2019 for n, _ in got)  # a year is not a count


def test_counts_that_match_the_paper_everywhere():
    flow = sample_flow(PLAN, _steps(2600, 1633, 1580, 1500), DOC)
    assert [(r["stated"], r["status"]) for r in flow["rows"]] == [(2600, "match"), (1633, "match"), (None, "none"),
                                                                  (1500, "match")]
    assert flow["first_divergence"] is None and flow["explanation"] is None and flow["n_stated"] == 3


def test_the_first_difference_names_the_steps_and_decisions_acting_on_it():
    flow = sample_flow(PLAN, _steps(2600, 1633, 1580, 1580), DOC)
    assert flow["first_divergence"] == 3
    e = flow["explanation"]
    assert e["step"] == "Analytic sample" and e["difference"] == 80 and e["after"] == "Keep rows with age between 25 and 64"
    assert "more rows than the paper" in e["direction"]
    texts = [a["text"] for a in e["acting"]]
    assert texts[0].startswith("Drop rows with missing values") and e["acting"][0]["removed"] == 53
    assert "Zero incomes before taking logs" in texts and next(a for a in e["acting"] if a.get("choice"))["choice"] == "log1p"
    assert [u["n"] for u in flow["unplaced"]] == [1204]  # stated, not tied to a step: listed, not dropped


def test_an_early_difference_is_found_first():
    flow = sample_flow(PLAN, _steps(2600, 1700, 1650, 1650), DOC)
    assert flow["first_divergence"] == 1 and flow["explanation"]["difference"] == 67
    assert flow["explanation"]["after"] == "Loaded data"


def test_the_table_count_stands_in_for_an_unstated_final_sample():
    doc = {"sentences": DOC["sentences"][:3]}  # no "final analytic sample" sentence
    flow = sample_flow(PLAN, _steps(2600, 1633, 1580, 1580), doc)
    final = flow["rows"][-1]
    assert final["stated"] == 1500 and "Observations" in final["source"]["quote"] and final["status"] == "mismatch"


def test_no_ledger_without_logged_steps():
    assert sample_flow(PLAN, {}, DOC) is None and sample_flow(PLAN, None, DOC) is None


def test_reproduction_runs_carry_their_ledger(client):
    from app.samples.seed import seed_samples

    before = {p["id"] for p in client.get("/api/workspace").json()["projects"]}
    seed_samples(only_missing=True)
    ws = client.get("/api/workspace").json()
    end = time.time() + 120
    while any(r["status"] in {"queued", "running"} for r in ws["runs"]) and time.time() < end:
        time.sleep(0.5)
        ws = client.get("/api/workspace").json()
    runs = [r for r in ws["runs"] if r.get("kind") == "reproduction" and r.get("code_origin") == "template"
            and r["status"] == "succeeded"]
    assert runs
    try:
        for r in runs:
            flow = client.get(f"/api/runs/{r['id']}").json()["comparison"]["sample_flow"]
            assert flow and flow["rows"][0]["step"] == "Loaded data" and flow["rows"][0]["stated"] == 2600
            variant = "keep zero" in r["title"]
            assert (flow["first_divergence"] is not None) == variant, (r["title"], flow["explanation"])
    finally:
        for p in client.get("/api/workspace").json()["projects"]:
            if p["id"] not in before:
                client.delete(f"/api/projects/{p['id']}")


def _doc(*texts):
    return {"sentences": [{"text": t, "page": 1} for t in texts]}


def test_the_count_nearest_its_keyword_is_taken():
    cases = {
        "The final analytic sample includes 1,425 respondents (n = 785 with broadband and n = 640 without).": (1425, "final"),
        "Our final sample includes 980 participants (n = 512 in treatment, n = 468 in control).": (980, "final"),
        "The final sample covers 1,172 respondents in 12 counties.": (1172, "final"),
        "1,251 respondents remained after we excluded 749 respondents outside the age range.": (1251, "after"),
        "Of the 2,600 respondents, 1,633 remain after restricting to working age.": (1633, "after"),
        "We restrict the analytic sample to respondents aged 25 to 64, which leaves 1,633 respondents.": (1633, "after"),
        "The survey has 1 234 respondents in the public extract.": (1234, "initial"),
        "In total, 120 respondents were excluded because of missing income.": (120, "removed"),
        "N = 2000 adults took part.": (2000, "mention"),
    }
    for text, want in cases.items():
        got = [(s["n"], s["stage"]) for s in stated_sizes(_doc(text))]
        assert got == [want], (text, got)
    assert stated_sizes(_doc("After excluding missing data, 85 percent of respondents remain.")) == []


def test_filters_match_sentences_by_whole_words_and_a_lacking_restriction_is_named():
    doc = _doc("The public extract contains 3,000 respondents.",
               "We first exclude 125 full-time students, which leaves 2,875 respondents.",
               "Restricting the sample to respondents aged 25 to 64 leaves 1,763 respondents.")
    flow = sample_flow(PLAN, _steps(3000, 1850, 1700, 1700), doc)
    age = flow["rows"][1]
    assert age["stated"] == 1763 and age["difference"] == 87  # not the students sentence ("25" is not "125")
    e = flow["explanation"]
    assert e["step"] == "Keep rows with age between 25 and 64" and e["difference"] == 87
    assert [m["n"] for m in e["missing_restrictions"]] == [2875]  # the paper's restriction the plan lacks


def test_edited_and_added_filters_are_labelled_by_what_they_do_now():
    plan = {"sample": {**PLAN["sample"], "filters": [
        {"description": "Keep rows with age between 25 and 64", "column": "age", "op": "between", "value": [18, 64],
         "evidence": "stated", "sources": [{"quote": "aged 25 to 64"}]},
        {"description": "Filter added by reviewer", "column": "student", "op": "==", "value": 0, "evidence": "user"},
        {"description": "Filter added by reviewer", "column": "employed", "op": "==", "value": 1, "evidence": "user"}]},
        "comparisons": []}
    steps = {"steps": [{"step": "Loaded data", "rows": 2600}, {"step": "Keep rows with age between 25 and 64", "rows": 2000},
                       {"step": "Filter added by reviewer", "rows": 1900}, {"step": "Filter added by reviewer", "rows": 1800},
                       {"step": "Analytic sample", "rows": 1800}]}
    rows = sample_flow(plan, steps, DOC)["rows"]
    assert rows[1]["step"] == "Keep rows with age between 18 and 64"
    assert rows[1]["decision"]["evidence"] == "edited in the plan" and rows[1]["decision"]["quote"] is None
    assert rows[2]["step"] != rows[3]["step"] and "student" in rows[2]["step"] and "employed" in rows[3]["step"]


def test_a_different_data_file_is_explained_as_such():
    flow = sample_flow(PLAN, _steps(2500, 1600, 1550, 1550), DOC)
    e = flow["explanation"]
    assert flow["first_divergence"] == 0 and e.get("load") and "same file" in e["direction"] and e["acting"] == []
