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
