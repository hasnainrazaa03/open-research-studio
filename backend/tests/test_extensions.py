"""Replicate, then extend: a matched reproduction starts a new dataset project, labelled as an extension and never
counted in the paper's verdicts; what could not carry over is listed."""
import time


def _wait(client, path, done, timeout=150):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = client.get(path).json()
        if done(r):
            return r
        time.sleep(0.5)
    raise AssertionError(f"timed out waiting for {path}")


def test_a_matched_reproduction_extends_into_a_labelled_dataset_project(client):
    from app.samples.seed import seed_samples

    before = {p["id"] for p in client.get("/api/workspace").json()["projects"]}
    seed_samples(only_missing=True)
    ws = _wait(client, "/api/workspace", lambda w: w["runs"] and not any(r["status"] in {"queued", "running"}
                                                                         for r in w["runs"]))
    try:
        main = next(r for r in ws["runs"] if r["title"] == "Reproduce Table 2" and r["status"] == "succeeded")
        paper_id = client.get(f"/api/runs/{main['id']}").json()["project"]["id"]
        coverage_before = client.get(f"/api/papers/{paper_id}").json()["results"]
        authors = next((r for r in ws["runs"] if r.get("code_origin") == "uploaded"), None)
        if authors:
            assert client.post(f"/api/runs/{authors['id']}/extend").status_code == 409   # nothing compared

        out = client.post(f"/api/runs/{main['id']}/extend").json()
        ext_id = out["project_id"]
        st = _wait(client, f"/api/datasets/{ext_id}", lambda s: (s["project"]["state"].get("extension_of") or {}).get("plan_id")
                   or (s["project"]["state"].get("extension_of") or {}).get("plan_error"))
        ext = st["project"]["state"]["extension_of"]
        assert ext["run_id"] == main["id"] and ext["verdict"] == "matched" and ext["plan_id"], ext
        assert any("logarithm" in d and "same rows" in d for d in ext["differences"])   # said, with the rows kept
        assert any("linear probability model" in d for d in ext["differences"])        # OLS on a 0/1 outcome stays OLS
        assert client.post(f"/api/runs/{main['id']}/extend").json()["project_id"] == ext_id   # opened, not copied
        plan = client.get(f"/api/plans/{ext['plan_id']}").json()
        snap = client.get(f"/api/runs/{main['id']}").json()["plan_snapshot"]
        assert plan["data"]["variables"]["outcome"] == snap["analysis"]["outcome"]
        assert plan["data"]["extension_of"]["run_id"] == main["id"] and not plan["data"]["preprocessing"]["sentinels"]
        inputs = client.get(f"/api/runs/{main['id']}").json()["inputs"]
        assert st["data_file"]["sha256"] == next(i["sha256"] for i in inputs if i["role"] == "data")   # its own copy
        client.post(f"/api/plans/{ext['plan_id']}/approve")
        run = client.post(f"/api/plans/{ext['plan_id']}/run").json()
        run = _wait(client, f"/api/runs/{run['id']}", lambda r: r["status"] not in {"queued", "running"})
        assert run["status"] == "succeeded", run.get("error")
        # The same estimator on the same rows as the reproduction.
        assert run["outputs"]["values"]["model"] == "ols"
        repro_n = client.get(f"/api/runs/{main['id']}").json()["outputs"]["values"]["n:sample"]
        assert run["outputs"]["values"]["n_used"] == repro_n

        # The paper project is unchanged and lists the extension apart; the extension's report says what it is.
        assert client.get(f"/api/papers/{paper_id}").json()["results"] == coverage_before
        assert client.get(f"/api/runs/{main['id']}").json()["extensions"][0]["project_id"] == ext_id
        rep = str(client.get(f"/api/projects/{paper_id}/report").json())
        assert "Extensions (not part of the reproduction)" in rep
        drep = client.get(f"/api/projects/{ext_id}/report").json()
        assert "not part of the reproduction" in str(drep["sections"][0])
        assert "linear probability model" in str(drep) and "Column types the app set" in str(drep)
        assert "Column types you corrected" not in str(drep)                    # the app changed it, not you

        # Another question in the extension is not "the same analysis" as the reproduction.
        other = client.post(f"/api/datasets/{ext_id}/assess", json={"question": "How does age differ by region?"}).json()
        client.post(f"/api/plans/{other['plan']['id']}/approve")
        prev = client.get(f"/api/plans/{other['plan']['id']}").json()["exposure_preview"]["earlier_runs"]
        assert prev[0]["id"] == main["id"] and prev[0]["same_analysis"] is False
        again = client.post(f"/api/runs/{main['id']}/extend?again=true").json()["project_id"]
        assert client.get(f"/api/datasets/{again}").json()["project"]["title"].startswith("Extension 2 of")
        third = client.post(f"/api/runs/{main['id']}/extend?again=true").json()["project_id"]
        client.delete(f"/api/projects/{again}")                                  # numbers are not reused
        fourth = client.post(f"/api/runs/{main['id']}/extend?again=true").json()["project_id"]
        assert client.get(f"/api/datasets/{fourth}").json()["project"]["title"].startswith("Extension 4 of"), third
        client.patch(f"/api/projects/{fourth}", json={"title": "My broadband extension"})   # renamed: keeps its number
        fifth = client.post(f"/api/runs/{main['id']}/extend?again=true").json()["project_id"]
        assert client.get(f"/api/datasets/{fifth}").json()["project"]["title"].startswith("Extension 5 of")
        # Once the paper project is deleted, the extension still records the reproduction it started from.
        client.delete(f"/api/projects/{paper_id}")
        prev = client.get(f"/api/plans/{other['plan']['id']}").json()["exposure_preview"]["earlier_runs"]
        assert prev[0]["id"] == main["id"] and "has since been deleted" in prev[0]["title"]
        assert prev[0]["created_at"] == main["created_at"]                        # the reproduction's own date
        assert client.get(f"/api/runs/{run['id']}").json()["extension_source_exists"] is False
    finally:
        for p in client.get("/api/workspace").json()["projects"]:
            if p["id"] not in before:
                client.delete(f"/api/projects/{p['id']}")
