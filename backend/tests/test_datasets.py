"""Offering 2: profiling checks, question assessment, and every analysis method end to end in the sandbox."""
import json
import shutil

import pytest

from app.config import settings
from app.models import StoredFile
from app.services.datasets.codegen import generate_code
from app.services.datasets.interpret import interpret
from app.services.datasets.questions import assess, suggestions, validate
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
    used = set(sum([v if isinstance(v, list) else [v] for v in a["variables"].values() if v], []))
    missing = [c for c in a["columns_mentioned"] if c not in used and c != "district_id"]
    if missing:   # the chosen method left part of the question out: it must say so
        assert a["answerable"] == "partial" and set(a["unused_columns"]) == set(missing)
        assert any("seems to also refer to" in r["text"] for r in a["reasons"])
