"""Run real open-access papers through a running server and check what was extracted from them.

    ORS_BASE=http://127.0.0.1:8765 python3 scripts/real_papers_check.py <folder-with-pdfs>

The folder holds <key>.pdf for the papers listed in e2e/real_papers.json (download them from their DOIs).
Papers that are not in the folder are skipped and reported. Each paper is uploaded to a new project, processed,
compared with its expectations, and the project is deleted again. Use an isolated server
(scripts/snapshot-server.sh). Exits non-zero if any expectation fails.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

B = os.environ.get("ORS_BASE", "http://127.0.0.1:8765")
SPEC = Path(__file__).resolve().parents[1] / "e2e" / "real_papers.json"


def req(method: str, path: str, body=None, raw: bytes | None = None, ctype: str = "application/json"):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    r = urllib.request.Request(B + path, method=method, data=data, headers={"Content-Type": ctype} if data else {})
    try:
        return json.load(urllib.request.urlopen(r, timeout=300))
    except urllib.error.HTTPError as e:
        return {"_error": e.code, "_body": e.read().decode()[:300]}


def upload(project_id: str, pdf: Path) -> dict:
    b = uuid.uuid4().hex
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="role"\r\n\r\npaper\r\n',
             f'--{b}\r\nContent-Disposition: form-data; name="process"\r\n\r\ntrue\r\n',
             f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{pdf.name}"\r\n'
             "Content-Type: application/pdf\r\n\r\n"]
    raw = "".join(parts).encode() + pdf.read_bytes() + f"\r\n--{b}--\r\n".encode()
    return req("POST", f"/api/projects/{project_id}/files", raw=raw, ctype=f"multipart/form-data; boundary={b}")


def raws(cells: list[dict]) -> list[str]:
    return [c.get("raw", "") for c in cells]


def check(key: str, exp: dict, state: dict) -> list[str]:
    errs = []
    proc = state["project"]["state"].get("processing") or {}
    if "error_type" in exp:
        got = (proc.get("error") or {}).get("type")
        return [] if got == exp["error_type"] else [f"expected processing error {exp['error_type']}, got {got!r}"]
    if proc.get("status") != "done":
        return [f"processing did not finish: {proc}"]
    title = (state.get("document") or {}).get("title", "")
    if exp.get("title_starts") and not title.startswith(exp["title_starts"]):
        errs.append(f"title {title[:80]!r}")
    targets = {t["id"]: t for t in state.get("targets", [])}
    for tid, te in exp.get("targets", {}).items():
        t = targets.get(tid)
        if t is None:
            errs.append(f"{tid}: not detected (found {sorted(targets)})")
            continue
        tb = t.get("table") or {}
        for k in ("classification", "supported", "label", "continued_on"):
            if k in te and t.get(k) != te[k]:
                errs.append(f"{tid}: {k} is {t.get(k)!r}, expected {te[k]!r}")
        if "layout" in te and tb.get("layout") != te["layout"]:
            errs.append(f"{tid}: layout is {tb.get('layout')!r}, expected {te['layout']!r}")
        if "columns" in te and tb.get("columns") != te["columns"]:
            errs.append(f"{tid}: columns are {tb.get('columns')}, expected {te['columns']}")
        if "n_columns" in te and len(tb.get("columns", [])) != te["n_columns"]:
            errs.append(f"{tid}: {len(tb.get('columns', []))} columns, expected {te['n_columns']}")
        if "row" in te:
            want = te["row"]
            row = next((r for r in tb.get("rows", []) if r["label"] == want["label"]), None)
            if row is None:
                errs.append(f"{tid}: row {want['label']!r} not found")
                continue
            for part in ("values", "se"):
                if part in want and raws(row.get(part, []))[:len(want[part])] != want[part]:
                    errs.append(f"{tid} / {want['label']}: {part} {raws(row.get(part, []))}, expected {want[part]}")
    return errs


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    folder = Path(sys.argv[1])
    spec = json.loads(SPEC.read_text())
    failed, skipped = 0, []
    for paper in spec["papers"]:
        pdf = folder / f"{paper['key']}.pdf"
        if not pdf.exists():
            skipped.append(paper["key"])
            continue
        proj = req("POST", "/api/projects", {"kind": "paper", "title": f"Real-paper check: {paper['key']}"})
        try:
            up = upload(proj["id"], pdf)
            if "_error" in up:
                print(f"FAIL {paper['key']}: upload {up}")
                failed += 1
                continue
            t0 = time.time()
            state = {}
            while time.time() - t0 < 240:
                state = req("GET", f"/api/papers/{proj['id']}")
                if (state["project"]["state"].get("processing") or {}).get("status") in ("done", "error"):
                    break
                time.sleep(1)
            errs = check(paper["key"], paper["expect"], state)
            print(("ok  " if not errs else "FAIL") + f" {paper['key']} ({time.time() - t0:.0f} s)")
            for e in errs:
                print("       " + e)
            failed += bool(errs)
        finally:
            req("DELETE", f"/api/projects/{proj['id']}")
    if skipped:
        print("skipped (no PDF in the folder):", ", ".join(skipped))
    print(f"{len(spec['papers']) - len(skipped) - failed} passed, {failed} failed, {len(skipped)} skipped")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
