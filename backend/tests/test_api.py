"""End-to-end API flows for both offerings and the shared workspace."""
import time

from app.config import settings


def _wait(client, path, done, timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = client.get(path).json()
        if done(r):
            return r
        time.sleep(0.4)
    raise AssertionError(f"timed out waiting for {path}")


def test_health_never_exposes_secrets(client, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret-value-123456")
    body = client.get("/api/health").text
    assert "sk-ant-secret" not in body


def test_dataset_flow_requires_approval(client, assets):
    p = client.post("/api/projects", json={"kind": "dataset", "title": "Districts"}).json()
    with (assets / "district_indicators.csv").open("rb") as f:
        r = client.post(f"/api/projects/{p['id']}/files", data={"role": "data"}, files={"file": ("d.csv", f)})
    assert r.status_code == 200, r.text
    st = _wait(client, f"/api/datasets/{p['id']}", lambda s: s["profile"] is not None or
               (s["project"]["state"].get("processing") or {}).get("status") == "error")
    assert st["profile"]["overview"]["n_rows"] == 3368

    a = client.post(f"/api/datasets/{p['id']}/assess", json={"question": "How do graduation rates differ by locale?"}).json()
    plan = a["plan"]
    assert plan["status"] == "draft" and plan["code_preview"].startswith("# %%")
    r = client.post(f"/api/plans/{plan['id']}/run")
    assert r.status_code == 422 and "Approve" in r.json()["error"]["message"]

    assert client.post(f"/api/plans/{plan['id']}/approve").json()["status"] == "approved"
    run = client.post(f"/api/plans/{plan['id']}/run").json()
    run = _wait(client, f"/api/runs/{run['id']}", lambda x: x["status"] not in {"queued", "running"})
    assert run["status"] == "succeeded", run["error"]
    assert run["interpretation"]["headline"] and run["inputs"][0]["sha256"]
    assert any("panel data" in c for c in run["interpretation"]["caveats"])   # district-years are not independent
    assert run["mode"] == "executed" and run["sandbox"]["name"] in {"macos", "docker", "process"}
    for fmt in ("notebook", "script", "summary", "results", "zip"):
        assert client.get(f"/api/runs/{run['id']}/export/{fmt}").status_code == 200

    # Editing an approved plan creates a new draft version; the old run keeps its plan
    data = plan["data"]
    data["variables"]["group"] = "region"
    new = client.put(f"/api/plans/{plan['id']}", json={"data": data}).json()
    assert new["id"] != plan["id"] and new["version"] == 2 and new["status"] == "draft"

    ws = client.get("/api/workspace").json()
    assert any(r["id"] == run["id"] for r in ws["runs"])

    # Deleting removes files from disk
    proj_dir = settings.projects_dir / p["id"]
    assert proj_dir.exists()
    assert client.delete(f"/api/projects/{p['id']}").status_code == 200
    assert not proj_dir.exists()
    assert client.get(f"/api/datasets/{p['id']}").status_code == 404


def test_paper_flow(client, assets):
    p = client.post("/api/projects", json={"kind": "paper"}).json()
    for role, name in [("paper", "rural_broadband_paper.pdf"), ("data", "rural_broadband_survey.csv"),
                       ("code", "rural_broadband_analysis.py")]:
        with (assets / name).open("rb") as f:
            r = client.post(f"/api/projects/{p['id']}/files", data={"role": role, "process": "false"},
                            files={"file": (name, f)})
            assert r.status_code == 200, r.text
    client.post(f"/api/projects/{p['id']}/process")
    st = _wait(client, f"/api/papers/{p['id']}", lambda s: (s["project"]["state"].get("processing") or {}).get(
        "status") in {"done", "error"})
    assert st["project"]["state"]["processing"]["status"] == "done"
    assert st["project"]["title"].startswith("Broadband Access and Employment")
    assert [t["id"] for t in st["targets"]] == ["table-1", "table-2", "figure-1"]

    ex = client.post(f"/api/papers/{p['id']}/explain", json={"question": "How were standard errors computed?"}).json()
    assert any(b["evidence"] == "stated" for b in ex["blocks"])

    plan = client.post(f"/api/papers/{p['id']}/plans", json={"target_id": "table-2"}).json()
    assert not plan["errors"]
    client.post(f"/api/plans/{plan['id']}/approve")
    run = client.post(f"/api/plans/{plan['id']}/run").json()
    run = _wait(client, f"/api/runs/{run['id']}", lambda x: x["status"] not in {"queued", "running"})
    assert run["comparison"]["verdict"] == "matched", run["comparison"]

    # Authors' code is not executed without a container
    ac = client.post(f"/api/papers/{p['id']}/plans", json={"target_id": "table-2", "approach": "authors_code"}).json()
    client.post(f"/api/plans/{ac['id']}/approve")
    r2 = client.post(f"/api/plans/{ac['id']}/run").json()
    r2 = _wait(client, f"/api/runs/{r2['id']}", lambda x: x["status"] not in {"queued", "running"})
    from app.services.execution.sandbox import BACKENDS

    if not BACKENDS["docker"].available():
        assert r2["status"] == "not_executed" and r2["mode"] == "demo"
        assert r2["comparison"]["verdict"] == "could_not_check"
    else:  # the authors' script runs in a container and its printed output is kept as the run's log
        assert r2["status"] == "succeeded", (r2["error"], r2["logs"])
        assert r2["sandbox"]["name"] == "docker" and r2["sandbox"]["image_id"]
        assert "(1) broadband" in r2["logs"] and "(2) broadband" in r2["logs"]
        assert r2["environment"]["packages"]["pandas"] and "container" in r2["environment"]["platform"]
        assert r2["comparison"]["verdict"] == "could_not_check"

    g = client.get(f"/api/papers/{p['id']}/guide/export")
    assert g.status_code == 200 and "Replication guide" in g.text
    guide = client.get(f"/api/papers/{p['id']}").json()["guide"]
    ok = client.put(f"/api/papers/{p['id']}/guide", json={"steps": guide["steps"], "base_version": guide["version"]})
    assert ok.status_code == 200
    stale = client.put(f"/api/papers/{p['id']}/guide", json={"steps": guide["steps"], "base_version": guide["version"]})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale"


def test_bad_upload_is_reported(client):
    p = client.post("/api/projects", json={"kind": "dataset"}).json()
    r = client.post(f"/api/projects/{p['id']}/files", data={"role": "data"},
                    files={"file": ("evil.exe", b"MZ\x90\x00")})
    assert r.status_code == 400 and "not supported" in r.json()["error"]["message"]


def test_column_type_corrections(client, assets):
    p = client.post("/api/projects", json={"kind": "dataset", "title": "Types"}).json()
    with (assets / "district_indicators.csv").open("rb") as f:
        client.post(f"/api/projects/{p['id']}/files", data={"role": "data"}, files={"file": ("d.csv", f)})
    _wait(client, f"/api/datasets/{p['id']}", lambda s: s["profile"] is not None)
    url = f"/api/datasets/{p['id']}/column-types"

    # Approve a plan first: its code must not change when a type is corrected later.
    a = client.post(f"/api/datasets/{p['id']}/assess", json={"question": "How do graduation rates differ by locale?"}).json()
    approved = client.post(f"/api/plans/{a['plan']['id']}/approve").json()
    assert approved["data"]["column_types"] == {"grad_rate": "numeric", "locale": "categorical"}
    before = client.get(f"/api/plans/{approved['id']}").json()["code_preview"]

    assert client.put(url, json={"column": "year", "kind": "categorical"}).status_code == 200
    assert client.put(url, json={"column": "grad_rate", "kind": "categorical"}).status_code == 200
    col = {c["name"]: c for c in client.get(f"/api/datasets/{p['id']}").json()["profile"]["columns"]}
    assert col["year"]["kind"] == "categorical" and col["year"]["kind_inferred"] == "year"
    assert col["year"]["kind_source"] == "user" and "time" not in col["year"]["roles"]
    assert client.get(f"/api/plans/{approved['id']}").json()["code_preview"] == before

    # Rejected corrections
    assert client.put(url, json={"column": "locale", "kind": "binary"}).status_code == 400
    assert client.put(url, json={"column": "nope", "kind": "numeric"}).status_code == 400
    assert client.put(url, json={"column": "year", "kind": "colour"}).status_code == 400

    # Resetting (null or the inferred type) removes the correction
    assert client.put(url, json={"column": "year", "kind": None}).json()["column_overrides"] == {"grad_rate": "categorical"}
    assert client.put(url, json={"column": "grad_rate", "kind": "numeric"}).json()["column_overrides"] == {}
    client.delete(f"/api/projects/{p['id']}")


def test_compare_two_runs(client, assets):
    p = client.post("/api/projects", json={"kind": "dataset", "title": "Compare"}).json()
    with (assets / "district_indicators.csv").open("rb") as f:
        client.post(f"/api/projects/{p['id']}/files", data={"role": "data"}, files={"file": ("d.csv", f)})
    _wait(client, f"/api/datasets/{p['id']}", lambda s: s["profile"] is not None)
    plan = client.post(f"/api/datasets/{p['id']}/assess",
                       json={"question": "How do graduation rates differ by locale?"}).json()["plan"]

    def approve_and_run(plan_id):
        client.post(f"/api/plans/{plan_id}/approve")
        r = client.post(f"/api/plans/{plan_id}/run").json()
        return _wait(client, f"/api/runs/{r['id']}", lambda x: x["status"] not in {"queued", "running"})

    r1 = approve_and_run(plan["id"])
    data = client.get(f"/api/plans/{plan['id']}").json()["data"]
    data["variables"]["group"] = "region"
    v2 = client.put(f"/api/plans/{plan['id']}", json={"data": data}).json()
    r2 = approve_and_run(v2["id"])
    assert r1["status"] == r2["status"] == "succeeded"

    cmp = client.get(f"/api/runs/compare?a={r2['id']}&b={r1['id']}").json()  # order is normalized
    assert cmp["a"]["id"] == r1["id"] and cmp["b"]["id"] == r2["id"]
    changed = {d["path"]: d for d in cmp["plan_diff"]}
    assert changed["variables.group"]["a"] == "locale" and changed["variables.group"]["b"] == "region"
    assert not any(p.startswith("type.") for p in changed)  # types of columns only one run used are noise
    assert cmp["same_data"] and any(v["key"] == "n_used" for v in cmp["values"])
    assert client.get(f"/api/runs/compare?a={r1['id']}&b={r1['id']}").status_code == 400
    client.post(f"/api/projects/{p['id']}/notes", json={"body": "Region looks stronger than locale."})
    rep = client.get(f"/api/projects/{p['id']}/report").json()
    assert rep["headline"].startswith("1 analysis of d.csv")   # v2 of the same plan replaces v1, and says so
    md = client.get(f"/api/projects/{p['id']}/report.md").text
    assert "Data-quality findings" in md and "Region looks stronger than locale." in md and "cause and effect" in md
    assert "**Earlier versions:** plan v1" in md
    client.delete(f"/api/projects/{p['id']}")


def explorable_data(text: str) -> dict:
    """The data an explorable report carries, after checking that it loads nothing and runs only its own script."""
    import base64
    import hashlib
    import json
    import re

    csp = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', text).group(1)
    assert "default-src 'none'" in csp and "connect-src 'none'" in csp
    script = re.search(r"<script>(.*?)</script>", text, re.S).group(1)
    assert f"'sha256-{base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()}'" in csp
    assert "<script src" not in text and "http://" not in text and "https://" not in text and "<link" not in text
    raw = re.search(r'<script type="application/json" id="data">(.*?)</script>', text, re.S).group(1)
    return json.loads(raw.replace("<\\/", "</").replace("<\\!--", "<!--"))


def test_decision_variants(client, assets):
    p = client.post("/api/projects", json={"kind": "paper"}).json()
    for role, name in [("paper", "rural_broadband_paper.pdf"), ("data", "rural_broadband_survey.csv")]:
        with (assets / name).open("rb") as f:
            client.post(f"/api/projects/{p['id']}/files", data={"role": role, "process": "false"},
                        files={"file": (name, f)})
    client.post(f"/api/projects/{p['id']}/process")
    _wait(client, f"/api/papers/{p['id']}", lambda s: (s["project"]["state"].get("processing") or {}).get(
        "status") in {"done", "error"})
    plan = client.post(f"/api/papers/{p['id']}/plans", json={"target_id": "table-2"}).json()
    assert client.post(f"/api/plans/{plan['id']}/variants").status_code == 422   # not approved yet
    client.post(f"/api/plans/{plan['id']}/approve")
    run = client.post(f"/api/plans/{plan['id']}/run").json()
    _wait(client, f"/api/runs/{run['id']}", lambda x: x["status"] not in {"queued", "running"})

    v = client.get(f"/api/plans/{plan['id']}/variants").json()
    assert v["mode"] == "one_at_a_time" and len(v["proposed"]) == 5 and len(v["rows"]) == 1
    ids = client.post(f"/api/plans/{plan['id']}/variants").json()["run_ids"]
    assert len(ids) == 5
    for rid in ids:
        _wait(client, f"/api/runs/{rid}", lambda x: x["status"] not in {"queued", "running"}, timeout=120)
    v = client.get(f"/api/plans/{plan['id']}/variants").json()
    assert len(v["rows"]) == 6 and v["proposed"] == []
    assert v["rows"][0]["is_base"] and v["rows"][0]["n_matched"] == 8   # the drafted choices match the paper
    zero = next(r for r in v["rows"] if r["changed"] == [d["id"] for d in v["decisions"] if d["id"].startswith("zero_")])
    assert zero["n_matched"] < 8
    effect = {x["id"]: x["effect"] for x in v["sensitivity"]}
    assert effect[zero["changed"][0]] == "worse" and effect["se_type"] == "within_rounding"  # SEs move, still round
    assert v["best"] == {"n_matched": 8, "n_checked": 8, "n_combinations": 4}   # HC0-HC3 all match: a tie, not "the" answer
    # 7.3: the explorable report switches between these precomputed runs, with the paper's values beside them
    page = client.get(f"/api/runs/{run['id']}/export/explorable")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    data = explorable_data(page.text)
    assert len(data["variants"]) == 6 and sum(x["is_base"] for x in data["variants"]) == 1
    assert {d["id"] for d in data["decisions"]} == {d["id"] for d in v["decisions"]}
    assert data["mode"] == "one decision at a time" and len(data["values"]) == 8
    assert all(x["reference"] is not None and x["where"] for x in data["values"])
    base = next(x for x in data["variants"] if x["is_base"])
    assert base["run_id"] == run["id"] and base["choices"] == data["start"] and base["n_matched"] == 8
    assert sorted(base["status"].values()) == ["match"] * 8 and base["crosscheck"].startswith("All ")
    assert "R00001" not in page.text                                              # numbers only, never rows
    # A variant's own summary points back to the same family; running again creates nothing new
    assert client.get(f"/api/plans/{zero['plan_id']}/variants").json()["base_id"] == plan["id"]
    assert client.post(f"/api/plans/{zero['plan_id']}/variants").json()["run_ids"] == []
    # A hand-made rerun that only changes a decision belongs to the same family, rooted at the drafted plan
    hand = client.post(f"/api/papers/{p['id']}/plans", json={"target_id": "table-2"}).json()
    hd = hand["data"]
    for d in hd["sample"]["decisions"]:
        if d["kind"] == "se_type":
            d["choice"] = "HC0"
    hand = client.put(f"/api/plans/{hand['id']}", json={"data": hd}).json()
    client.post(f"/api/plans/{hand['id']}/approve")
    assert client.get(f"/api/plans/{hand['id']}/variants").json()["base_id"] == plan["id"]
    # A variant edited outside its decisions is the user's own plan, not part of the family
    weighted = next(r for r in v["rows"] if r["changed"] == ["weights"])
    wd = client.get(f"/api/plans/{weighted['plan_id']}").json()["data"]
    wd["sample"]["filters"][0]["value"] = [18, 64]
    edited = client.put(f"/api/plans/{weighted['plan_id']}", json={"data": wd}).json()
    assert "variant_of" not in edited["data"]
    client.post(f"/api/plans/{edited['id']}/approve")
    er = client.post(f"/api/plans/{edited['id']}/run").json()
    _wait(client, f"/api/runs/{er['id']}", lambda x: x["status"] not in {"queued", "running"})
    after = client.get(f"/api/plans/{plan['id']}/variants").json()
    assert edited["id"] not in {r["plan_id"] for r in after["rows"]}
    assert next(r for r in after["rows"] if r["changed"] == ["weights"])["n_matched"] == weighted["n_matched"]
    # runs of different tables are not comparable
    t1 = client.post(f"/api/papers/{p['id']}/plans", json={"target_id": "table-1"}).json()
    assert {d["kind"] for d in t1["data"]["sample"]["decisions"]} & {"weights", "se_type"} == set()
    client.post(f"/api/plans/{t1['id']}/approve")
    r1 = client.post(f"/api/plans/{t1['id']}/run").json()
    _wait(client, f"/api/runs/{r1['id']}", lambda x: x["status"] not in {"queued", "running"})
    bad = client.get(f"/api/runs/compare?a={run['id']}&b={r1['id']}")
    assert bad.status_code == 400 and "different results" in bad.json()["error"]["message"]
    rep = client.get(f"/api/projects/{p['id']}/report").json()
    # Verdicts follow the project page's rule: the best of your own attempts (the drafted plan matched); the later
    # edited attempt (ages 18-64) is reported as the latest attempt, and variants are counted, not used.
    # Table 1 compares 12 of its 14 printed values (no codebook here, so "Bachelor's degree" cannot be matched to a
    # column): that is a partial reproduction, not "matched", and the summary names the row that was left out.
    assert rep["kind"] == "paper" and rep["headline"].startswith("1 of 3 detected results reproduced within tolerance; "
                                                                 "1 partly matched")
    r1 = client.get(f"/api/runs/{r1['id']}").json()
    assert r1["verdict"] == "partial" and "Bachelor's degree or higher" in r1["comparison"]["summary"]
    page = client.get(f"/api/papers/{p['id']}").json()["results"]
    assert page["table-2"]["verdict"] == "matched" and page["figure-1"]["verdict"] is None
    titles = [s["title"] for s in rep["sections"]]
    assert titles[:2] == ["Summary", "What the study did"] and "Results checked against the paper" in titles
    md = client.get(f"/api/projects/{p['id']}/report.md")
    assert md.status_code == 200 and "Sensitivity to researcher decisions" in md.text and "Figure 1" in md.text
    assert "Not attempted yet." in md.text  # Figure 1 was never run: listed, not hidden
    assert "of which 5 sensitivity variants" in md.text and "**Latest attempt:**" in md.text and "(base plan: " in md.text
    lite = {r["id"]: r for r in client.get(f"/api/runs?project_id={p['id']}").json()}
    assert lite[r1["id"]]["target_id"] == "table-1" and lite[run["id"]]["plan_version"] == 1
    client.delete(f"/api/projects/{p['id']}")


def test_project_notes(client, assets):
    import io
    import zipfile

    p = client.post("/api/projects", json={"kind": "dataset", "title": "Notes"}).json()
    other = client.post("/api/projects", json={"kind": "dataset", "title": "Other"}).json()
    url = f"/api/projects/{p['id']}/notes"
    a = client.post(url, json={"body": "  First thought about locale.  "}).json()
    assert a["body"] == "First thought about locale." and a["ref_kind"] is None
    assert client.post(url, json={"body": "   "}).status_code == 400
    assert client.post(url, json={"body": ""}).status_code == 400   # friendly message, not a validation dump
    assert client.get(f"{url}?ref_kind=run").status_code == 400
    assert client.post(url, json={"body": "x", "ref_kind": "run", "ref_id": "nope"}).status_code == 400
    assert client.post(url, json={"body": "x", "ref_kind": "file", "ref_id": "x"}).status_code == 422
    b = client.post(url, json={"body": "Second"}).json()
    assert [n["id"] for n in client.get(url).json()] == [b["id"], a["id"]]   # newest first
    assert client.patch(f"/api/notes/{a['id']}", json={"body": "Edited"}).json()["body"] == "Edited"
    assert client.get(f"/api/projects/{other['id']}/notes").json() == []
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/projects/{p['id']}/export").content))
    md = z.read("notes.md").decode()
    assert "> Edited" in md   # bodies are quoted so a "# line" in a note cannot pose as a heading
    assert client.delete(f"/api/notes/{b['id']}").status_code == 200
    assert client.delete(f"/api/projects/{p['id']}").status_code == 200
    assert client.patch(f"/api/notes/{a['id']}", json={"body": "gone"}).status_code == 404   # deleted with the project
    client.delete(f"/api/projects/{other['id']}")


def test_new_data_version_flags_and_updates_plans(client, assets):
    p = client.post("/api/projects", json={"kind": "dataset", "title": "Versions"}).json()
    src = (assets / "district_indicators.csv").read_bytes()
    client.post(f"/api/projects/{p['id']}/files", data={"role": "data"}, files={"file": ("d.csv", src)})
    _wait(client, f"/api/datasets/{p['id']}", lambda s: s["profile"] is not None)
    plan = client.post(f"/api/datasets/{p['id']}/assess", json={"question": "How do graduation rates differ by locale?"}).json()["plan"]
    client.post(f"/api/plans/{plan['id']}/approve")
    assert not any("was made for" in w for w in client.get(f"/api/plans/{plan['id']}").json()["warnings"])

    # Replace the file: same name, fewer rows -> version 2, re-profiled
    smaller = b"\n".join(src.split(b"\n")[:1500]) + b"\n"
    v2 = client.post(f"/api/projects/{p['id']}/files", data={"role": "data"}, files={"file": ("d.csv", smaller)}).json()
    assert v2["version"] == 2
    st = _wait(client, f"/api/datasets/{p['id']}", lambda s: s["profile"] is not None and s["profile"]["file_id"] == v2["id"]
               and (s["project"]["state"].get("processing") or {}).get("status") == "done")
    assert st["data_file"]["version"] == 2
    view = client.get(f"/api/plans/{plan['id']}").json()
    assert any("version 1" in w and "version 2" in w for w in view["warnings"])
    # Runs of the old plan still use the file it names (reproducible), and the plan can move to the new version
    run = client.post(f"/api/plans/{plan['id']}/run").json()
    run = _wait(client, f"/api/runs/{run['id']}", lambda x: x["status"] not in {"queued", "running"})
    assert run["inputs"][0]["version"] == 1
    new = client.post(f"/api/plans/{plan['id']}/use-latest-data").json()
    assert new["id"] != plan["id"] and new["status"] == "draft" and new["data"]["data"]["file_id"] == v2["id"]
    assert not any("was made for" in w for w in new["warnings"])
    assert client.post(f"/api/plans/{plan['id']}/use-latest-data").json()["id"] == new["id"]   # no duplicate drafts
    # An identical re-upload keeps the current version
    same = client.post(f"/api/projects/{p['id']}/files", data={"role": "data"}, files={"file": ("d.csv", smaller)}).json()
    assert same["identical_to_current"] and same["version"] == 2
    # A version without a column the old plan uses: the old plan still validates and runs on its own file
    header, *rest = smaller.decode().split("\n")
    cols = header.split(",")
    gi = cols.index("grad_rate")
    drop = "\n".join(",".join(c for j, c in enumerate(line.split(",")) if j != gi) for line in [header] + rest if line)
    v3 = client.post(f"/api/projects/{p['id']}/files", data={"role": "data"}, files={"file": ("d.csv", drop.encode())}).json()
    _wait(client, f"/api/datasets/{p['id']}", lambda s: (s["profile"] or {}).get("file_id") == v3["id"])
    old_view = client.get(f"/api/plans/{plan['id']}").json()
    assert not old_view["errors"] and old_view["code_preview"]
    rerun = client.post(f"/api/plans/{plan['id']}/run")
    assert rerun.status_code == 200, rerun.text
    rr = _wait(client, f"/api/runs/{rerun.json()['id']}", lambda x: x["status"] not in {"queued", "running"})
    assert rr["status"] == "succeeded" and rr["inputs"][0]["version"] == 1 and rr["current_data"]["version"] == 3
    client.delete(f"/api/projects/{p['id']}")


def test_report_markdown_is_literal_and_downloads_have_safe_names(client):
    from app.services.report import md

    assert md("a *b* _c_ <b>x</b> | #1") == r"a \*b\* \_c\_ \<b\>x\</b\> \| \#1"
    assert md("# not a heading\n- not a list\n1. no", multiline=True) == "\\# not a heading  \n\\- not a list  \n1\\. no"
    p = client.post("/api/projects", json={"kind": "dataset", "title": "Широкополосный 研究 *study*"}).json()
    client.post(f"/api/projects/{p['id']}/notes", json={"body": "line one\nline two"})
    r = client.get(f"/api/projects/{p['id']}/report.md")
    assert r.status_code == 200 and "filename*=UTF-8''" in r.headers["content-disposition"]
    assert "Широкополосный 研究 \\*study\\*" in r.text and "line one  \n  line two" in r.text
    assert "No dataset has been profiled yet" in r.text
    assert client.get(f"/api/projects/{p['id']}/export").status_code == 200
    client.delete(f"/api/projects/{p['id']}")


def test_concurrent_edits_are_refused_not_lost(client, assets):
    p = client.post("/api/projects", json={"kind": "dataset", "title": "Two tabs"}).json()
    with (assets / "district_indicators.csv").open("rb") as f:
        client.post(f"/api/projects/{p['id']}/files", data={"role": "data"}, files={"file": ("d.csv", f)})
    _wait(client, f"/api/datasets/{p['id']}", lambda s: s["profile"] is not None)
    plan = client.post(f"/api/datasets/{p['id']}/assess", json={"question": "How do graduation rates differ by locale?"}).json()["plan"]
    tab_a, tab_b = dict(plan), dict(plan)   # both tabs loaded the same draft
    a_data = plan["data"] | {"variables": {**plan["data"]["variables"], "group": "region"}}
    saved = client.put(f"/api/plans/{plan['id']}", json={"data": a_data, "if_match": tab_a["etag"]})
    assert saved.status_code == 200 and saved.json()["etag"] != tab_a["etag"]
    # Tab B still holds the old etag: its save and its approval are refused, nothing is overwritten
    r = client.put(f"/api/plans/{plan['id']}", json={"data": plan["data"], "if_match": tab_b["etag"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "stale"
    r = client.post(f"/api/plans/{plan['id']}/approve", json={"if_match": tab_b["etag"]})
    assert r.status_code == 409
    assert client.get(f"/api/plans/{plan['id']}").json()["data"]["variables"]["group"] == "region"
    # Approving what you saw works; then a second "new version" from the approved plan points to the first draft
    fresh = client.get(f"/api/plans/{plan['id']}").json()
    assert client.post(f"/api/plans/{plan['id']}/approve", json={"if_match": fresh["etag"]}).status_code == 200
    approved = client.get(f"/api/plans/{plan['id']}").json()
    v2 = client.put(f"/api/plans/{plan['id']}", json={"data": approved["data"], "if_match": approved["etag"]}).json()
    again = client.put(f"/api/plans/{plan['id']}", json={"data": approved["data"], "if_match": approved["etag"]})
    assert again.status_code == 409 and again.json()["error"]["latest_id"] == v2["id"]
    # Approving v2 supersedes v1; a tab still on v1 is sent to v2 instead of creating a second "version 2"
    assert client.post(f"/api/plans/{v2['id']}/approve", json={"if_match": v2["etag"]}).status_code == 200
    assert client.get(f"/api/plans/{plan['id']}").json()["status"] == "superseded"
    late = client.put(f"/api/plans/{plan['id']}", json={"data": approved["data"]})
    assert late.status_code == 409 and late.json()["error"]["latest_id"] == v2["id"]
    client.delete(f"/api/projects/{p['id']}")


def test_errors_are_plain_and_links_get_a_page(client):
    p = client.post("/api/projects", json={"kind": "paper"}).json()
    r = client.post(f"/api/projects/{p['id']}/links", json={"url": "https://example.org/" + "a" * 600})
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["message"] == "The link is too long (at most 500 characters)." and "Shorten it" in err["hint"]
    # A deleted file opened in a browser tab gets a readable page with a way back, not raw JSON
    r = client.get("/api/files/doesnotexist/content", headers={"accept": "text/html,application/xhtml+xml,*/*"})
    assert r.status_code == 404 and r.headers["content-type"].startswith("text/html") and "href='/'" in r.text
    assert client.get("/api/files/doesnotexist/content").json()["error"]["message"]  # API callers still get JSON
    # The wrong kind of project says where it belongs
    r = client.get(f"/api/datasets/{p['id']}")
    assert r.status_code == 400 and r.json()["error"]["open"] == f"/papers/{p['id']}"


def test_plan_options_and_type_corrections_are_checked_up_front():
    from app.services.datasets.overrides import check_override
    from app.services.datasets.questions import validate
    prof = {"columns": [{"name": "y", "kind": "numeric", "n_unique": 50, "pct_missing": 0, "roles": []},
                        {"name": "x", "kind": "numeric", "n_unique": 50, "pct_missing": 0, "roles": []},
                        {"name": "school", "kind": "categorical", "n_unique": 4, "pct_missing": 0, "roles": [],
                         "examples": ["school_0", "school_1"], "notes": {"numeric_share": 0.0}}]}
    plan = {"method": "prediction", "variables": {"target": "y", "features": ["x"]},
            "options": {"model": "linear", "test_size": 0.25, "seed": -5}}
    errors, _ = validate(plan, prof)
    assert any("random seed" in e for e in errors)
    plan["options"]["seed"] = 7
    assert not any("random seed" in e for e in validate(plan, prof)[0])
    msg = check_override(prof, "school", "numeric")
    assert msg and "can be read as numbers" in msg and "school_0" in msg


def test_malformed_reproduction_plans_and_unknown_findings_are_refused(client, assets):
    """Hand-made requests: a null or wrongly shaped part of a reproduction plan is refused before anything is saved; a
    filter on a non-finite number gets an error; a consistency finding that does not exist cannot be dismissed."""
    p = client.post("/api/projects", json={"kind": "paper"}).json()
    try:
        for role, name in [("paper", "rural_broadband_paper.pdf"), ("data", "rural_broadband_survey.csv")]:
            with (assets / name).open("rb") as f:
                client.post(f"/api/projects/{p['id']}/files", data={"role": role, "process": "false"},
                            files={"file": (name, f)})
        client.post(f"/api/projects/{p['id']}/process")
        _wait(client, f"/api/papers/{p['id']}", lambda s: (s["project"]["state"].get("processing") or {}).get(
            "status") in {"done", "error"})
        plan = client.post(f"/api/papers/{p['id']}/plans", json={"target_id": "table-2"}).json()
        d = plan["data"]
        for bad in ({**d, "sample": None}, {**d, "sample": []}, {**d, "sample": "x"}, {**d, "analysis": None},
                    {**d, "sample": {**d["sample"], "filters": [1, 2]}}, {**d, "sample": {**d["sample"], "filters": None}},
                    {**d, "sample": {**d["sample"], "filters": ["s"]}}, {**d, "sample": {**d["sample"], "filters": [None]}},
                    {**d, "comparisons": [1]}):
            r = client.put(f"/api/plans/{plan['id']}", json={"data": bad})
            assert r.status_code == 422, (bad.get("sample"), r.status_code, r.text)
        assert client.get(f"/api/plans/{plan['id']}").json()["data"]["sample"] == d["sample"]   # nothing saved
        for value in ("nan", "inf", None):
            bad = {**d, "sample": {**d["sample"], "filters": [{"id": "fx", "column": "age", "op": "==", "value": value}]}}
            view = client.put(f"/api/plans/{plan['id']}", json={"data": bad}).json()
            assert any("filter on 'age'" in e for e in view["errors"]), (value, view["errors"])
            assert client.post(f"/api/plans/{plan['id']}/approve").status_code in {409, 422}
        r = client.post(f"/api/papers/{p['id']}/consistency/dismiss",
                        json={"target_id": "nope", "row_index": 99, "col_index": 99, "kind": "zzz"})
        assert r.status_code == 422
        r = client.post(f"/api/papers/{p['id']}/consistency/dismiss",
                        json={"target_id": "nope", "row_index": 99, "col_index": 99, "kind": "zzz", "dismissed": False})
        assert r.status_code == 200                                     # undoing is always allowed
    finally:
        client.delete(f"/api/projects/{p['id']}")
