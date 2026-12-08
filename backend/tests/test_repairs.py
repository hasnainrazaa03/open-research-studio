"""Data repairs: proposed from the quality findings, decided once for the dataset, used by question checks and new
plans, pinned in each plan, and flagged when the decisions change later (services/datasets/repairs.py)."""
from __future__ import annotations

import copy
import time

import pytest

Q = "How do graduation rates differ by locale?"


def _wait(client, url, done, timeout=90):
    end = time.time() + timeout
    while time.time() < end:
        body = client.get(url).json()
        if done(body):
            return body
        time.sleep(0.3)
    raise AssertionError(f"timed out waiting for {url}")


def _dataset(client, path, title="Repairs"):
    p = client.post("/api/projects", json={"kind": "dataset", "title": title}).json()
    with path.open("rb") as f:
        assert client.post(f"/api/projects/{p['id']}/files", data={"role": "data"},
                           files={"file": (path.name, f)}).status_code == 200
    st = _wait(client, f"/api/datasets/{p['id']}", lambda s: s["profile"] is not None)
    return p, st


@pytest.fixture(scope="module")
def districts(client, assets):
    p, st = _dataset(client, assets / "district_indicators.csv", "Repairs: districts")
    yield p, st
    client.delete(f"/api/projects/{p['id']}")


def _repair(client, pid, rid, decision):
    r = client.put(f"/api/datasets/{pid}/repairs", json={"id": rid, "decision": decision})
    assert r.status_code == 200, r.text
    return r.json()


def test_findings_come_with_proposed_repairs(districts):
    _p, st = districts
    items = {i["id"]: i for i in st["repairs"]["items"]}
    assert set(items) == {"duplicates", "spellings:locale", "missing_codes:grad_rate"}
    assert all(i["status"] == "proposed" and i["applied"] and i["default"] == "apply" for i in items.values())
    assert items["missing_codes:grad_rate"]["rows"] == 14 and "999" in items["missing_codes:grad_rate"]["label"]


def test_a_decision_is_used_by_new_questions_and_plans(client, districts):
    p, _ = districts
    a = client.post(f"/api/datasets/{p['id']}/assess", json={"question": Q}).json()
    pre = a["plan"]["data"]["preprocessing"]
    assert pre["sentinels"] == {"grad_rate": [999.0]} and pre["normalize_categories"] == ["locale"]
    assert pre["drop_duplicates"] is True and pre["repairs"]["version"] == 0
    assert any("(a proposed repair" in r["text"] for r in a["assessment"]["reasons"])

    state = _repair(client, p["id"], "missing_codes:grad_rate", "declined")
    assert state["version"] == 1
    declined = next(i for i in state["items"] if i["id"] == "missing_codes:grad_rate")
    assert declined["status"] == "declined" and not declined["applied"]
    b = client.post(f"/api/datasets/{p['id']}/assess", json={"question": Q}).json()
    assert b["plan"]["data"]["preprocessing"]["sentinels"] == {}
    assert b["assessment"]["answerable"] == "partial"
    assert any("You declined treating them as missing" in r["text"] for r in b["assessment"]["reasons"])
    assert "missing-data codes" not in b["plan"]["code_preview"].split("## 2.")[1].split("## 3.")[0]

    _repair(client, p["id"], "missing_codes:grad_rate", "approved")
    c = client.post(f"/api/datasets/{p['id']}/assess", json={"question": Q}).json()
    decision = next(d for d in c["plan"]["data"]["decisions"] if d["id"] == "sentinel_grad_rate")
    assert decision["evidence"] == "user" and "Approved for this dataset" in decision["why"]
    _repair(client, p["id"], "missing_codes:grad_rate", None)  # back to the proposal


def test_a_plan_keeps_its_repairs_and_says_when_the_decisions_changed(client, districts):
    p, _ = districts
    plan = client.post(f"/api/datasets/{p['id']}/assess", json={"question": Q}).json()["plan"]
    assert client.post(f"/api/plans/{plan['id']}/approve").json()["status"] == "approved"
    assert client.get(f"/api/plans/{plan['id']}").json()["repairs_change"] is None

    _repair(client, p["id"], "spellings:locale", "declined")
    view = client.get(f"/api/plans/{plan['id']}").json()
    assert view["repairs_change"]["differs_in"] == ["merged spellings"]
    assert any("data repairs for this plan's data and columns have changed" in w for w in view["warnings"])
    assert view["data"]["preprocessing"]["normalize_categories"] == ["locale"]  # the approved plan is unchanged

    draft = client.post(f"/api/plans/{plan['id']}/use-current-repairs").json()
    assert draft["id"] != plan["id"] and draft["status"] == "draft" and draft["version"] == plan["version"] + 1
    assert draft["data"]["preprocessing"]["normalize_categories"] == []
    assert draft["repairs_change"] is None
    _repair(client, p["id"], "spellings:locale", None)


def test_an_unknown_repair_is_refused(client, districts):
    p, _ = districts
    r = client.put(f"/api/datasets/{p['id']}/repairs", json={"id": "missing_codes:nope", "decision": "approved"})
    assert r.status_code == 400 and "no proposed repair" in r.json()["error"]["message"]
    r = client.put(f"/api/datasets/{p['id']}/repairs", json={"id": "duplicates", "decision": "maybe"})
    assert r.status_code == 400


def test_placeholders_and_impossible_values_end_to_end(client, tmp_path):
    rows = ["school,region,pass_rate,score"]
    for i in range(60):
        region = ["North", "South", "NA", "-"][i % 4]
        rate = 130 if i % 15 == 0 else 40 + i % 50
        rows.append(f"S{i},{region},{rate},{50 + (i * 7) % 40}")
    path = tmp_path / "schools.csv"
    path.write_text("\n".join(rows) + "\n")
    p, st = _dataset(client, path, "Repairs: schools")
    try:
        items = {i["id"]: i for i in st["repairs"]["items"]}
        assert items["placeholders:region"]["applied"] and items["placeholders:region"]["default"] == "apply"
        oor = items["out_of_range:pass_rate"]
        assert oor["default"] == "keep" and not oor["applied"]  # changes present values: waits for approval

        a = client.post(f"/api/datasets/{p['id']}/assess",
                        json={"question": "How does pass rate differ by region?"}).json()
        pre = a["plan"]["data"]["preprocessing"]
        assert pre["placeholders"] == ["region"] and pre["out_of_range"] == {}

        _repair(client, p["id"], "out_of_range:pass_rate", "approved")
        b = client.post(f"/api/datasets/{p['id']}/assess",
                        json={"question": "How does pass rate differ by region?"}).json()
        plan = b["plan"]
        assert plan["data"]["preprocessing"]["out_of_range"] == {"pass_rate": {"low": 0, "high": 100}}
        assert "outside" in plan["code_preview"] and "placeholder" in plan["code_preview"]
        client.post(f"/api/plans/{plan['id']}/approve")
        run = client.post(f"/api/plans/{plan['id']}/run").json()
        run = _wait(client, f"/api/runs/{run['id']}", lambda x: x["status"] not in {"queued", "running"}, 180)
        assert run["status"] == "succeeded", run["error"]
        # "NA" is already read as missing when the file is loaded; the repair catches the remaining "-" ones.
        assert "Set 15 placeholder values to missing in region" in run["logs"]
        assert "Set 4 out-of-range values to missing in pass_rate" in run["logs"]
        report = client.get(f"/api/projects/{p['id']}/report").json()
        text = str(report)
        assert "Data repairs (repair set 1)" in text and "repair set 1:" in text
    finally:
        client.delete(f"/api/projects/{p['id']}")


def test_a_decision_for_other_values_is_proposed_again(client, districts):
    from app.db import session_scope
    from app.models import Project

    p, _ = districts
    _repair(client, p["id"], "missing_codes:grad_rate", "approved")
    with session_scope() as db:  # as if decided on an earlier data version with other codes
        proj = db.get(Project, p["id"])
        st = copy.deepcopy(proj.state)
        st["data_repairs"]["decisions"]["missing_codes:grad_rate"]["sig"] = "000000000000"
        proj.state = st
    item = next(i for i in client.get(f"/api/datasets/{p['id']}").json()["repairs"]["items"]
                if i["id"] == "missing_codes:grad_rate")
    assert item["status"] == "proposed" and item["changed_since_decision"] is True
    _repair(client, p["id"], "missing_codes:grad_rate", None)


def _csv(tmp_path, name, codes=(999, -99), extra_oor=0, spaces=False):
    rows = ["school,school_type,score,pass_pct,spend"]
    types = ["Public", "Private", "Charter"]
    for i in range(90):
        t = types[i % 3]
        if spaces and i % 9 == 0:
            t = t.replace("P", "P ") if t == "Public" else t  # "P ublic" is not a spelling variant; use inner spaces below
        score = codes[i % 2] if i % 15 == 0 else 50 + (i * 7) % 30
        pp = 150 if (i % 20 == 0 or (extra_oor and i % 31 == 1)) else 40 + i % 50
        rows.append(f"S{i},{t},{score},{pp},{'-' if i % 10 == 0 else 1000 + i}")
    path = tmp_path / name
    path.write_text("\n".join(rows) + "\n")
    return path


def _replace(client, pid, path):
    before = client.get(f"/api/datasets/{pid}").json()["data_file"]["file_id"]
    with path.open("rb") as f:
        assert client.post(f"/api/projects/{pid}/files", data={"role": "data"},
                           files={"file": ("data.csv", f)}).status_code == 200
    return _wait(client, f"/api/datasets/{pid}", lambda s: s["data_file"] and s["data_file"]["file_id"] != before
                 and s["profile"] is not None)


def test_replacing_the_data_flags_a_plan_whose_codes_changed(client, tmp_path):
    p, _ = _dataset(client, _csv(tmp_path, "v1.csv", codes=(999, -99)), "Repairs: replace")
    try:
        plan = client.post(f"/api/datasets/{p['id']}/assess", json={"question": "Does score differ by school type?"}).json()["plan"]
        assert plan["data"]["preprocessing"]["sentinels"] == {"score": [-99.0, 999.0]} or \
            sorted(plan["data"]["preprocessing"]["sentinels"]["score"]) == [-99.0, 999.0]
        client.post(f"/api/plans/{plan['id']}/approve")
        _replace(client, p["id"], _csv(tmp_path, "v2.csv", codes=(999, -9)))
        draft = client.post(f"/api/plans/{plan['id']}/use-latest-data").json()
        assert draft["repairs_change"] and "missing-data codes" in draft["repairs_change"]["differs_in"]
        fixed = client.post(f"/api/plans/{draft['id']}/use-current-repairs").json()
        assert sorted(fixed["data"]["preprocessing"]["sentinels"]["score"]) == [-9.0, 999.0]
        assert fixed["repairs_change"] is None
    finally:
        client.delete(f"/api/projects/{p['id']}")


def test_changing_the_plans_columns_brings_their_repairs_and_own_edits_stay_own(client, tmp_path):
    p, st = _dataset(client, _csv(tmp_path, "c.csv"), "Repairs: columns")
    try:
        _repair(client, p["id"], "out_of_range:pass_pct", "approved")
        plan = client.post(f"/api/datasets/{p['id']}/assess", json={"question": "Does score differ by school type?"}).json()["plan"]
        data = plan["data"]
        data["variables"]["outcome"] = "pass_pct"
        saved = client.put(f"/api/plans/{plan['id']}", json={"data": data, "if_match": plan["etag"]}).json()
        pre = saved["data"]["preprocessing"]
        assert pre["out_of_range"] == {"pass_pct": {"low": 0, "high": 100}} and "score" not in pre["sentinels"]
        assert any(d["id"] == "out_of_range_pass_pct" for d in saved["data"]["decisions"])

        # Your own edit is yours: unticking a repair is not "the dataset's repairs changed".
        data = saved["data"]
        data["preprocessing"]["out_of_range"] = {}
        saved = client.put(f"/api/plans/{saved['id']}", json={"data": data, "if_match": saved["etag"]}).json()
        if any(i["id"] == "placeholders:school_type" for i in st["repairs"]["items"]):
            _repair(client, p["id"], "placeholders:school_type", "declined")
        _repair(client, p["id"], "missing_codes:score", "declined")  # a column this plan no longer uses
        view = client.get(f"/api/plans/{saved['id']}").json()
        assert view["repairs_change"] is None, view["repairs_change"]
        client.post(f"/api/plans/{saved['id']}/approve")
        run = client.post(f"/api/plans/{saved['id']}/run").json()
        run = _wait(client, f"/api/runs/{run['id']}", lambda x: x["status"] not in {"queued", "running"}, 180)
        assert run["status"] == "succeeded", run["error"]
        # The run's plan dropped the out-of-range repair: its results say so, and the report does not claim it.
        assert any("not applied" in c.lower() for c in run["interpretation"]["caveats"])
        report = client.get(f"/api/projects/{p['id']}/report").json()
        repaired = [f["value"] for sec in report["sections"] for b in sec["blocks"] if b.get("type") == "facts"
                    for f in b["items"] if f["label"] == "Data repairs"]
        assert repaired and not any("outside 0–100" in v for v in repaired)
    finally:
        client.delete(f"/api/projects/{p['id']}")


def test_inner_spaces_are_merged_like_case(client, tmp_path):
    rows = ["area,value"] + [f"{a},{10 + i % 7}" for i, a in enumerate(
        ["Big City"] * 40 + ["Big   City"] * 5 + ["Small Town"] * 40 + ["Small  Town"] * 10)]
    path = tmp_path / "spaces.csv"
    path.write_text("\n".join(rows) + "\n")
    p, st = _dataset(client, path, "Repairs: spaces")
    try:
        assert any(i["id"] == "spellings:area" for i in st["repairs"]["items"])
        plan = client.post(f"/api/datasets/{p['id']}/assess", json={"question": "Does value differ by area?"}).json()["plan"]
        client.post(f"/api/plans/{plan['id']}/approve")
        run = client.post(f"/api/plans/{plan['id']}/run").json()
        run = _wait(client, f"/api/runs/{run['id']}", lambda x: x["status"] not in {"queued", "running"}, 180)
        assert run["status"] == "succeeded", run["error"]
        text = str(run["outputs"]["tables"])
        assert "Big   City" not in text and "Small  Town" not in text and "Big City" in text
    finally:
        client.delete(f"/api/projects/{p['id']}")


def test_signatures_follow_the_values_numeric_placeholders_are_not_proposed_and_stale_tabs_are_refused(client, tmp_path):
    p, st = _dataset(client, _csv(tmp_path, "s1.csv"), "Repairs: signatures")
    try:
        ids = {i["id"] for i in st["repairs"]["items"]}
        assert "placeholders:spend" not in ids  # numeric: '-' becomes missing anyway, and the run says so
        oor = next(i for i in st["repairs"]["items"] if i["id"] == "out_of_range:pass_pct")
        _repair(client, p["id"], "out_of_range:pass_pct", "approved")
        st2 = _replace(client, p["id"], _csv(tmp_path, "s2.csv", extra_oor=1))
        again = next(i for i in st2["repairs"]["items"] if i["id"] == "out_of_range:pass_pct")
        assert again["status"] == "proposed" and again["changed_since_decision"]
        r = client.put(f"/api/datasets/{p['id']}/repairs", json={"id": oor["id"], "decision": "declined", "sig": oor["sig"]})
        assert r.status_code == 409 and r.json()["error"]["code"] == "stale"
    finally:
        client.delete(f"/api/projects/{p['id']}")


def test_a_long_column_name_can_be_decided(client, tmp_path):
    long = "a_very_long_column_name_" * 30
    rows = [f"grp,{long}"] + [f"{'AB'[i % 2]},{999 if i % 10 == 0 else i}" for i in range(80)]
    path = tmp_path / "long.csv"
    path.write_text("\n".join(rows) + "\n")
    p, st = _dataset(client, path, "Repairs: long name")
    try:
        rid = next(i["id"] for i in st["repairs"]["items"] if i["kind"] == "missing_codes")
        assert len(rid) > 600
        _repair(client, p["id"], rid, "approved")
    finally:
        client.delete(f"/api/projects/{p['id']}")
