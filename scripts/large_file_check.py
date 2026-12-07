"""Large-file check: profile and analyse files near the limits and report times against the run limit.

    python3 scripts/large_file_check.py http://127.0.0.1:8765

Point it at an isolated server (e.g. scripts/snapshot-server.sh HEAD 8765 /tmp/ors-large), never at your own
workspace: it creates three projects. It generates, in a temporary folder:
  - big.parquet  1,000,000 rows x 12 columns (from the sample district data, resampled);
  - big.csv      ~370,000 rows (about 25 MB, under the 50 MB upload limit);
  - wide.csv     20,000 rows x 300 columns.
Each run must finish within the sandbox time limit (180 s by default). Needs pandas, numpy and pyarrow (the
backend's environment has them: run it with backend/.venv/bin/python).
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = {
    "big.parquet": ["How do graduation rates differ by locale?", "What predicts graduation rates?",
                    "Is per pupil spending associated with graduation rates, controlling for pct low income and locale?",
                    "How has graduation rate changed over time?", "Can we group districts into clusters by spending and absence?"],
    "big.csv": ["How do graduation rates differ by locale?", "What predicts graduation rates?"],
    "wide.csv": ["What predicts outcome?", "Can we predict group from v000 and v001?", "How does outcome differ by group?"],
}


def make_files(folder: Path) -> None:
    rng = np.random.default_rng(1)
    src = pd.read_csv(ROOT / "backend" / "app" / "samples" / "assets" / "district_indicators.csv")
    for name, n in (("big.parquet", 1_000_000), ("big.csv", 370_000)):
        d = src.iloc[rng.integers(0, len(src), n)].reset_index(drop=True)
        d["district_id"] = [f"D{i:07d}" for i in range(n)]
        d.to_parquet(folder / name, index=False) if name.endswith(".parquet") else d.to_csv(folder / name, index=False)
    w = pd.DataFrame({f"v{i:03d}": rng.normal(size=20_000).round(3) for i in range(297)})
    w["group"] = rng.choice(["a", "b", "c"], 20_000)
    w["year"] = rng.integers(2015, 2023, 20_000)
    w["outcome"] = w["v000"] * 0.3 + rng.normal(size=20_000)
    w.to_csv(folder / "wide.csv", index=False)


def main(base: str) -> int:
    def req(method, path, body=None, raw=None, ctype="application/json"):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        r = urllib.request.Request(base + path, method=method, data=data, headers={"Content-Type": ctype} if data else {})
        try:
            return json.load(urllib.request.urlopen(r, timeout=900))
        except urllib.error.HTTPError as e:
            return {"_error": e.code, "_body": e.read().decode()[:300]}

    def wait(path, done, limit=900):
        t0 = time.time()
        while time.time() - t0 < limit:
            s = req("GET", path)
            if done(s):
                return s, time.time() - t0
            time.sleep(1)
        return s, None

    health = req("GET", "/api/health")
    limit_s = (health.get("limits") or {}).get("timeout_s", 180)
    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        make_files(folder)
        for name, questions in QUESTIONS.items():
            p = req("POST", "/api/projects", {"kind": "dataset", "title": f"Large-file check: {name}"})
            body = (b"--b\r\nContent-Disposition: form-data; name=\"role\"\r\n\r\ndata\r\n--b\r\n"
                    + f"Content-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n".encode()
                    + b"Content-Type: application/octet-stream\r\n\r\n" + (folder / name).read_bytes() + b"\r\n--b--\r\n")
            up = req("POST", f"/api/projects/{p['id']}/files", raw=body, ctype="multipart/form-data; boundary=b")
            if "_error" in up:
                print(f"{name}: upload failed {up}")
                failures += 1
                continue
            s, tp = wait(f"/api/datasets/{p['id']}", lambda s: s["profile"] is not None
                         or (s["project"]["state"].get("processing") or {}).get("status") == "error")
            if not s["profile"]:
                print(f"{name}: profiling failed {s['project']['state'].get('processing')}")
                failures += 1
                continue
            o = s["profile"]["overview"]
            print(f"{name}: {o['n_rows']:,} rows x {o['n_columns']} columns, profiled in {tp:.1f} s")
            for q in questions:
                plan = req("POST", f"/api/datasets/{p['id']}/assess", {"question": q}).get("plan")
                if not plan:
                    print(f"   (no plan for: {q})")
                    continue
                req("POST", f"/api/plans/{plan['id']}/approve")
                run = req("POST", f"/api/plans/{plan['id']}/run")
                r, tr = wait(f"/api/runs/{run['id']}", lambda x: x["status"] not in {"queued", "running"})
                ok = r["status"] == "succeeded"
                failures += not ok
                note = next((w for w in (r.get("outputs") or {}).get("warnings", []) if "time limit" in w), "")
                print(f"   {plan['data']['method']:<16} {r['status']:<10} {tr:6.1f} s / {limit_s} s"
                      + (f"  — {(r.get('error') or {}).get('message', '')[:100]}" if not ok else "")
                      + (f"  [{note[:90]}…]" if note else ""))
    print("OK" if not failures else f"{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765"))
