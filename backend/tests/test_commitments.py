"""Local pre-commitment: an approved plan committed before its first run, with a record of what had been seen; its
runs reported as pre-committed, other runs of the analysis as exploratory with their deviations; never proof of time."""
import time


def _wait(client, path, done, timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = client.get(path).json()
        if done(r):
            return r
        time.sleep(0.4)
    raise AssertionError(f"timed out waiting for {path}")


def _run(client, plan_id):
    r = client.post(f"/api/plans/{plan_id}/run").json()
    return _wait(client, f"/api/runs/{r['id']}", lambda x: x["status"] not in {"queued", "running"})


def test_commit_before_running_then_explore(client, assets):
    p = client.post("/api/projects", json={"kind": "dataset", "title": "Commitments"}).json()
    try:
        with (assets / "district_indicators.csv").open("rb") as f:
            assert client.post(f"/api/projects/{p['id']}/files", data={"role": "data"},
                               files={"file": ("d.csv", f)}).status_code == 200
        _wait(client, f"/api/datasets/{p['id']}", lambda s: s["profile"] is not None)
        # An earlier look: a question answered and run before the commitment, and the raw rows opened.
        early = client.post(f"/api/datasets/{p['id']}/assess",
                            json={"question": "How do graduation rates differ by region?"}).json()["plan"]
        client.post(f"/api/plans/{early['id']}/approve")
        early_run = _run(client, early["id"])
        assert client.post(f"/api/projects/{p['id']}/seen", json={"what": "raw_rows"}).json()["ok"]
        assert client.post(f"/api/projects/{p['id']}/seen", json={"what": "anything"}).status_code == 400

        plan = client.post(f"/api/datasets/{p['id']}/assess",
                           json={"question": "How do graduation rates differ by locale?"}).json()["plan"]
        view = client.get(f"/api/plans/{plan['id']}").json()
        assert "Approve" in view["commit_block"]                          # a draft cannot be committed
        view = client.post(f"/api/plans/{plan['id']}/approve").json()
        assert view["commit_block"] is None and view["exposure_preview"]["raw_rows"]["times"] == 1
        prev = view["exposure_preview"]
        early_rec = next(r for r in prev["earlier_runs"] if r["id"] == early_run["id"])
        assert not early_rec["same_analysis"] and early_rec["shared_variables"]    # another question, same outcome
        assert "How do graduation rates differ by region?" in prev["questions"]

        view = client.post(f"/api/plans/{plan['id']}/commit", json={"expectation": "Urban districts graduate fewer."}).json()
        c = view["commitment"]
        assert c["intact"] and len(c["fingerprint"]) == 64 and c["expectation"].startswith("Urban")
        assert client.post(f"/api/plans/{plan['id']}/commit", json={}).status_code == 409   # once per version

        run = _run(client, plan["id"])
        assert run["commitment"]["status"] == "pre_committed"
        other = client.get(f"/api/runs/{early_run['id']}").json()["commitment"]
        assert other["status"] == "exploratory" and other["commitment"] is None   # another analysis: not covered

        # An edit after the commitment: a new version, reported as exploratory with its deviations.
        data = plan["data"]
        data["variables"]["group"] = "region"
        new = client.put(f"/api/plans/{plan['id']}", json={"data": data}).json()
        assert client.post(f"/api/plans/{new['id']}/approve").json()["commitment"] is None
        explored = _run(client, new["id"])
        st = explored["commitment"]
        assert st["status"] == "exploratory" and st["commitment"]["id"] == c["id"]
        assert any("region" in str(d["b"]) for d in st["deviations"])
        # A plan that already ran cannot be committed afterwards.
        assert "already been run" in client.post(f"/api/plans/{new['id']}/commit", json={}).json()["error"]["message"]

        rep = client.get(f"/api/projects/{p['id']}/report").json()
        sec = next(s for s in rep["sections"] if s["id"] == "commitments")
        text = str(sec)
        assert "Not proof of time" in text and "Pre-committed" in text and "Exploratory" in text
        assert f"How run {explored['id']} deviates from the commitment" in text
        md = client.get(f"/api/projects/{p['id']}/report.md").text
        assert "Pre-committed and exploratory results" in md and c["fingerprint"] in md

        # A record edited after the fact no longer matches its fingerprint, and says so.
        from app.db import SessionLocal
        from app.models import Artifact

        with SessionLocal() as db:
            a = db.query(Artifact).filter(Artifact.project_id == p["id"], Artifact.kind == "plan_commitment").one()
            a.data = {**a.data, "expectation": "Rewritten later."}
            db.commit()
        assert client.get(f"/api/plans/{plan['id']}").json()["commitment"]["intact"] is False
        assert "changed since it was committed" in client.get(f"/api/projects/{p['id']}/report.md").text
    finally:
        client.delete(f"/api/projects/{p['id']}")


def test_commitments_hold_against_rewrites_workarounds_and_tampering(client, assets):
    import hashlib
    import io
    import json
    import zipfile

    p = client.post("/api/projects", json={"kind": "dataset", "title": "Commitments 2"}).json()
    try:
        with (assets / "district_indicators.csv").open("rb") as f:
            client.post(f"/api/projects/{p['id']}/files", data={"role": "data"}, files={"file": ("d.csv", f)})
        _wait(client, f"/api/datasets/{p['id']}", lambda s: s["profile"] is not None)
        q = "How do graduation rates differ by locale?"
        plan = client.post(f"/api/datasets/{p['id']}/assess", json={"question": q}).json()["plan"]
        client.post(f"/api/plans/{plan['id']}/approve")
        assert client.post(f"/api/projects/{p['id']}/seen", json={"what": "finding_rows"}).json()["ok"]
        c1 = client.post(f"/api/plans/{plan['id']}/commit", json={}).json()["commitment"]
        assert client.delete(f"/api/plans/{plan['id']}").status_code == 409            # the record stays

        # An approved edit supersedes the committed version, which stays runnable.
        data = plan["data"]
        data["variables"]["group"] = "region"
        v2 = client.put(f"/api/plans/{plan['id']}", json={"data": data}).json()
        client.post(f"/api/plans/{v2['id']}/approve")
        pre = _run(client, plan["id"])
        assert pre["status"] == "succeeded" and pre["commitment"]["status"] == "pre_committed"
        explored = _run(client, v2["id"])
        assert explored["commitment"]["status"] == "exploratory"

        # The same question asked again: another plan for the same analysis, exploratory against the commitment.
        again = client.post(f"/api/datasets/{p['id']}/assess", json={"question": q}).json()["plan"]
        client.post(f"/api/plans/{again['id']}/approve")
        st = _run(client, again["id"])["commitment"]
        assert st["status"] == "exploratory" and st["commitment"]["id"] == c1["id"]

        # A later commitment never relabels a run that deviated from the earlier one.
        data3 = client.get(f"/api/plans/{v2['id']}").json()["data"]
        data3["variables"]["group"] = "locale"
        v3 = client.put(f"/api/plans/{v2['id']}", json={"data": data3}).json()
        client.post(f"/api/plans/{v3['id']}/approve")
        client.post(f"/api/plans/{v3['id']}/commit", json={})
        st = client.get(f"/api/runs/{explored['id']}").json()["commitment"]
        assert st["status"] == "exploratory" and st["commitment"]["id"] == c1["id"] and st["deviations"]

        # New data after the commitment shows as a deviation of its own.
        text = (assets / "district_indicators.csv").read_text()
        client.post(f"/api/projects/{p['id']}/files", data={"role": "data"},
                    files={"file": ("d.csv", io.BytesIO((text + text.splitlines()[1] + "\n").encode()))})
        _wait(client, f"/api/datasets/{p['id']}", lambda s: s["data_file"]["version"] == 2 and s["profile"]
              and s["profile"].get("file_id") == s["data_file"]["file_id"])
        nd = client.post(f"/api/plans/{again['id']}/use-latest-data").json()
        client.post(f"/api/plans/{nd['id']}/approve")
        st = _run(client, nd["id"])["commitment"]
        assert any(d["label"] == "Data file" for d in st["deviations"]), st

        # The whole record can be checked outside the app; every field is covered by the fingerprint.
        rec = client.get(f"/api/plans/{plan['id']}/commitment.json").json()["record"]
        body = {k: v for k, v in rec.items() if k != "fingerprint"}
        assert hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest() == rec["fingerprint"]
        z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/projects/{p['id']}/export").content))
        assert f"commitments/commitment_{c1['id']}.json" in z.namelist()
        md = client.get(f"/api/projects/{p['id']}/report.md").text
        assert "rows behind data-quality findings shown 1 time" in md

        from app.db import SessionLocal
        from app.models import Artifact

        with SessionLocal() as db:
            a = db.query(Artifact).filter(Artifact.project_id == p["id"], Artifact.kind == "plan_commitment") \
                .order_by(Artifact.version).first()
            a.data = {**a.data, "lineage_root": "elsewhere"}
            db.commit()
        assert client.get(f"/api/plans/{plan['id']}").json()["commitment"]["intact"] is False
    finally:
        client.delete(f"/api/projects/{p['id']}")
