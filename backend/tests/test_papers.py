"""Offering 1: document parsing, evidence labels, quote verification, reproduction + comparison."""
import json
import re
import shutil

import pytest

from app.config import settings
from app.models import StoredFile
from app.services.execution import second_way
from app.services.execution.runner import collect_outputs, execute, new_job_dir, run_system_script
from app.services.papers import assistant
from app.services.papers.document import build_document, find_quote
from app.services.papers.guide import apply_edits, build_guide
from app.services.papers.reproduction import compare, detect_targets, draft_plan, generate_code, parse_table
from app.services.papers.supplements import parse_codebook, scan_code
from app.services.papers.walkthrough import build_walkthrough_heuristic


def _stored(assets, name, role, fid):
    d = settings.data_dir / "projects" / "t" / "files" / fid
    d.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(assets / name, d / name)
    return StoredFile(id=fid, project_id="t", role=role, original_name=name,
                      stored_path=f"projects/t/files/{fid}/{name}")


@pytest.fixture(scope="module")
def sample(assets):
    pdf = _stored(assets, "rural_broadband_paper.pdf", "paper", "p1")
    data = _stored(assets, "rural_broadband_survey.csv", "data", "d1")
    code = _stored(assets, "rural_broadband_analysis.py", "code", "c1")
    cb = _stored(assets, "rural_broadband_codebook.md", "codebook", "k1")
    ext = run_system_script("extract_pdf.py", [pdf], {"path": "inputs/rural_broadband_paper.pdf"})
    assert ext["ok"], ext
    doc = build_document(ext["result"], "p1", pdf.original_name)
    prof = run_system_script("profile_dataset.py", [data], {"path": "inputs/rural_broadband_survey.csv"})
    assert prof["ok"], prof
    hits = scan_code(code)
    codebook = parse_codebook(cb)
    wt = build_walkthrough_heuristic(doc, prof["result"], codebook, hits, {"has_data": True})
    return {"doc": doc, "profile": prof["result"], "hits": hits, "codebook": codebook, "wt": wt}


def test_document_structure(sample):
    doc = sample["doc"]
    titles = [s["title"] for s in doc["sections"]]
    assert "4 Methods" in titles and "5 Results" in titles
    labels = [c["label"] for c in doc["captions"]]
    assert labels == ["Table 1", "Table 2", "Figure 1"]
    assert all(s["page"] >= 1 for s in doc["sentences"])


def test_walkthrough_labels_and_sources(sample):
    wt = sample["wt"]
    for t in wt["topics"]:
        for it in t["items"]:
            assert it["evidence"] in {"stated", "supplement", "inferred", "missing"}
            if it["evidence"] == "stated":
                # every stated item quotes a passage that really exists in the PDF text
                assert it["sources"] and find_quote(sample["doc"], it["sources"][0]["quote"]) is not None
            if it["evidence"] == "supplement":
                assert it["sources"][0].get("line")
    design = next(t for t in wt["topics"] if t["key"] == "design")["items"][0]
    assert design["evidence"] == "inferred" and "cross-sectional" in design["text"].lower()
    unclear = {i.get("check"): i for t in wt["topics"] if t["key"] == "unclear" for i in t["items"]}
    assert "standard_errors" in unclear and "log_zero" in unclear and "weights" in unclear
    assert unclear["log_zero"]["resolution"]["evidence"] == "supplement"  # resolved by the authors' code


def test_llm_quotes_are_verified(sample, monkeypatch):
    class FakeProvider:
        name, model = "fake", "fake-1"

        def complete_json(self, **_):
            return {"items": [
                {"topic": "question", "text": "Real quote", "evidence": "stated", "note": "",
                 "quotes": [{"page": 1, "quote": "This paper examines whether household broadband access is associated "
                                                 "with employment"}]},
                {"topic": "findings", "text": "Invented claim", "evidence": "stated", "note": "",
                 "quotes": [{"page": 2, "quote": "broadband doubled wages in every county we studied"}]},
            ]}

    monkeypatch.setattr(assistant, "get_provider", lambda: FakeProvider())
    out, stamp = assistant.build_walkthrough(sample["doc"], sample["profile"], sample["codebook"], sample["hits"],
                                             {"has_data": True})
    items = {i["text"]: i for t in out["topics"] for i in t["items"]}
    assert items["Real quote"]["evidence"] == "stated"
    assert items["Invented claim"]["evidence"] == "inferred"
    assert "could not be found" in items["Invented claim"]["note"]
    assert stamp["unverified_quotes_downgraded"] == 1


def test_parse_regression_table():
    cap = {"body_lines": ["(1) (2)", "Broadband access 0.097*** 0.060**", "(0.026) (0.027)", "Controls No Yes",
                          "Observations 1,500 1,500", "R-squared 0.009 0.112"]}
    t = parse_table(cap)
    assert t["classification"] == "regression" and t["columns"] == ["(1)", "(2)"]
    row = t["rows"][0]
    assert row["values"][0]["value"] == 0.097 and row["values"][0]["stars"] == 3
    assert row["se"][1]["value"] == 0.027


def _run_code(code, assets):
    job = new_job_dir("test")
    shutil.copyfile(assets / "rural_broadband_survey.csv", job / "inputs" / "rural_broadband_survey.csv")
    (job / "code" / "main.py").write_text(code)
    sel, res = execute(job, "template")
    out = collect_outputs(job, job / "collected")
    shutil.rmtree(job)
    assert res.exit_code == 0, res.stderr[-2000:]
    return out["result"]


def _run_plan(plan, assets):
    result = _run_code(generate_code(plan), assets)
    # 7.1: every headline number computed a second way agrees with the main computation
    result["crosscheck"] = second_way.compare(result)
    cc = result["crosscheck"]
    assert cc and cc["n_agree"] > 0 and cc["n_differ"] == 0 and not cc["skipped"], cc
    return compare(plan, result, "succeeded")


def test_reproduces_table_2_and_detects_discrepancy(sample, assets):
    targets = {t["id"]: t for t in detect_targets(sample["doc"])}
    data = {"file_id": "d1", "name": "rural_broadband_survey.csv", "sha256": "x"}
    plan = draft_plan(targets["table-2"], sample["doc"], sample["wt"], sample["profile"], sample["hits"], data, [])
    cmp = _run_plan(plan, assets)
    assert cmp["verdict"] == "matched" and cmp["n_checked"] == 8
    # Changing the ambiguous zero-income decision changes the sample -> mismatch with explained causes
    for d in plan["sample"]["decisions"]:
        if d["kind"] == "log_zero":
            d["choice"], d["user_changed"] = "log1p", True
    cmp2 = _run_plan(plan, assets)
    assert cmp2["verdict"] in {"not_matched", "partial"}
    assert any(c["title"] == "Different analytic sample" for c in cmp2["causes"])


def test_reproduces_table_1_and_figure_is_unchecked(sample, assets):
    targets = {t["id"]: t for t in detect_targets(sample["doc"])}
    data = {"file_id": "d1", "name": "rural_broadband_survey.csv", "sha256": "x"}
    p1 = draft_plan(targets["table-1"], sample["doc"], sample["wt"], sample["profile"], sample["hits"], data, [])
    assert _run_plan(p1, assets)["verdict"] == "matched"
    pf = draft_plan(targets["figure-1"], sample["doc"], sample["wt"], sample["profile"], sample["hits"], data, [])
    assert _run_plan(pf, assets)["verdict"] == "could_not_check"


def test_guide_labels_and_user_edits(sample):
    targets = detect_targets(sample["doc"])
    g = build_guide(sample["doc"], sample["wt"], sample["profile"], sample["hits"],
                    {"data": {"name": "d.csv", "sha256": "x"}, "code": [], "codebook": None}, targets)
    assert {s["stage"] for s in g["steps"]} == {"materials", "environment", "data_prep", "analysis", "outputs"}
    steps = g["steps"] + [{"id": "", "stage": "analysis", "title": "My check", "instructions": "x"}]
    steps[0] = {**steps[0], "instructions": "changed"}
    edited = apply_edits(g, steps)
    assert edited["steps"][0]["edited"] is True and edited["steps"][0]["evidence"] == g["steps"][0]["evidence"]
    assert edited["steps"][-1]["evidence"] == "user"
    # details nobody can decide (e.g. software versions) are assumptions to record, not decisions
    assert any(s["status"] == "assumption" and s["title"].startswith("Unresolved") for s in g["steps"])
    assert g["summary"]["assumptions"] >= 1


def test_guide_decisions_prefill_plans_and_weights_follow_the_decision(sample):
    from app.services.papers.reproduction import apply_guide_decisions, weight_column

    targets = {t["id"]: t for t in detect_targets(sample["doc"])}
    data = {"file_id": "d1", "name": "rural_broadband_survey.csv", "sha256": "x"}
    g = build_guide(sample["doc"], sample["wt"], sample["profile"], sample["hits"],
                    {"data": data, "code": [], "codebook": None}, list(targets.values()))
    steps = [dict(s) for s in g["steps"]]
    dec_step = next(s for s in steps if (s.get("decision") or {}).get("id", "").startswith("zero_"))
    # The client cannot invent options; it can only pick one of the system's.
    dec_step["decision"] = {**dec_step["decision"], "choice": "log1p", "options": [{"value": "rm -rf", "label": "x"}]}
    edited = apply_edits(g, steps)
    d = next(s for s in edited["steps"] if s["id"] == dec_step["id"])["decision"]
    assert d["choice"] == "log1p" and d["user_set"] is True and {o["value"] for o in d["options"]} == {"drop", "log1p"}

    plan = draft_plan(targets["table-2"], sample["doc"], sample["wt"], sample["profile"], sample["hits"], data, [])
    applied = apply_guide_decisions(plan, edited)
    pd = next(x for x in plan["sample"]["decisions"] if x["id"] == d["id"])
    assert applied == [d["id"]] and pd["choice"] == "log1p" and pd["evidence"] == "user" and pd["from_guide"]

    # Choosing "weighted" in the weights decision changes the generated code.
    sample_part = {"weights": {"column": None}, "decisions": [
        {"id": "weights", "choice": "wt", "options": [{"value": "none"}, {"value": "wt"}]}]}
    assert weight_column(sample_part) == "wt"
    sample_part["decisions"][0]["choice"] = "none"
    assert weight_column(sample_part) is None


def test_comparison_records_values_checked_against_the_pdf(sample):
    targets = {t["id"]: t for t in detect_targets(sample["doc"])}
    data = {"file_id": "d1", "name": "rural_broadband_survey.csv", "sha256": "x"}
    plan = draft_plan(targets["table-2"], sample["doc"], sample["wt"], sample["profile"], sample["hits"], data, [])
    assert all(c["source"]["row"] for c in plan["comparisons"])  # the UI locates each value by its printed row
    plan["comparisons"][0]["verified"] = plan["comparisons"][1]["verified"] = True
    assert all(isinstance(c["source"]["col"], int) for c in plan["comparisons"])  # printed column, for highlighting
    # an edited value and a value the reviewer added count as entered, not read from the PDF
    plan["comparisons"][2].update({"printed_raw": plan["comparisons"][2]["reported_raw"], "reported_raw": "0.061",
                                   "reported": 0.061})
    plan["comparisons"].append({"id": "u1", "label": "Mine", "key": "n:sample", "kind": "n", "reported": 1,
                                "reported_raw": "1", "tolerance": {"type": "abs", "value": 0}, "evidence": "user"})
    cmp = compare(plan, {"values": {}}, "succeeded")
    n = len(plan["comparisons"])
    assert cmp["n_verified"] == 2 and cmp["n_entered"] == 2 and cmp["n_reported"] == n
    assert cmp["rows"][0]["verified"] is True and cmp["rows"][2]["origin"] == "entered" and cmp["rows"][0]["origin"] == "pdf"
    from app.services.papers.reproduction import provenance_sentence
    assert provenance_sentence(cmp) == (f"2 of {n} reported values were marked as checked against the PDF before "
                                        f"approval; 2 were entered or edited by the reviewer; {n - 2} were read from "
                                        "the PDF text automatically.")
    assert provenance_sentence({"rows": []}) == ""   # runs made before this was recorded say nothing


def test_plan_diff_names_the_changed_decision(sample):
    import copy

    from app.services.compare import plan_diff

    targets = {t["id"]: t for t in detect_targets(sample["doc"])}
    data = {"file_id": "d1", "name": "rural_broadband_survey.csv", "sha256": "x"}
    a = draft_plan(targets["table-2"], sample["doc"], sample["wt"], sample["profile"], sample["hits"], data, [])
    b = copy.deepcopy(a)
    assert plan_diff(a, b) == []
    for d in b["sample"]["decisions"]:
        if d["kind"] == "log_zero":
            d["choice"], d["rationale"] = "log1p", "changed"   # rationale is provenance, not a setting
    b["sample"]["filters"][0]["value"] = [18, 64]
    rows = {r["path"]: r for r in plan_diff(a, b)}
    assert set(rows) == {"decision.zero_household_income", "sample.filters"}
    assert rows["decision.zero_household_income"]["a"] == "Drop rows with values ≤ 0"
    assert rows["decision.zero_household_income"]["b"] == "Use log(1 + x) and keep zeros"
    assert "18–64" in rows["sample.filters"]["b"]
    # a changed tolerance is its own row, not a blob of every compared value
    b2 = copy.deepcopy(a)
    b2["comparisons"][0]["tolerance"] = {"type": "abs", "value": 0.05, "label": "±0.05"}
    (only,) = plan_diff(a, b2)
    assert only["label"].startswith("Tolerance: ") and only["b"] == "0.05"


def test_variant_specs_all_combinations_or_one_at_a_time():
    from app.services.variants import MAX_VARIANTS, proposed_specs

    def dec(i, n, choice="0"):
        return {"id": f"d{i}", "question": f"q{i}", "choice": choice, "options": [{"value": str(k), "label": f"o{k}"} for k in range(n)]}

    mode, specs = proposed_specs({"sample": {"decisions": [dec(1, 2), dec(2, 2), dec(3, 2)]}})
    assert mode == "all" and len(specs) == 7 and {"d1": "0", "d2": "0", "d3": "0"} not in specs
    mode, specs = proposed_specs({"sample": {"decisions": [dec(1, 2), dec(2, 4), dec(3, 2)]}})  # 16 combos > 8 + 1
    assert mode == "one_at_a_time" and len(specs) == 5
    assert all(sum(v != "0" for v in s.values()) == 1 for s in specs)
    mode, specs = proposed_specs({"sample": {"decisions": [dec(i, 4) for i in range(5)]}})
    assert len(specs) == MAX_VARIANTS
    assert proposed_specs({"sample": {"decisions": []}}) == ("none", [])


def test_the_second_computation_catches_hc0_reported_as_hc1_for_logit(sample, assets):
    """statsmodels computes HC0 for a logit whatever HC type is asked for. The template now gets true HC1; the
    template as it was before 7.1 is caught by the second computation."""
    targets = {t["id"]: t for t in detect_targets(sample["doc"])}
    data = {"file_id": "d1", "name": "rural_broadband_survey.csv", "sha256": "x"}
    plan = draft_plan(targets["table-2"], sample["doc"], sample["wt"], sample["profile"], sample["hits"], data, [])
    plan["analysis"]["model"] = "logit"
    assert {d["id"]: d["choice"] for d in plan["sample"]["decisions"]}["se_type"] == "HC1"
    code = generate_code(plan)
    assert "cov_kwds={'groups': np.arange(len(_model.endog))}" in code
    fixed = _run_code(code, assets)
    cc = second_way.compare(fixed)
    assert cc["n_differ"] == 0 and cc["n_agree"] > 20
    old = re.sub(r"    _model = smf\.logit\((.*?)\)\n    fit = _model\.fit\(disp=0, cov_type='cluster'[^\n]*\n",
                 r"    fit = smf.logit(\1).fit(disp=0, cov_type='HC1')\n", code)
    assert old != code and "np.arange(len(_model.endog))" not in old
    cc_old = second_way.compare(_run_code(old, assets))
    differ = set(cc_old["differ_keys"])
    assert differ and all(k.split(":")[0] in {"se", "p"} for k in differ), differ
    assert {r["key"] for r in cc_old["rows"] if r["key"].startswith("coef:")} <= {r["key"] for r in cc_old["rows"] if r["status"] == "agree"}
    # A different estimator: HC2/HC3 have no logit version here, so HC1 is used and the run says so
    for d in plan["sample"]["decisions"]:
        if d["id"] == "se_type":
            d["choice"] = "HC3"
    res3 = _run_code(generate_code(plan), assets)
    assert any("HC3 standard errors are not available for logit" in w for w in res3["warnings"])
    assert second_way.compare(res3)["n_differ"] == 0


def test_group_counts_and_shares_follow_the_row_definition(sample, assets):
    targets = {t["id"]: t for t in detect_targets(sample["doc"])}
    data = {"file_id": "d1", "name": "rural_broadband_survey.csv", "sha256": "x"}
    plan = draft_plan(targets["table-1"], sample["doc"], sample["wt"], sample["profile"], sample["hits"], data, [])
    g = plan["analysis"]["group"]
    plan["analysis"]["rows"] += [{"label": "Women (n)", "stat": "count", "variable": "female", "level": "1"},
                                 {"label": "Region given", "stat": "count", "variable": "region", "level": None},
                                 {"label": "Midwest", "stat": "mean", "variable": "region", "level": "Midwest"}]
    result = _run_code(generate_code(plan), assets)
    assert second_way.compare(result)["n_differ"] == 0
    v = result["values"]
    import pandas as pd

    df = pd.read_csv(assets / "rural_broadband_survey.csv").dropna(subset=[g, "female", "region"])
    # The plan's own sample steps may drop more rows; compare within the analytic sample's group sizes.
    for gv in (0, 1):
        n_group = v[f"stat:count:_|{g}={gv}"]
        women = v[f"stat:count:female:1|{g}={gv}"]
        assert 0 < women < n_group  # the number of women, not the group's size
        assert v[f"stat:count:region|{g}={gv}"] == n_group
        assert 0 < v[f"stat:mean:region:Midwest|{g}={gv}"] < 100  # a group table prints a category as a percentage


def test_explain_a_reproduced_number(sample, assets):
    """7.2: a compared value opens its table cell, the lines that fit the model and record it, its second computation,
    the paper's value and the preparation steps with their evidence."""
    from app.models import Run
    from app.services.explain import cell_keys, explain

    targets = {t["id"]: t for t in detect_targets(sample["doc"])}
    data = {"file_id": "d1", "name": "rural_broadband_survey.csv", "sha256": "x"}
    plan = draft_plan(targets["table-2"], sample["doc"], sample["wt"], sample["profile"], sample["hits"], data, [])
    code = generate_code(plan)
    result = _run_code(code, assets)
    result["crosscheck"] = second_way.compare(result)
    run = Run(id="r1", kind="reproduction", code=code, outputs=result, plan_snapshot=plan, status="succeeded",
              code_origin="template", comparison=compare(plan, result, "succeeded"))
    key = next(c["key"] for c in plan["comparisons"] if c["key"].startswith("se:"))
    e = explain(run, key)
    assert e["tracked"] and e["value"] == result["values"][key]
    assert e["printed"]["table_id"] == "coefficients" and e["printed"]["column"] == "std_err"
    lines = code.splitlines()
    fit, rec = e["code"]
    assert "smf.ols" in fit["text"] and fit["text"].startswith("# Model")
    assert "RESULT['values'][f'se:" in lines[rec["line"] - 1]
    assert e["second"]["status"] == "agree" and "cc_regression" in e["second"]["code"]["text"]
    assert e["paper"]["status"] == "match" and e["label"] == next(c["label"] for c in plan["comparisons"] if c["key"] == key)
    assert any("HC1" in s for s in e["settings"])
    assert [s["step"] for s in e["steps"]][0] == "Loaded data"
    assert any("[stated" in n for s in e["steps"] for n in s["notes"])
    # A cell of the coefficient table is the same number
    ck = cell_keys(run)["coefficients"]
    cell = next(c for c, k in ck.items() if k == key)
    assert explain(run, f"cell:coefficients:{cell}")["key"] == key
    with pytest.raises(KeyError):
        explain(run, "coef:(9):nothing")
    with pytest.raises(KeyError):
        explain(run, "cell:coefficients:999:coef")


def test_a_logit_that_cannot_be_estimated_says_why_and_its_fit_is_explained(sample, assets):
    from app.models import Run
    from app.services.explain import explain

    targets = {t["id"]: t for t in detect_targets(sample["doc"])}
    data = {"file_id": "d1", "name": "rural_broadband_survey.csv", "sha256": "x"}
    plan = draft_plan(targets["table-2"], sample["doc"], sample["wt"], sample["profile"], sample["hits"], data, [])
    plan["analysis"]["model"] = "logit"
    code = generate_code(plan)
    result = _run_code(code, assets)
    run = Run(id="r3", kind="reproduction", code=code, outputs=result, plan_snapshot=plan, status="succeeded",
              code_origin="template", comparison={})
    fit = explain(run, "coef:(2):broadband")["code"][0]
    assert "smf.logit" in fit["text"] and "LinAlgError" in fit["text"] and "fit = " in code.splitlines()[fit["line"] - 1]
    # Women only: female is constant, and the run stops with a sentence instead of a singular-matrix traceback
    plan["sample"]["filters"].append({"column": "female", "op": "==", "value": 1, "evidence": "user",
                                      "description": "Women only"})
    job = new_job_dir("test")
    shutil.copyfile(assets / "rural_broadband_survey.csv", job / "inputs" / "rural_broadband_survey.csv")
    (job / "code" / "main.py").write_text(generate_code(plan))
    sel, res = execute(job, "template")
    out = collect_outputs(job, job / "collected")
    shutil.rmtree(job)
    if res.exit_code != 0:  # where inverting the singular matrix fails, the run stops with a sentence
        assert "cannot be estimated" in res.stderr and "constant" in res.stderr
    else:  # where it does not (numerics differ by platform), the second computation says so
        cc = second_way.compare(out["result"], "reproduction")
        assert any("female is constant" in s["why"] for s in cc["skipped"]) and cc["n_unchecked"] > 0, cc


def test_a_repeated_row_label_in_a_group_table_is_kept_apart(sample, assets):
    """Two rows with the same label in a group table each carry their statistic, so the table keeps both and a cell
    explains its own statistic."""
    from app.models import Run
    from app.services.explain import cell_keys, explain

    targets = {t["id"]: t for t in detect_targets(sample["doc"])}
    data = {"file_id": "d1", "name": "rural_broadband_survey.csv", "sha256": "x"}
    plan = draft_plan(targets["table-1"], sample["doc"], sample["wt"], sample["profile"], sample["hits"], data, [])
    age = next(r for r in plan["analysis"]["rows"] if r.get("variable") == "age")
    plan["analysis"]["rows"].append({**age, "stat": "median"})
    code = generate_code(plan)
    result = _run_code(code, assets)
    labels = [r[0] for r in next(t for t in result["tables"] if t["id"] == "summary")["rows"]]
    assert f"{age['label']} (mean)" in labels and f"{age['label']} (median)" in labels
    run = Run(id="r4", kind="reproduction", code=code, outputs=result, plan_snapshot=plan, status="succeeded",
              code_origin="template", comparison={})
    ck = cell_keys(run)["summary"]
    ri = labels.index(f"{age['label']} (median)")
    col = next(c for c in next(t for t in result["tables"] if t["id"] == "summary")["columns"][1:])
    key = ck[f"{ri}:{col}"]
    assert key.startswith("stat:median:age") and explain(run, f"cell:summary:{ri}:{col}")["key"] == key
