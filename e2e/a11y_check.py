"""Automated accessibility check: runs axe-core on every page and key interaction states, desktop and phone.

    ORS_BASE=http://127.0.0.1:8765 python3 e2e/a11y_check.py

Use an isolated server with the sample projects (scripts/snapshot-server.sh). Needs Python Playwright, Google
Chrome, and frontend/node_modules/axe-core (npm install). Exits non-zero if any serious or critical violation
is found; lists moderate and minor ones too.
"""
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

import signin  # e2e/signin.py: signs in first when ORS_E2E_PASSWORD is set

B = os.environ.get("ORS_BASE", "http://127.0.0.1:8765")
COOKIE = signin.session_cookie(B)
AXE = Path(__file__).resolve().parents[1] / "frontend" / "node_modules" / "axe-core" / "axe.min.js"


def wait_for_samples() -> dict:
    for _ in range(90):
        try:
            ws = json.load(urllib.request.urlopen(urllib.request.Request(B + "/api/workspace",
                                                                         headers=signin.headers(COOKIE))))
            if (len([p for p in ws["projects"] if p["is_sample"]]) >= 2 and ws["runs"]
                    and all(r["status"] not in ("queued", "running") for r in ws["runs"])):
                return ws
        except Exception:
            pass
        time.sleep(1)
    raise SystemExit("The server is not ready: the sample projects are missing, or runs were still in progress after "
                     "90 s. Wait for runs to finish (or use a fresh snapshot server) and run the check again.")


def api(method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(B + path, method=method, data=data,
                               headers=({"Content-Type": "application/json"} if data else {}) | signin.headers(COOKIE))
    return json.load(urllib.request.urlopen(r))


def main() -> int:
    ws = wait_for_samples()
    # Ten more projects make the sidebar counts two digits long: axe skips one-character text when it checks
    # contrast, so a fresh workspace would hide a low-contrast count. They are deleted at the end.
    fillers = [api("POST", "/api/projects", {"kind": "dataset", "title": f"Accessibility check {i}"})["id"] for i in range(10)]
    try:
        return _check(ws)
    finally:
        for pid in fillers:
            api("DELETE", f"/api/projects/{pid}")


def _check(ws: dict) -> int:
    paper = next(p for p in ws["projects"] if p["kind"] == "paper" and p["is_sample"])
    ds = next(p for p in ws["projects"] if p["kind"] == "dataset" and p["is_sample"])
    rep_run = next(r for r in ws["runs"] if r["kind"] == "reproduction" and r["status"] == "succeeded")
    ana_run = next(r for r in ws["runs"] if r["kind"] == "analysis" and r["status"] == "succeeded")
    # The sample's authors'-code plan and run (executed when Docker is available, "not executed" otherwise).
    authors_plan = next((x for x in ws.get("plans", []) if "authors' code" in (x.get("title") or "")), None)
    authors_run = next((r for r in ws["runs"] if "authors' code" in (r.get("title") or "")), None)
    pages = [
        ("home", "/", None), ("start dialog", "/", "start"), ("search", "/", "search"),
        ("papers", "/papers", None), ("datasets", "/datasets", None), ("runs", "/runs", None),
        ("workspace", "/workspace", None), ("settings", "/settings", None), ("how it works", "/how-it-works", None),
        ("new paper", "/papers/new", None), ("new dataset", "/datasets/new", None),
        ("paper walkthrough", f"/papers/{paper['id']}", None),
        ("paper guide", f"/papers/{paper['id']}?tab=guide", None),
        ("paper reproduce", f"/papers/{paper['id']}?tab=reproduce", None),
        ("paper materials", f"/papers/{paper['id']}?tab=materials", None),
        ("paper notes", f"/papers/{paper['id']}?tab=notes", None),
        ("paper report", f"/papers/{paper['id']}/report", None),
        ("dataset profile", f"/datasets/{ds['id']}?step=profile", None),
        ("dataset finding rows", f"/datasets/{ds['id']}?step=profile", "rows"),
        ("dataset column drawer", f"/datasets/{ds['id']}?step=profile", "drawer"),
        ("dataset raw rows", f"/datasets/{ds['id']}?step=profile&view=raw", None),
        ("dataset question", f"/datasets/{ds['id']}?step=question", None),
        ("dataset plan", f"/datasets/{ds['id']}?step=plan", None),
        ("dataset results", f"/datasets/{ds['id']}?step=results", None),
        ("reproduction run", f"/runs/{rep_run['id']}", None),
        ("analysis run", f"/runs/{ana_run['id']}", None),
        ("not found", "/nope", None),
        ("settings checked", "/settings", "check"),
    ] + ([("authors' code plan", f"/papers/{paper['id']}?tab=reproduce&plan={authors_plan['id']}", None)]
         if authors_plan else []) + ([("authors' code run", f"/runs/{authors_run['id']}", None)] if authors_run else [])
    serious = 0
    with sync_playwright() as pw:
        br = pw.chromium.launch(channel="chrome", headless=True)
        for device, viewport in (("desktop", {"width": 1400, "height": 900}), ("phone", {"width": 390, "height": 844})):
            # bypass_csp: axe-core is injected as a script, which the app's Content-Security-Policy rightly blocks.
            ctx = br.new_context(viewport=viewport, bypass_csp=True)
            signin.add_to(ctx, B, COOKIE)
            for name, url, action in pages:
                pg = ctx.new_page()
                pg.goto(B + url)
                pg.wait_for_load_state("networkidle")
                pg.wait_for_timeout(300)
                if action == "start":
                    pg.get_by_role("button", name="Start a project").click()
                elif action == "search":
                    pg.get_by_role("combobox").fill("broad")
                elif action == "rows":
                    pg.locator(".warn-item button").filter(has_text="Show").first.click()
                elif action == "drawer":
                    pg.locator("tr.col-row").first.click()
                elif action == "check":
                    pg.get_by_role("button", name="Check isolation").click()
                    pg.get_by_text("Could code running here").first.wait_for(timeout=60000)
                pg.wait_for_timeout(300)
                pg.add_script_tag(path=str(AXE))
                res = pg.evaluate("""async () => {
                    const r = await axe.run(document, { resultTypes: ['violations'] });
                    return r.violations.map(v => ({ id: v.id, impact: v.impact, help: v.help, n: v.nodes.length,
                                                    target: v.nodes.slice(0, 3).map(n => n.target.join(' ')) }));
                }""")
                for v in res:
                    bad = v["impact"] in ("serious", "critical")
                    serious += bad
                    print(f"{'!!' if bad else '  '} {device:<7} {name:<22} {v['impact']:<9} {v['id']}: {v['help']} "
                          f"({v['n']}) e.g. {v['target']}")
                pg.close()
            ctx.close()
        br.close()
    print("serious/critical violations:", serious)
    return 1 if serious else 0


if __name__ == "__main__":
    sys.exit(main())
