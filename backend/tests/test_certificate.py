"""Reproducibility exports: the run records in the ACRe / SSRP fields, the Data Editors' list of tables and programs,
and a draft in the CODECHECK format; each saying what was checked and what was not, never more than the runs did."""
import csv
import io
import time
import zipfile

import yaml

from app.services.papers.certificate import FILES, _csv, _decision_line


def test_spreadsheet_formulas_stay_text_and_numbers_stay_numbers():
    out = list(csv.reader(io.StringIO(_csv(["a", "b", "c"], [["=HYPERLINK(\"x\")", "-0.12", "+cmd"]]))))
    assert out[1] == ["'=HYPERLINK(\"x\")", "-0.12", "'+cmd"]


def test_decision_lines_point_at_the_step_that_applies_the_choice():
    code = "\n".join(["x = 1", "# Natural log of income [stated]", "df['income'] = to_number(df['income'])",
                      "# Decision: rows with values <= 0 dropped before taking logs [inferred]", "y",
                      "# Standard errors: HC1 [supplement]", "fit = smf.ols('y ~ x', data=df).fit()"])
    assert _decision_line(code, {"kind": "log_zero", "column": "income"}) == 4
    assert _decision_line(code, {"kind": "se_type"}) == 6
    assert _decision_line(code, {"kind": "weights"}) == 7  # unweighted: the model line
    assert _decision_line(code, {"kind": "something_else"}) is None


def test_exports_are_filled_from_the_run_records(client):
    from app.samples.seed import seed_samples

    before = {p["id"] for p in client.get("/api/workspace").json()["projects"]}
    seed_samples(only_missing=True)
    end = time.time() + 120
    ws = client.get("/api/workspace").json()
    while any(r["status"] in {"queued", "running"} for r in ws["runs"]) and time.time() < end:
        time.sleep(0.5)
        ws = client.get("/api/workspace").json()
    try:
        pid = next(p["id"] for p in ws["projects"] if p["kind"] == "paper" and p["id"] not in before)
        rec = client.get(f"/api/papers/{pid}/reproducibility").json()
        assert rec["ready"] and rec["is_sample"]
        t2 = next(i for i in rec["items"] if i["label"] == "Table 2")
        run = client.get(f"/api/runs/{t2['run']['id']}").json()
        lines = run["code"].splitlines()
        # The program line that writes the table, and the file it writes.
        assert lines[t2["line_number"] - 1].startswith("add_table('coefficients'")
        assert t2["output_file"] == f"runs/{run['id']}/outputs/coefficients.csv"
        # Declared estimates: as printed, with their location.
        est = t2["estimates"]
        assert est and all(e["location"]["page"] and e["location"]["row"] and e["magnitude"] for e in est)
        # Robustness log in the ACRe fields, each line pointing at the step that applies the choice.
        rb = t2["robustness"]
        assert rb and {"entry_id", "file_name", "line_number", "choice_type", "choice_value", "choice_range",
                       "source"} <= set(rb["entries"][0])
        base_code = client.get(f"/api/runs/{rb['base_run_id']}").json()["code"].splitlines()
        for e in rb["entries"]:
            if e["line_number"]:
                assert base_code[e["line_number"] - 1].startswith(("# Decision:", "# Standard errors:", "# Weights:",
                                                                   "fit = smf."))
        assert sum(1 for r in rb["results"] if r["run_status"] == "succeeded") >= 2
        # Never more than was checked: what was not attempted, and the limits of a match, are said.
        assert any("not attempted" in c.lower() for c in rec["not_checked"])
        assert any("analytic data" in c for c in rec["not_checked"])
        assert any("conclusions follow" in c for c in rec["not_checked"])
        for i in rec["items"]:
            if not i["run"]:
                assert not i["checked"] or i["authors_run"]

        # Data Editors' list: the template's exact columns.
        tp = client.get(f"/api/papers/{pid}/reproducibility/tables_and_programs.csv")
        assert tp.status_code == 200 and "attachment" in tp.headers["content-disposition"]
        rows = list(csv.reader(io.StringIO(tp.text)))
        assert rows[0][:5] == ["Figure/Table #", "Program", "Line Number", "Output file", "Note"]
        assert rows[0][5] == "sample_project" and all("simulated" in r[5] for r in rows[1:])  # labelled when shared alone
        assert any(r[0] == "Table 2" and r[1].endswith("reproduction.py") and r[2] for r in rows[1:])
        log = list(csv.reader(io.StringIO(client.get(f"/api/papers/{pid}/reproducibility/robustness_log.csv").text)))
        assert log[0][1:8] == ["entry_id", "file_name", "line_number", "choice_type", "choice_value", "choice_range",
                               "source"]

        # CODECHECK format: valid YAML with the spec's nodes; nothing only a person or the register can supply is
        # invented.
        cc = yaml.safe_load(client.get(f"/api/papers/{pid}/reproducibility/codecheck.yml").text)
        assert cc["version"] == "https://codecheck.org.uk/spec/config/2.0/"
        assert {"manifest", "paper", "codechecker", "summary", "certificate", "report"} <= set(cc)
        assert cc["certificate"] == "" and cc["report"] == "" and cc["paper"]["reference"] == ""
        assert cc["codechecker"][0]["name"] == "" and cc["paper"]["authors"][0]["name"] == ""
        assert all(m["file"].startswith("runs/") for m in cc["manifest"])
        assert "Not a CODECHECK certificate" in client.get(f"/api/papers/{pid}/reproducibility/codecheck.md").text

        # The bundle: every export, the programs and outputs they name, never the input data.
        z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/papers/{pid}/reproducibility/bundle.zip").content))
        names = set(z.namelist())
        assert {path for path, _ in FILES.values()} <= names and "README.txt" in names
        assert {m["file"] for m in cc["manifest"]} <= names
        assert t2["run"]["program"] in names and t2["output_file"] in names
        assert all(e["file_name"] in names for e in rb["entries"])
        # Every variant the robustness results report can be traced to its program and outputs.
        assert all(r["program"] in names for r in rb["results"] if r["run_id"])
        assert "codecheck.yml" in names  # at the root: the manifest's paths are relative to it
        assert not any("/inputs/" in n or n.endswith(".csv") and "outputs/" not in n and not n.startswith(
            ("ssrp/", "data-editors/")) for n in names)
        for path, _ in FILES.values():
            if path.endswith((".md", ".yml")):
                assert "Sample project" in z.read(path).decode(), path

        # A run that stopped with an error is never counted as compared, nor timed.
        from app.db import SessionLocal
        from app.models import Run

        with SessionLocal() as db:
            target = t2["target_id"]
            for r in db.query(Run).filter(Run.project_id == pid, Run.code_origin == "template").all():
                if ((r.plan_snapshot or {}).get("target") or {}).get("id") == target:
                    r.status = "failed"
                    r.comparison = {**(r.comparison or {}), "verdict": "could_not_check", "n_checked": 0,
                                    "n_matched": 0, "conclusion": None}
                    r.error = {"message": "ValueError: boom"}
            db.commit()
        rec = client.get(f"/api/papers/{pid}/reproducibility").json()
        assert not any("compared with the printed values" in c for c in rec["checked"])
        assert any("stopped with an error" in c for c in rec["not_checked"])
        md = client.get(f"/api/papers/{pid}/reproducibility/tables_and_programs.md").text
        assert "Measured wall-clock time" not in md
    finally:
        for p in client.get("/api/workspace").json()["projects"]:
            if p["id"] not in before:
                client.delete(f"/api/projects/{p['id']}")


def test_without_a_paper_there_is_nothing_to_export_and_datasets_are_refused(client):
    p = client.post("/api/projects", json={"kind": "paper", "title": "No PDF yet"}).json()
    d = client.post("/api/projects", json={"kind": "dataset", "title": "Not a paper"}).json()
    try:
        rec = client.get(f"/api/papers/{p['id']}/reproducibility").json()
        assert rec["ready"] is False and "PDF" in rec["message"]
        assert "PDF" in client.get(f"/api/papers/{p['id']}/reproducibility/ssrp.md").text
        cc = yaml.safe_load(client.get(f"/api/papers/{p['id']}/reproducibility/codecheck.yml").text)
        assert cc["manifest"][0].get("file") is None and cc["certificate"] == ""
        assert client.get(f"/api/papers/{p['id']}/reproducibility/bundle.zip").status_code == 200
        assert client.get(f"/api/papers/{p['id']}/reproducibility/nope.txt").status_code == 404
        assert client.get(f"/api/papers/{d['id']}/reproducibility").status_code == 400
    finally:
        client.delete(f"/api/projects/{p['id']}")
        client.delete(f"/api/projects/{d['id']}")


def test_the_bundle_never_carries_the_input_data(tmp_path):
    """Outputs that copy an input, and data-like files written by the authors' code, stay out of the bundle."""
    import hashlib
    from types import SimpleNamespace

    from app.services.execution.runner import run_output_dir
    from app.services.papers.certificate import _outputs

    data = b"id,x\n1,2\n"
    run = SimpleNamespace(project_id="certproj", id="certrun", code_origin="uploaded",
                          inputs=[{"role": "data", "path": "inputs/d.csv", "sha256": hashlib.sha256(data).hexdigest()}])
    out = run_output_dir(run.project_id, run.id)
    out.mkdir(parents=True, exist_ok=True)
    (out / "copy.bin").write_bytes(data)                  # the input, renamed
    (out / "cleaned.csv").write_text("id,x\n1,3\n")      # rows the authors' code wrote
    (out / "figure.png").write_bytes(b"\x89PNG fake")
    (out / "subset.dat").write_text("id,x\n1,3\n")         # rows, in a format nobody listed
    (out / "table2.tex").write_text("\\begin{tabular}")
    keep, left = _outputs(run)
    assert sorted(k for k, _ in keep) == ["runs/certrun/outputs/figure.png", "runs/certrun/outputs/table2.tex"]
    assert sorted(left) == ["runs/certrun/outputs/cleaned.csv", "runs/certrun/outputs/copy.bin",
                            "runs/certrun/outputs/subset.dat"]
    run.code_origin = "template"                            # a rebuilt program's tables are aggregates: kept
    assert "runs/certrun/outputs/cleaned.csv" in [k for k, _ in _outputs(run)[0]]
