"""Robustness sweep for dataset analyses: the primary analysis beside one variant per settled choice, all run and all
shown, reported as exploratory; never a replacement for the planned result."""
import time


def _wait(client, path, done, timeout=150):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = client.get(path).json()
        if done(r):
            return r
        time.sleep(0.5)
    raise AssertionError(f"timed out waiting for {path}")


def test_sweep_runs_each_settled_choice_once_and_reports_beside_the_primary(client, assets):
    p = client.post("/api/projects", json={"kind": "dataset", "title": "Sweep"}).json()
    try:
        with (assets / "district_indicators.csv").open("rb") as f:
            client.post(f"/api/projects/{p['id']}/files", data={"role": "data"}, files={"file": ("d.csv", f)})
        _wait(client, f"/api/datasets/{p['id']}", lambda s: s["profile"] is not None)
        plan = client.post(f"/api/datasets/{p['id']}/assess",
                           json={"question": "Is spending per pupil associated with graduation rates, controlling for "
                                             "low income?"}).json()["plan"]
        assert plan["data"]["method"] == "regression", plan["data"]["method"]
        assert client.post(f"/api/plans/{plan['id']}/sweep").status_code == 422      # approve first
        client.post(f"/api/plans/{plan['id']}/approve")
        run = client.post(f"/api/plans/{plan['id']}/run").json()
        _wait(client, f"/api/runs/{run['id']}", lambda r: r["status"] not in {"queued", "running"})

        sw = client.get(f"/api/plans/{plan['id']}/sweep").json()
        ids = {c["id"] for c in sw["proposed"]}
        assert {"per_unit", "cluster", "trim", "winsorize"} <= ids and len(ids) <= 8   # district-years: a panel
        out = client.post(f"/api/plans/{plan['id']}/sweep").json()
        assert len(out["run_ids"]) == len(ids)
        assert client.post(f"/api/plans/{plan['id']}/sweep").json()["run_ids"] == []   # each choice once
        sw = _wait(client, f"/api/plans/{plan['id']}/sweep", lambda s: not any(v["running"] for v in s["variants"]))
        assert all(v["run"]["status"] == "succeeded" for v in sw["variants"]), [v["run"] for v in sw["variants"]]
        by = {v["choice"]["id"]: v for v in sw["variants"]}
        assert by["per_unit"]["n_used"] < sw["primary"]["n_used"]                       # one row per district
        assert by["trim"]["n_used"] < sw["primary"]["n_used"]
        assert by["cluster"]["n_used"] == sw["primary"]["n_used"]                      # same rows, other errors
        assert set(by["cluster"]["values"]) == set(sw["primary"]["values"]) and by["cluster"]["holds"]
        # Same estimates with clustered errors; only the p-values move.
        k = next(iter(sw["primary"]["values"]))
        assert abs(by["cluster"]["values"][k]["value"] - sw["primary"]["values"][k]["value"]) < 1e-9
        code = client.get(f"/api/runs/{by['cluster']['run']['id']}").json()["code"]
        assert "cov_type='cluster'" in code
        # 7.3: the explorable report switches each settled choice to its variant (one at a time)
        from tests.test_api import explorable_data

        page = client.get(f"/api/runs/{run['id']}/export/explorable")
        assert page.status_code == 200
        data = explorable_data(page.text)
        assert {d["id"] for d in data["decisions"]} == ids and data["mode"] == "one choice at a time"
        assert len(data["variants"]) == len(ids) + 1 and all(len(d["options"]) == 2 for d in data["decisions"])
        assert {x["key"] for x in data["values"]} == set(sw["primary"]["values"]) | {"Rows used"}
        tv = next(x for x in data["variants"] if x["choices"]["trim"] == "variant")
        assert tv["values"]["Rows used"] == by["trim"]["n_used"] and sum(c == "variant" for c in tv["choices"].values()) == 1
        assert "D0001" not in page.text                                            # numbers only, never rows
        # The same file from a variant's own run starts from that variant
        vdata = explorable_data(client.get(f"/api/runs/{by['trim']['run']['id']}/export/explorable").text)
        assert len(vdata["variants"]) == len(ids) + 1 and vdata["start"]["trim"] == "variant"
        assert sum(c == "variant" for c in vdata["start"].values()) == 1

        # Variant runs say what they are; the report keeps them beside the primary, not as results of their own.
        vrun = client.get(f"/api/runs/{by['trim']['run']['id']}").json()
        assert vrun["plan_snapshot"]["sweep_choice"]["id"] == "trim" and vrun["plan_snapshot"]["variant_of"] == plan["id"]
        rep = client.get(f"/api/projects/{p['id']}/report").json()
        text = str(rep)
        assert "Robustness sweep (exploratory" in text and rep["headline"].startswith("1 analysis")
        # The primary plan can still be edited (variants are not newer versions of it).
        data = plan["data"]
        data["options"] = {**data.get("options", {}), "standardize": True}
        assert client.put(f"/api/plans/{plan['id']}", json={"data": data}).status_code == 200
    finally:
        client.delete(f"/api/projects/{p['id']}")


def test_sweep_judges_only_directions_keeps_the_latest_dated_row_and_never_replaces_the_primary(client):
    import io
    import random

    rnd = random.Random(3)
    lines = ["firm_id,report_date,ad_spend,sales"]
    for f in range(40):
        for d in ("12/15/2021", "06/15/2022", "01/15/2023"):   # text order differs from date order
            x = rnd.uniform(0, 10)
            lines.append(f"F{f:03d},{d},{x:.3f},{2 + 0.5 * x + rnd.gauss(0, 1):.3f}")
    p = client.post("/api/projects", json={"kind": "dataset", "title": "Sweep dates"}).json()
    try:
        client.post(f"/api/projects/{p['id']}/files", data={"role": "data"},
                    files={"file": ("panel.csv", io.BytesIO(("\n".join(lines) + "\n").encode()))})
        st = _wait(client, f"/api/datasets/{p['id']}", lambda s: s["profile"] is not None)
        assert st["profile"]["overview"]["structure"]["type"] == "panel"
        plan = client.post(f"/api/datasets/{p['id']}/assess", json={"question": "Is ad spend associated with sales?"}).json()["plan"]
        client.post(f"/api/plans/{plan['id']}/approve")
        assert "Run the plan first" in client.post(f"/api/plans/{plan['id']}/sweep").json()["error"]["message"]
        run = client.post(f"/api/plans/{plan['id']}/run").json()
        _wait(client, f"/api/runs/{run['id']}", lambda r: r["status"] not in {"queued", "running"})
        client.post(f"/api/plans/{plan['id']}/sweep")
        sw = _wait(client, f"/api/plans/{plan['id']}/sweep", lambda s: s["variants"] and not any(v["running"] for v in s["variants"]))
        by = {v["choice"]["id"]: v for v in sw["variants"]}
        assert by["per_unit"]["n_used"] == 40                                   # every firm, its latest date
        code = client.get(f"/api/runs/{by['per_unit']['run']['id']}").json()["code"]
        assert "pd.to_datetime" in code
        # Variants are their own plans, never versions of the primary; the primary keeps its place.
        assert all(client.get(f"/api/plans/{v['plan_id']}").json()["parent_id"] is None for v in sw["variants"])
        assert client.post(f"/api/plans/{plan['id']}/commit", json={}).status_code == 409     # results were seen
        assert client.delete(f"/api/plans/{plan['id']}").status_code == 409
        vplan = client.get(f"/api/plans/{by['trim']['plan_id']}").json()
        data = vplan["data"]
        data["options"] = {**data.get("options", {}), "standardize": True}
        edited = client.put(f"/api/plans/{vplan['id']}", json={"data": data}).json()
        assert not edited["data"].get("sweep_choice") and not edited["title"].startswith("Variant ·")   # yours now
        client.post(f"/api/plans/{edited['id']}/approve")
        er = client.post(f"/api/plans/{edited['id']}/run").json()
        _wait(client, f"/api/runs/{er['id']}", lambda r: r["status"] not in {"queued", "running"})
        rep = str(client.get(f"/api/projects/{p['id']}/report").json())
        assert "Robustness sweep (exploratory" in rep and "replaced by the version shown" not in rep

        # A method with no direction to judge: changes are shown, nothing is called the same conclusion.
        desc = client.post(f"/api/datasets/{p['id']}/assess", json={"question": "What are the average sales?"}).json()["plan"]
        client.post(f"/api/plans/{desc['id']}/approve")
        r2 = client.post(f"/api/plans/{desc['id']}/run").json()
        _wait(client, f"/api/runs/{r2['id']}", lambda r: r["status"] not in {"queued", "running"})
        client.post(f"/api/plans/{desc['id']}/sweep")
        sw = _wait(client, f"/api/plans/{desc['id']}/sweep", lambda s: s["variants"] and not any(v["running"] for v in s["variants"]))
        assert all(x is None for v in sw["variants"] for x in v["holds"].values())
        assert any(c for v in sw["variants"] for c in v["change"].values())
    finally:
        client.delete(f"/api/projects/{p['id']}")


def test_only_directions_are_judged_and_one_choice_is_one_deviation():
    from app.services.commitments import deviations
    from app.services.datasets.sweep import _holds, _signed, choices

    assert _signed("group_comparison", "difference in means") and not _signed("group_comparison", "eta²")
    assert _holds((0.067, 0.01), (0.005, 0.4), _signed("group_comparison", "eta²")) is None   # shown, not judged
    profile = {"overview": {"n_duplicate_rows": 0},
               "columns": [{"name": "employed", "kind": "numeric", "n_unique": 2, "stats": {}},
                           {"name": "age", "kind": "numeric", "n_unique": 40, "stats": {}}]}
    plan = {"method": "regression", "variables": {"outcome": "employed", "predictors": ["age"]}, "preprocessing": {}}
    assert not [c for c in choices(plan, profile) if c["id"] in {"trim", "winsorize"}]   # a 0/1 outcome: no change

    class Run:
        inputs: list = []
    committed = {"plan_data": {"method": "regression", "variables": plan["variables"], "preprocessing": {"filters": []}}}
    snap = {**committed["plan_data"], "preprocessing": {"filters": [], "outliers": {"column": "employed", "mode": "trim",
                                                                                  "lower": 0.01, "upper": 0.99}}}
    devs = deviations(committed, snap, Run())
    assert [d["label"] for d in devs] == ["Extreme values"] and "1st–99th percentile" in devs[0]["b"]
