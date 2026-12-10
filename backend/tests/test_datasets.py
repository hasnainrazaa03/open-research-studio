"""Offering 2: profiling checks, question assessment, and every analysis method end to end in the sandbox."""
import json
import shutil

import pytest

from app.config import settings
from app.models import StoredFile
from app.services.datasets.codegen import generate_code
from app.services.datasets.interpret import interpret
from app.services.datasets.questions import assess, suggestions, validate
from app.services.execution import second_way
from app.services.execution.runner import collect_outputs, execute, new_job_dir, run_system_script

DATA = {"file_id": "x", "name": "district_indicators.csv", "sha256": "x"}


@pytest.fixture(scope="module")
def profile(assets):
    d = settings.data_dir / "projects" / "ds" / "files" / "f"
    d.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(assets / "district_indicators.csv", d / "district_indicators.csv")
    sf = StoredFile(id="f", project_id="ds", role="data", original_name="district_indicators.csv",
                    stored_path="projects/ds/files/f/district_indicators.csv")
    res = run_system_script("profile_dataset.py", [sf], {"path": "inputs/district_indicators.csv"})
    assert res["ok"], res
    return res["result"]


def test_profile_flags_known_problems(profile):
    msgs = " ".join(w["message"] for w in profile["warnings"])
    assert "999" in msgs                       # missing-data code
    assert "inconsistent spellings" in msgs    # Rural / rural / 'Rural '
    assert "numbers stored as text" in msgs    # '12,450'
    assert "duplicated rows" in msgs
    assert profile["overview"]["structure"]["type"] == "panel"
    kinds = {c["name"]: c["kind"] for c in profile["columns"]}
    assert kinds["district_id"] == "identifier" and kinds["year"] == "year" and kinds["per_pupil_spending"] == "numeric"
    assert len(profile["preview"]["head"]) == 100
    # Missing-data codes are excluded from the statistics and the finding carries the rows behind it
    g = next(c for c in profile["columns"] if c["name"] == "grad_rate")
    assert g["stats"]["codes_excluded"] == [999.0] and g["stats"]["max"] < 999 and g["n_coded_missing"] >= 3
    w = next(w for w in profile["warnings"] if "missing-data codes" in w["message"] and w["column"] == "grad_rate")
    assert w["n_rows_matched"] == g["n_coded_missing"] and all(float(r["grad_rate"]) == 999 for r in w["rows"])
    dup = next(w for w in profile["warnings"] if "duplicated row" in w["message"])
    assert dup["rows"] and dup["n_rows_matched"] >= 2


def test_causal_question_is_flagged_and_reframed(profile):
    out, _ = assess("Does per pupil spending improve graduation rates?", profile, DATA)
    a = out["assessment"]
    assert a["causal_language"] and a["answerable"] == "partial"
    assert a["variables"] == {"outcome": "grad_rate", "predictors": ["per_pupil_spending"]}
    assert a["result_type"] == "associational" and a["reframed_question"]


def test_unanswerable_question(profile):
    out, _ = assess("What is the weather like?", profile, DATA)
    assert out["assessment"]["answerable"] == "no" and out["plan"] is None


def test_suggestions_cover_several_methods(profile):
    methods = {s["method"] for s in suggestions(profile)}
    assert {"group_comparison", "time_trend", "regression", "prediction"} <= methods


QUESTIONS = {
    "group_comparison": "How do graduation rates differ by locale?",
    "correlation": "Is there a relationship between chronic absence and math proficiency?",
    "regression": "Which factors are associated with grad rate?",
    "prediction": "Can we predict title1 from the other columns?",
    "time_trend": "How has math proficiency changed over time by region?",
    "clustering": "Are there distinct groups of districts based on pct low income, spending and absence?",
    "descriptive": "What does the distribution of enrollment look like?",
}


@pytest.mark.parametrize("method", list(QUESTIONS))
def test_each_method_runs_in_sandbox(profile, assets, method):
    out, _ = assess(QUESTIONS[method], profile, DATA)
    plan = out["plan"]
    assert plan["method"] == method, out["assessment"]
    errors, _ = validate(plan, profile)
    assert not errors
    job = new_job_dir("test")
    shutil.copyfile(assets / "district_indicators.csv", job / "inputs" / "district_indicators.csv")
    (job / "code" / "main.py").write_text(generate_code(plan, profile))
    sel, res = execute(job, "template")
    collected = collect_outputs(job, job / "c")
    shutil.rmtree(job)
    assert res.exit_code == 0, res.stderr[-3000:]
    result = collected["result"]
    assert result["tables"] or result["charts"]
    # 7.1: the headline numbers computed a second way agree with the main computation
    cc = second_way.compare(result)
    assert cc and cc["n_agree"] > 0, (cc, result.get("second"))
    assert cc["n_differ"] == 0, [r for r in cc["rows"] if r["status"] != "agree"]
    assert not [r for r in cc["rows"] if r["status"] == "unpaired"], cc["rows"]
    assert not cc["skipped"], cc["skipped"]
    assert collected["environment"]["packages"]["pandas"]
    summary = interpret(plan, result)
    assert summary["headline"]
    # Never causal wording in summaries
    assert "causes" not in summary["headline"].lower() and "effect of" not in summary["headline"].lower()
    if method == "prediction":
        assert any("leakage" in c for c in summary["caveats"])  # title1 is defined from pct_low_income


def test_validation_catches_bad_edits(profile):
    out, _ = assess(QUESTIONS["regression"], profile, DATA)
    plan = json.loads(json.dumps(out["plan"]))
    plan["variables"]["predictors"] = ["grad_rate", "does_not_exist"]
    errors, _ = validate(plan, profile)
    assert any("not a column" in e for e in errors) and any("cannot also be a predictor" in e for e in errors)


def test_plan_diff_for_analysis_plans_is_specific():
    from app.services.compare import plan_diff

    a = {"method": "prediction", "question": "q", "variables": {"target": "grad_rate", "features": ["a", "b"]},
         "options": {"model": "random_forest", "seed": 42}, "column_types": {"grad_rate": "numeric", "a": "numeric"},
         "decisions": [{"id": "drop_duplicates", "text": "x"}], "improvements": ["more data"]}
    b = {**a, "variables": {"target": "math", "features": ["a", "b"]}, "column_types": {"math": "numeric", "a": "categorical"},
         "improvements": ["other"], "decisions": [{"id": "drop_duplicates", "text": "y"}]}
    rows = {r["path"]: r for r in plan_diff(a, b)}
    assert set(rows) == {"variables.target", "type.a"}
    assert rows["variables.target"]["label"] == "Target" and rows["type.a"]["b"] == "categorical"
    c = {**a, "method": "regression"}
    assert {r["label"]: r for r in plan_diff(a, c)}["Method"]["b"] == "Regression (OLS / logistic)"


def test_corrections_from_an_earlier_version_are_rechecked():
    from app.services.datasets.overrides import effective_profile

    prof = {"overview": {"kinds": {}}, "columns": [{"name": "yr", "kind": "numeric", "n_unique": 3, "roles": []}]}
    out = effective_profile(prof, {"yr": "binary", "gone": "categorical"})
    assert out["columns"][0]["kind"] == "numeric"   # binary no longer fits 3 distinct values: not applied
    reasons = {i["column"]: i["reason"] for i in out["ignored_overrides"]}
    assert "3 distinct values" in reasons["yr"] and "not in the current data file" in reasons["gone"]


def test_compound_question_is_never_dropped_silently(profile):
    out, _ = assess("Do districts with more low-income students have lower math proficiency, and does that differ "
                    "by region?", profile, DATA)
    a = out["assessment"]
    # pct_low_income is named ("low-income") but unused by a region comparison: said, and "partly" answerable.
    # student_teacher_ratio only shares the word "students": not claimed as part of the question.
    assert a["answerable"] == "partial" and a["unused_columns"] == ["pct_low_income"]
    assert any("seems to also refer to 'pct_low_income'" in r["text"] for r in a["reasons"])


def _profile_csv(tmp_name: str, text: str) -> dict:
    d = settings.data_dir / "projects" / "ds2" / "files" / tmp_name
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{tmp_name}.csv").write_text(text)
    sf = StoredFile(id=tmp_name, project_id="ds2", role="data", original_name=f"{tmp_name}.csv",
                    stored_path=f"projects/ds2/files/{tmp_name}/{tmp_name}.csv")
    res = run_system_script("profile_dataset.py", [sf], {"path": f"inputs/{tmp_name}.csv"})
    assert res["ok"], res
    return res["result"]


def test_profile_handles_text_dates_codes_and_duplicate_rows():
    import random
    rnd = random.Random(0)
    lines = ["respondent_id,interview_date,survey_year,hours_worked,temp_c,score"]
    for i in range(200):
        hours = -1 if i % 20 == 0 else rnd.randint(0, 60)          # -1 = "not asked": 5% of rows
        temp = rnd.choice([-1, -1, -2.5, 3, 7, 12])                  # real negative temperatures
        lines.append(f"R{i:04d},2023-{1 + i % 12:02d}-{1 + i % 27:02d},{2023 + i % 2},{hours},{temp},{rnd.randint(0, 100)}")
    lines += lines[1:4]                                                # three exact duplicate rows
    prof = _profile_csv("survey", "\n".join(lines) + "\n")             # used to crash on the text date column
    cols = {c["name"]: c for c in prof["columns"]}
    assert cols["interview_date"]["kind"] == "datetime" and cols["interview_date"]["dates"]["span_days"] > 300
    assert cols["hours_worked"]["stats"]["codes_excluded"] == [-1.0] and cols["hours_worked"]["stats"]["min"] >= 0
    assert not cols["temp_c"]["stats"].get("codes_excluded")           # -1 °C is a real value next to -2.5
    assert prof["overview"]["structure"]["type"] == "cross-section"    # duplicates alone do not make a panel
    dup = next(w for w in prof["warnings"] if "duplicated row" in w["message"])
    assert all("⟨row⟩" in r for r in dup["rows"])


def test_profile_handles_several_codes_infinity_placeholders_and_empty_files():
    import random
    rnd = random.Random(1)
    lines = ["id,hours_worked,temp_change,x,score"]
    for i in range(200):
        hours = rnd.choice([-1, -9]) if i % 15 == 0 else rnd.randint(0, 60)   # two survey codes in one column
        score = "-" if i % 10 == 0 else ("1,200" if i % 7 == 0 else str(i))
        x = "Inf" if i == 5 else f"{rnd.random():.2f}"
        lines.append(f"{i},{hours},{rnd.randint(-6, 6)},{x},\"{score}\"")
    prof = _profile_csv("codes", "\n".join(lines) + "\n")
    cols = {c["name"]: c for c in prof["columns"]}
    assert sorted(cols["hours_worked"]["stats"]["codes_excluded"]) == [-9.0, -1.0]
    assert cols["hours_worked"]["stats"]["min"] >= 0
    assert not cols["temp_change"]["stats"].get("codes_excluded")      # a change can be negative
    assert cols["x"]["kind"] == "numeric" and cols["x"]["stats"]["max"] < 1  # Inf is missing, not a crash
    msgs = [w["message"] for w in prof["warnings"]]
    inf = next(w for w in prof["warnings"] if "infinite value" in w["message"])
    assert [r["x"] for r in inf["rows"]] == ["Inf"]                  # the cell as written in the file
    text = next(w for w in prof["warnings"] if "numbers stored as text" in w["message"])
    assert "e.g. -" not in text["message"] and all(r["score"] != "-" for r in text["rows"])
    assert cols["score"]["kind"] == "numeric"                          # placeholders do not make it text
    assert any("placeholder" in m for m in msgs)
    codes = next(w for w in prof["warnings"] if "missing-data codes" in w["message"])
    assert all(r["hours_worked"] in {"-1", "-9"} for r in codes["rows"])   # shown as in the file, not "-1.0"
    with pytest.raises(AssertionError, match="no data rows"):
        _profile_csv("empty", "a,b,c\n")


def test_question_does_not_add_identifiers_or_unasked_variables(profile):
    out, _ = assess("Do districts with more low-income students have lower graduation rates?", profile, DATA)
    v = out["plan"]["variables"] if "plan" in out else out["assessment"].get("variables", {})
    used = set(v.get("predictors", []) + v.get("variables", []) + [v.get("group")])
    assert "pct_low_income" in used
    assert "district_id" not in used and "student_teacher_ratio" not in used


def test_high_cardinality_columns_never_become_predictors():
    rows = ["school_name,outcome"] + [f"School {i % 120},{i % 7}" for i in range(600)]  # 120 schools, repeated
    prof = _profile_csv("highcard", "\n".join(rows) + "\n")
    for q in ("What is the average outcome for each school_name?", "How does outcome differ by school_name?"):
        out, _ = assess(q, prof, {"file_id": "h", "name": "highcard.csv", "sha256": "x"})
        plan = out.get("plan") or {}
        v = plan.get("variables", {})
        assert "school_name" not in (v.get("predictors", []) + v.get("features", []) + [v.get("group")]), q
        assert any("too many" in w for w in out["assessment"].get("warnings", []) + [r["text"] for r in out["assessment"]["reasons"]]), q


def test_column_names_with_punctuation_and_accents_are_matched():
    import random
    rnd = random.Random(2)
    rows = ['Score (%),Group / arm (assigned),Âge']
    for i in range(120):
        rows.append(f"{rnd.randint(0, 100)},{'abc'[i % 3]},{rnd.randint(18, 70)}")
    prof = _profile_csv("odd", "\n".join(rows) + "\n")
    for s in suggestions(prof):
        out, _ = assess(s["question"], prof, {"file_id": "o", "name": "odd.csv", "sha256": "x"})
        assert out["assessment"]["answerable"] != "no", s["question"]
    out, _ = assess("Is age associated with score?", prof, {"file_id": "o", "name": "odd.csv", "sha256": "x"})
    used = set(sum((v if isinstance(v, list) else [v] for v in out["plan"]["variables"].values()), []))
    assert {"Score (%)", "Âge"} <= used


def _parts(a):
    return [(p["text"], p["column"], p["status"], p["role"]) for p in a["coverage"]["parts"]]


def test_every_part_of_a_compound_question_is_accounted_for(profile):
    out, _ = assess("Do districts with more low-income students have lower math proficiency, and does that differ "
                    "by region?", profile, DATA)
    a = out["assessment"]
    assert _parts(a) == [("low-income students", "pct_low_income", "unused", None),
                         ("math proficiency", "math_proficiency_pct", "used", "outcome"),
                         ("region", "region", "used", "group")]
    unused = a["coverage"]["parts"][0]
    assert "does not include pct_low_income" in unused["note"]  # and why
    # "districts" describes the rows (district_id), "students" only shares a word with student_teacher_ratio:
    # neither is presented as something the question asked about.
    assert not any(p["column"] in {"district_id", "student_teacher_ratio"} for p in a["coverage"]["parts"])


def test_a_grouping_with_no_column_is_said_not_dropped(profile):
    out, _ = assess("Do districts with more low-income students have lower graduation rates, and does it differ by "
                    "state?", profile, DATA)
    a = out["assessment"]
    state = next(p for p in a["coverage"]["parts"] if p["text"] == "state")
    assert state["status"] == "no_column" and state["role"] == "group" and "no column matches" in state["note"]
    assert a["answerable"] == "partial" and a["coverage"]["missing_groups"] == ["state"]
    assert any("by “state”" in r["text"] for r in a["reasons"])
    assert ("low-income students", "pct_low_income", "used", "explanatory variable") in _parts(a)


def test_a_named_subset_is_suggested_never_applied_by_itself(profile):
    out, _ = assess("Is per-pupil spending associated with graduation rates in the South?", profile, DATA)
    a = out["assessment"]
    south = a["coverage"]["parts"][-1]
    assert (south["text"], south["status"], south["role"]) == ("South", "value", "filter")
    assert "Not applied yet" in south["note"]
    assert out["plan"]["preprocessing"]["filters"] == []  # every row until the person adds it
    assert _suggested(out) == [("region", "==", "South")]
    assert out["plan"]["suggested_filters"][0]["source"] == "in the South"
    assert a["answerable"] == "partial" and any("names a subset" in r["text"] for r in a["reasons"])
    out, _ = assess("Compare graduation rates in the South and the West", profile, DATA)
    assert out["assessment"]["variables"] == {"outcome": "grad_rate", "group": "region"}
    assert _suggested(out) == [("region", "in", ["South", "West"])]
    assert all(p["role"] == "group" for p in out["assessment"]["coverage"]["parts"] if p["status"] == "value")


def test_columns_used_without_being_named_are_listed(profile):
    out, _ = assess("What predicts chronic absence?", profile, DATA)
    c = out["assessment"]["coverage"]
    assert _parts(out["assessment"]) == [("chronic absence", "chronic_absence_pct", "used", "predicted")]
    assert c["also_used"] and all(u["role"] == "predictor" for u in c["also_used"])



def _filters(out):
    return [(f["column"], f["op"], f["value"]) for f in out["plan"]["preprocessing"]["filters"]]


def _suggested(out):
    return [(f["column"], f["op"], f["value"]) for f in out["assessment"]["coverage"]["suggested_filters"]]


def test_negation_suggests_leaving_rows_out_and_only_when_it_is_attached(profile):
    out, _ = assess("Is student-teacher ratio associated with math proficiency, but not in the Northeast?", profile, DATA)
    assert _suggested(out) == [("region", "!=", "Northeast")]
    assert "leaves out" not in str(out["assessment"]["coverage"]) and "is not Northeast" in str(out["assessment"]["coverage"])
    out, _ = assess("Is spending higher in non-rural districts?", profile, DATA)
    assert _suggested(out) == [("locale", "!=", "Rural")]
    out, _ = assess("Is spending associated with grad rate in all regions except the South and the West?", profile, DATA)
    assert _suggested(out) == [("region", "!=", "South"), ("region", "!=", "West")]
    out, _ = assess("Is spending associated with grad rate in neither the South nor the West?", profile, DATA)
    assert _suggested(out) == [("region", "!=", "South"), ("region", "!=", "West")]
    out, _ = assess("Is spending associated with grad rate where the region isn't South?", profile, DATA)
    assert _suggested(out) == [("region", "!=", "South")]
    # A "not" that negates the verb does not touch the subset.
    out, _ = assess("Do graduation rates not differ by region in rural districts?", profile, DATA)
    assert _suggested(out) == [("locale", "==", "Rural")]


def test_lists_of_values_stay_together(profile):
    out, _ = assess("Is spending associated with grad rate in the South or the West?", profile, DATA)
    assert _suggested(out) == [("region", "in", ["South", "West"])]


def test_ordinary_words_are_never_taken_for_category_values():
    rows = ["person_id,edu_lvl,health status,age,income"]
    for i in range(120):
        rows.append(f"P{i},{['Other', 'High school', 'College'][i % 3]},{['Good', 'Fair', 'Poor'][i % 3]},"
                    f"{20 + i % 50},{20000 + 300 * i}")
    prof = _profile_csv("survey_words", "\n".join(rows) + "\n")
    for q in ("Among other factors, is age associated with income?", "For a fair comparison, is age related to income?"):
        out, _ = assess(q, prof, {"file_id": "s", "name": "survey_words.csv", "sha256": "x"})
        assert out["plan"]["preprocessing"]["filters"] == [], q
        assert not any(p["status"] == "value" for p in out["assessment"]["coverage"]["parts"]), q


def test_plural_values_and_years(profile):
    out, _ = assess("Is spending higher in cities than in towns?", profile, DATA)
    assert out["assessment"]["variables"]["group"] == "locale"
    assert _suggested(out) == [("locale", "in", ["City", "Town"])]
    out, _ = assess("How does graduation rate differ by region in 2019?", profile, DATA)
    assert _suggested(out) == [("year", "==", 2019)]
    out, _ = assess("Did graduation rates rise between 2016 and 2020?", profile, DATA)
    assert out["assessment"]["method"] == "time_trend" and _suggested(out) == [("year", "between", [2016, 2020])]
    out, _ = assess("How has math proficiency changed since 2018?", profile, DATA)
    assert _suggested(out) == [("year", ">=", 2018)]
    assert "since 2018" in out["assessment"]["coverage"]["suggested_filters"][0]["source"]
    out, _ = assess("Is spending associated with graduation rates in the 2010s?", profile, DATA)
    assert _suggested(out) == [("year", "between", [2010, 2019])]
    # "between" two years asks about a period, not for a trend.
    out, _ = assess("Is spending associated with graduation rates between 2016 and 2020?", profile, DATA)
    assert out["assessment"]["method"] != "time_trend"


def test_filler_phrases_are_not_subsets(profile):
    out, _ = assess("For a fair comparison, is spending associated with graduation rates, for example?", profile, DATA)
    a = out["assessment"]
    assert a["coverage"]["missing_restrictions"] == [] and not any(p["status"] == "no_column" for p in a["coverage"]["parts"])


def test_impossible_filters_are_flagged_before_running(profile):
    out, _ = assess("How do graduation rates differ by region?", profile, DATA)
    plan = out["plan"]
    plan["preprocessing"]["filters"] = [{"column": "year", "op": "==", "value": 1990}]
    assert any("outside the data" in w for w in validate(plan, profile)[1])
    plan["preprocessing"]["filters"] = [{"column": "year", "op": "between", "value": [2020, 2015]}]
    assert any("smaller value first" in e for e in validate(plan, profile)[0])
    plan["preprocessing"]["filters"] = [{"column": "region", "op": "between", "value": [1, 2]}]
    assert any("needs a number column" in e for e in validate(plan, profile)[0])
    plan["preprocessing"]["filters"] = [{"column": "region", "op": "==", "value": "Atlantis"}]
    assert any("has no value 'Atlantis'" in w for w in validate(plan, profile)[1])


def test_per_and_between_are_not_groupings(profile):
    out, _ = assess("Do larger districts spend more per pupil?", profile, DATA)
    a = out["assessment"]
    assert a["coverage"]["missing_groups"] == [] and not any("by “pupil”" in r["text"] for r in a["reasons"])
    assert [p["column"] for p in a["coverage"]["parts"]] == ["per_pupil_spending"]  # one part, not two


def test_columns_matched_by_one_word_are_shown_not_called_missing(profile):
    out, _ = assess("Is spending related to graduation rates in Title I districts?", profile, DATA)
    spending = next(p for p in out["assessment"]["coverage"]["parts"] if p["text"] == "spending")
    assert spending["column"] == "per_pupil_spending" and spending["status"] in {"used", "unused"}
    out, _ = assess("Does teacher experience affect graduation rates?", profile, DATA)
    part = out["assessment"]["coverage"]["parts"][0]
    assert part["check"] and "“experience” matched nothing" in part["note"]


def test_a_subset_no_column_matches_makes_the_answer_partial(profile):
    out, _ = assess("Is spending associated with graduation rates in Texas?", profile, DATA)
    a = out["assessment"]
    assert a["answerable"] == "partial" and a["coverage"]["missing_restrictions"] == ["Texas"]
    assert any("subset" in r["text"] for r in a["reasons"])


def test_in_filters_must_be_lists(profile):
    out, _ = assess("Compare graduation rates in the South and the West", profile, DATA)
    plan = out["plan"]
    plan["preprocessing"]["filters"] = [{"column": "region", "op": "in", "value": "South, West"}]
    errors, _ = validate(plan, profile)
    assert any("needs one or more values" in e for e in errors)


def test_controls_never_push_out_the_predictor_and_trend_questions_keep_their_roles():
    from app.services.datasets.questions import assess

    prof = _profile_csv("ctl", "year,state,income,score,age\n" + "".join(
        f"{2000 + i % 21},{['Texas', 'Ohio'][i % 2]},{30 + i % 17},{50 + (i * 7) % 23},{20 + i % 40}\n"
        for i in range(400)))
    out, _ = assess("Does income predict score, controlling for age?", prof, {"name": "ctl.csv"})
    assert out["assessment"]["variables"].get("features") == ["income", "age"] or \
        set(out["assessment"]["variables"].get("predictors") or out["assessment"]["variables"].get("features")) == {"income", "age"}
    out, _ = assess("Did score increase over the years?", prof, {"name": "ctl.csv"})
    a = out["assessment"]
    assert a["method"] == "time_trend" and a["variables"]["value"] == "score" and not a["causal_language"]
    out, _ = assess("Is income, not age, associated with score?", prof, {"name": "ctl.csv"})
    assert "age" not in str(out["assessment"]["variables"])
    out, _ = assess("Is income associated with score in 2019, 2020, and 2021?", prof, {"name": "ctl.csv"})
    sug = out["assessment"]["coverage"]["suggested_filters"]
    assert len(sug) == 1 and sug[0]["op"] == "in" and sug[0]["value"] == [2019, 2020, 2021]


def test_a_hand_added_filter_covers_the_suggestion_and_a_removed_one_is_said():
    from app.services.datasets.questions import unapplied_suggestions

    sug = [{"column": "state", "op": "==", "value": "Texas", "source": "in Texas"}]
    hand = {"suggested_filters": sug, "preprocessing": {"filters": [{"column": "state", "op": "in", "value": ["Texas"]}]}}
    assert unapplied_suggestions(hand) == ([], [])
    wider = {"suggested_filters": sug, "preprocessing": {"filters": [{"column": "state", "op": "in",
                                                                       "value": ["Texas", "Ohio"]}]}}
    assert unapplied_suggestions(wider)[0]      # Texas and Ohio is not the subset "in Texas" names
    pending, set_aside = unapplied_suggestions({"suggested_filters": [{**sug[0], "added": True}],
                                                "preprocessing": {"filters": []}})
    assert not pending and set_aside            # added, then its filter removed: said in the caveat
    pending, set_aside = unapplied_suggestions({"suggested_filters": sug, "preprocessing": {"filters": []}})
    assert pending and not set_aside


def test_malformed_plans_are_refused_before_saving_and_opposite_filters_do_not_apply_a_suggestion(client, assets):
    import time

    from app.services.datasets.questions import unapplied_suggestions

    sug = [{"column": "sex", "op": "==", "value": "Female", "source": "for women"}]
    opposite = {"suggested_filters": sug, "preprocessing": {"filters": [{"column": "sex", "op": "==", "value": "Male"}]}}
    assert unapplied_suggestions(opposite)[0]                     # men are not what "for women" asked for

    p = client.post("/api/projects", json={"kind": "dataset", "title": "Shapes"}).json()
    try:
        with (assets / "district_indicators.csv").open("rb") as f:
            client.post(f"/api/projects/{p['id']}/files", data={"role": "data"}, files={"file": ("d.csv", f)})
        for _ in range(120):
            if client.get(f"/api/datasets/{p['id']}").json()["profile"]:
                break
            time.sleep(0.5)
        plan = client.post(f"/api/datasets/{p['id']}/assess", json={"question": "How do graduation rates differ by "
                                                                                 "locale?"}).json()["plan"]
        for bad in ({**plan["data"], "preprocessing": "x"},
                    {**plan["data"], "preprocessing": {**plan["data"]["preprocessing"], "filters": "abc"}},
                    {**plan["data"], "preprocessing": {**plan["data"]["preprocessing"], "filters": [1, 2]}},
                    {**plan["data"], "preprocessing": None}, {**plan["data"], "variables": None}):
            r = client.put(f"/api/plans/{plan['id']}", json={"data": bad})
            assert r.status_code == 422, r.text
        assert client.get(f"/api/plans/{plan['id']}").status_code == 200   # nothing was saved
        data = plan["data"]
        data["preprocessing"]["filters"] = [{"column": "grad_rate", "op": ">", "value": "1e999"}]
        view = client.put(f"/api/plans/{plan['id']}", json={"data": data}).json()
        assert any("finite number" in e for e in view["errors"])
        for value in (None, ""):
            data["preprocessing"]["filters"] = [{"column": "grad_rate", "op": "==", "value": value}]
            view = client.put(f"/api/plans/{view['id']}", json={"data": data}).json()
            assert any("needs a value" in e for e in view["errors"]), (value, view["errors"])

        # Simultaneous corrections of different columns are all kept (read and written under the state lock).
        from concurrent.futures import ThreadPoolExecutor

        cols = [c["name"] for c in client.get(f"/api/datasets/{p['id']}").json()["profile"]["columns"]
                if c["kind"] == "numeric"][:6]
        with ThreadPoolExecutor(6) as ex:
            codes = list(ex.map(lambda c: client.put(f"/api/datasets/{p['id']}/column-types",
                                                     json={"column": c, "kind": "categorical"}).status_code, cols))
        assert codes == [200] * len(cols)
        kept = client.get(f"/api/datasets/{p['id']}").json()["project"]["state"]["column_overrides"]
        assert set(cols) <= set(kept), (cols, kept)
    finally:
        client.delete(f"/api/projects/{p['id']}")


def test_titles_are_clipped_at_a_word_and_an_average_of_two_columns_is_described():
    from app.services.common import clip
    from app.services.datasets.questions import STRONG_DESCRIBE

    t = clip("Variant · Extreme values of grad_rate: dropped " + "word " * 80)
    assert len(t) <= 300 and t.endswith("…") and not t[:-1].endswith(" ")
    assert STRONG_DESCRIBE.search("What is the average graduation rate and math proficiency?")
    assert not STRONG_DESCRIBE.search("Is the average graduation rate associated with spending?")


def test_describing_an_average_never_overrides_a_trend_a_prediction_a_cluster_or_a_cause():
    import random

    from app.services.datasets.questions import assess

    rnd = random.Random(5)
    lines = ["district_id,year,grad_rate,spending,math_score"]
    for d in range(60):
        for y in (2015, 2016, 2017, 2018, 2019):
            lines.append(f"D{d:03d},{y},{rnd.uniform(60, 95):.1f},{rnd.uniform(8, 20):.2f},{rnd.uniform(30, 90):.1f}")
    prof = _profile_csv("intents", "\n".join(lines) + "\n")

    def method(q: str) -> tuple[str | None, dict]:
        a = assess(q, prof, {"name": "intents.csv", "file_id": "x", "sha256": "y"})[0]["assessment"]
        return a.get("method"), a.get("variables") or {}
    assert method("What is the average grad rate and math score?") == (
        "descriptive", {"variables": ["grad_rate", "math_score"], "group": None})
    assert method("What is the average grad rate over time?")[0] == "time_trend"
    assert method("What is the average grad rate by year?")[0] == "time_trend"
    assert method("What is the average effect of spending on grad rate?")[0] == "regression"
    assert method("What is the median grad rate, and does spending predict it?")[0] == "prediction"
    assert method("What is the typical cluster of districts?")[0] == "clustering"


def test_cramers_v_uses_the_uncorrected_chi_square_and_shares_are_not_rounded(profile, assets):
    """On a 2 × 2 table the p-value keeps Yates' correction (scipy's default) but Cramér's V is defined from the
    uncorrected statistic; the highest and lowest shares are kept unrounded for the summary."""
    import numpy as np
    import pandas as pd
    from scipy import stats

    out, _ = assess("How does title1 differ by locale?", profile, DATA)
    plan = out["plan"]
    plan.setdefault("preprocessing", {})["filters"] = [{"column": "locale", "op": "in", "value": ["Rural", "Town"]}]
    assert not validate(plan, profile)[0]
    job = new_job_dir("test")
    shutil.copyfile(assets / "district_indicators.csv", job / "inputs" / "district_indicators.csv")
    (job / "code" / "main.py").write_text(generate_code(plan, profile))
    sel, res = execute(job, "template")
    result = collect_outputs(job, job / "c")["result"]
    shutil.rmtree(job)
    assert res.exit_code == 0, res.stderr[-3000:]
    counts = next(t for t in result["tables"] if t["id"] == "counts")  # the run's own table, after preparation
    ct = pd.DataFrame(counts["rows"], columns=counts["columns"]).set_index(counts["columns"][0]).astype(float)
    assert ct.shape == (2, 2)
    plain = stats.chi2_contingency(ct, correction=False)[0]
    v = result["values"]
    assert abs(v["effect_size"] - np.sqrt(plain / ct.values.sum())) < 1e-12
    assert abs(v["p"] - stats.chi2_contingency(ct)[1]) < 1e-12  # Yates-corrected
    share = 100 * ct.div(ct.sum(axis=1), axis=0)[v["level"]]
    assert abs(v["top_mean"] - share.max()) < 1e-12 and abs(v["bottom_mean"] - share.min()) < 1e-12
    assert second_way.compare(result)["n_differ"] == 0


def test_explain_numbers_of_a_dataset_analysis(profile, assets):
    """7.2: a coefficient, a metric and a table cell of an analysis open where they came from."""
    from app.models import Run
    from app.services.explain import cell_keys, explain

    out, _ = assess(QUESTIONS["regression"], profile, DATA)
    plan = out["plan"]
    code = generate_code(plan, profile)
    job = new_job_dir("test")
    shutil.copyfile(assets / "district_indicators.csv", job / "inputs" / "district_indicators.csv")
    (job / "code" / "main.py").write_text(code)
    sel, res = execute(job, "template")
    result = collect_outputs(job, job / "c")["result"]
    shutil.rmtree(job)
    assert res.exit_code == 0, res.stderr[-2000:]
    result["crosscheck"] = second_way.compare(result)
    run = Run(id="r2", kind="analysis", code=code, outputs=result, plan_snapshot=plan, status="succeeded",
              code_origin="template")
    key = next(k for k in result["values"] if k.startswith("coef:") and k != "coef:Intercept")
    e = explain(run, key)
    assert e["printed"]["table_id"] == "coefficients" and e["printed"]["column"] == "estimate"
    assert "fit = smf.ols" in e["code"][0]["text"] and e["second"]["status"] == "agree"
    assert any(s["notes"] for s in e["steps"])                      # the listwise-deletion decision, at least
    m = explain(run, "metric:R²")
    assert m["value"] == next(x["value"] for x in result["metrics"] if x["name"] == "R²")
    assert any("add_metric('R²'" in c["text"] for c in m["code"]) and "fit = smf.ols" in m["code"][0]["text"]
    assert m["second"]["status"] == "agree" and m["label"] == "R²"           # the tile gets the whole explanation
    with pytest.raises(KeyError):
        explain(run, "cell:coefficients:1:term")                               # a text cell is not a number
    with pytest.raises(KeyError):
        explain(run, "model")                                                  # nor a recorded text value
    ck = cell_keys(run)
    assert set(ck["coefficients"].values()) >= {k for k in result["values"] if k.startswith(("coef:", "se:", "p:"))}
    other = explain(run, "cell:vif:0:VIF") if any(t["id"] == "vif" for t in result["tables"]) else None
    if other:
        assert "key" not in other and "add_table('vif'" in other["code"][0]["text"]


def _run_plan_on(name: str, text: str, plan: dict, profile: dict) -> dict:
    job = new_job_dir("test")
    (job / "inputs" / f"{name}.csv").write_text(text)
    (job / "code" / "main.py").write_text(generate_code(plan, profile))
    sel, res = execute(job, "template")
    result = collect_outputs(job, job / "c")["result"]
    shutil.rmtree(job)
    assert res.exit_code == 0, res.stderr[-3000:]
    result["crosscheck"] = second_way.compare(result, "analysis")
    return result


def _regression_plan(name: str, outcome: str, predictors: list[str], profile: dict, **options) -> dict:
    plan = None
    for col in [outcome, "revenue"] + [c["name"] for c in profile["columns"]]:  # any question that drafts a plan
        out, _ = assess(f"Which factors are associated with {col}?", profile,
                        {"file_id": name, "name": f"{name}.csv", "sha256": "x"})
        if out["plan"]:
            plan = out["plan"]
            break
    assert plan, out
    plan["method"] = "regression"
    plan["variables"] = {"outcome": outcome, "predictors": predictors}
    plan["options"] = {**(plan.get("options") or {}), **options}
    return plan


def test_second_computation_on_awkward_but_legitimate_models():
    """The 7.1 re-check: an outlier is not separation; real separation, a constant or duplicated column and a huge
    outcome scale are said plainly and never flagged as a difference; one failure keeps the rest."""
    import random
    from decimal import Decimal

    rnd = random.Random(7)
    rows = ["y,x,z,x_twice,d,revenue,sep_x,sep_y,grp,const_y,Q1: score,Intercept"]
    for i in range(300):
        x = 40.0 if i == 0 else rnd.gauss(0, 1)
        z = rnd.gauss(0, 1)
        y = 1 if i == 0 else int(rnd.random() < 1 / (1 + 2.718281828 ** (-(0.8 * x - 0.2 * z))))
        d = i % 2
        sep_x = rnd.gauss(0, 1)
        rows.append(f"{y},{x:.6f},{z:.6f},{Decimal(f'{x:.6f}') * 2},{d},{1.5e9 + rnd.gauss(0, 1e8):.2f},{sep_x:.6f},{int(sep_x > 0)},"
                    f"{'a' if i < 150 else 'b'},{10.5 if i < 150 else 20.5},{rnd.gauss(5, 1):.4f},{rnd.gauss(0, 1):.4f}")
    text = "\n".join(rows) + "\n"
    prof = _profile_csv("awk", text)
    # A valid outlier: statsmodels converges and the second computation agrees (no "separation")
    res = _run_plan_on("awk", text, _regression_plan("awk", "y", ["x", "z"], prof), prof)
    cc = res["crosscheck"]
    assert cc["n_differ"] == 0 and cc["n_unchecked"] == 0 and cc["n_agree"] >= 12, cc
    # Real separation: not recomputed, said, and the summary warns
    plan = _regression_plan("awk", "sep_y", ["sep_x"], prof)
    res = _run_plan_on("awk", text, plan, prof)
    cc = res["crosscheck"]
    assert cc["n_agree"] == 0 and cc["n_unchecked"] >= 6 and "separation" in cc["summary"], cc
    caveats = " ".join(interpret(plan, res)["caveats"])
    assert "could not be computed a second way" in caveats and "separation" in caveats
    # A duplicated column: degrees of freedom from the rank, nothing flagged, the column named
    res = _run_plan_on("awk", text, _regression_plan("awk", "revenue", ["x", "x_twice", "d"], prof), prof)
    cc = res["crosscheck"]
    assert cc["n_differ"] == 0, [r for r in cc["rows"] if r["status"] == "differ"]
    assert any("x_twice" in n and "not identified" in n for n in cc["notes"])
    # A huge outcome scale with a coefficient that is zero either way: noise is not a difference
    res = _run_plan_on("awk", text, _regression_plan("awk", "revenue", ["d"], prof), prof)
    assert res["crosscheck"]["n_differ"] == 0
    # Labels: a colon in a column name, and a column named Intercept kept apart from the intercept
    res = _run_plan_on("awk", text, _regression_plan("awk", "y", ["Q1: score", "Intercept"], prof), prof)
    cc = res["crosscheck"]
    labels = {r["key"]: r["label"] for r in cc["rows"]}
    assert labels["coef:Q1: score"] == "Coefficient on Q1: score"
    assert "coef:Intercept (column)" in labels and "coef:Intercept" in labels
    assert cc["n_differ"] == 0 and cc["n_unchecked"] == 0
    # Two groups that do not vary: the means and the difference are recomputed, the t test is said to be undefined
    out, _ = assess("How does revenue differ by grp?", prof, {"file_id": "awk", "name": "awk.csv", "sha256": "x"})
    plan = out["plan"]
    assert plan and plan["method"] == "group_comparison", out
    plan["variables"] = {"outcome": "const_y", "group": "grp"}
    plan["column_types"] = {**(plan.get("column_types") or {}), "const_y": "numeric"}  # as a type correction would
    res = _run_plan_on("awk", text, plan, prof)
    cc = res["crosscheck"]
    keys = {r["key"] for r in cc["rows"] if r["status"] == "agree"}
    assert {"mean:a", "mean:b", "diff", "top_mean", "bottom_mean"} <= keys, cc
    assert not any(s["key"] == "check" for s in cc["skipped"])
    assert res["values"]["test"] == "none" and "p" not in res["values"]      # no test where nothing varies
    assert any(s["key"] == "p" and "neither group varies" in s["why"] for s in cc["skipped"])


def test_second_computation_on_ill_conditioned_and_degenerate_data():
    """The 7.1 re-check: robust errors in a nearly collinear model agree (both from the decomposition of the design);
    a correlation with a column named Intercept checks the right pair; groups that vary only by rounding noise get no
    test; a column left constant does not crash the summary; a model whose estimates do not exist is not read out."""
    import random

    rnd = random.Random(11)
    rows = ["yv,x1,x2,z,Intercept,out,band,grp,noisy,sep_x,sep_y"]
    for i in range(400):
        x1, z = rnd.gauss(0, 1), rnd.gauss(0, 1)
        icpt = rnd.gauss(0, 1)
        sep_x = rnd.gauss(0, 1)
        rows.append(f"{1 + x1 + z + rnd.gauss(0, 1):.6f},{x1:.9f},{x1 + rnd.gauss(0, 1e-6):.12f},{z:.6f},{icpt:.6f},"
                    f"{icpt + rnd.gauss(0, 0.5):.6f},{'low' if i % 2 else 'high'},{'A' if i < 7 else 'B'},"
                    f"{0.1 if i < 7 else 0.3},{sep_x:.6f},{int(sep_x > 0)}")
    text = "\n".join(rows) + "\n"
    prof = _profile_csv("ill", text)
    res = _run_plan_on("ill", text, _regression_plan("ill", "yv", ["x1", "x2", "z"], prof), prof)
    cc = res["crosscheck"]
    assert cc["n_differ"] == 0, [r for r in cc["rows"] if r["status"] == "differ"]      # HC1, condition number ~1e6
    out, _ = assess("Is there a relationship between Intercept and out?", prof, {"file_id": "ill", "name": "ill.csv", "sha256": "x"})
    plan = out["plan"]
    plan["method"], plan["variables"] = "correlation", {"variables": ["Intercept", "out", "z"]}
    res = _run_plan_on("ill", text, plan, prof)
    assert res["crosscheck"]["n_differ"] == 0 and not res["crosscheck"]["unchecked"], res["crosscheck"]
    assert res["values"]["top_a"] == "Intercept (column)"
    # Groups of 0.1 and 0.3 (float noise): no t test, no effect size
    out, _ = assess("How does yv differ by grp?", prof, {"file_id": "ill", "name": "ill.csv", "sha256": "x"})
    plan = out["plan"]
    plan["method"], plan["variables"] = "group_comparison", {"outcome": "noisy", "group": "grp"}
    plan["column_types"] = {**(plan.get("column_types") or {}), "noisy": "numeric"}
    res = _run_plan_on("ill", text, plan, prof)
    assert res["values"]["test"] == "none" and "effect_size" not in res["values"] and res["crosscheck"]["n_differ"] == 0
    assert "no test or effect size" in " ".join(interpret(plan, res)["findings"])
    # A filter that leaves a predictor constant: the summary is written, the column is said to be not identified
    plan = _regression_plan("ill", "yv", ["x1", "band"], prof)
    plan["column_types"] = {**(plan.get("column_types") or {}), "band": "categorical"}
    plan.setdefault("preprocessing", {})["filters"] = [{"column": "band", "op": "==", "value": "low"}]
    res = _run_plan_on("ill", text, plan, prof)
    summary = interpret(plan, res)
    assert summary["headline"] and res["crosscheck"]["n_differ"] == 0
    # Separation: the estimates do not exist, so the summary does not read them out
    plan = _regression_plan("ill", "sep_y", ["sep_x"], prof)
    res = _run_plan_on("ill", text, plan, prof)
    cc = res["crosscheck"]
    assert cc["unreliable"] and all("do not exist" in u["why"] for u in cc["unreliable"])
    summary = interpret(plan, res)
    assert summary["headline"].startswith("The model's estimates are not reliable") and not summary["findings"]
