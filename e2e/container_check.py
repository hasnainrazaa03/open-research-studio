"""Checks a running container of the app (scripts/compose_check.sh starts one): it answers, it uses Docker for runs,
the sample runs (including the authors' own code) finished in containers, isolation holds, and pages carry the
hardening headers. Standard library only.

    ORS_BASE=http://127.0.0.1:8790 python3 e2e/container_check.py [--snapshot FILE | --compare FILE]

--snapshot writes the project and run ids it saw; --compare checks they are all still there (after a restart).
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

import signin  # e2e/signin.py

B = os.environ.get("ORS_BASE", "http://127.0.0.1:8790").rstrip("/")
COOKIE: str | None = None


def call(method: str, path: str, body: dict | None = None, timeout: float = 120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(B + path, method=method, data=data,
                                 headers=({"Content-Type": "application/json"} if data else {}) | signin.headers(COOKIE))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, dict(r.headers), r.read()


def get(path: str):
    return json.loads(call("GET", path)[2])


def wait(what: str, check, timeout_s: float, every: float = 3):
    deadline, last = time.monotonic() + timeout_s, None
    while time.monotonic() < deadline:
        try:
            ok, note = check()
        except (urllib.error.URLError, OSError, ValueError) as exc:
            ok, note = False, f"not answering ({exc})"
        if ok:
            print(f"  ok   {what}")
            return
        if note != last:
            print(f"  ...  {what}: {note}")
            last = note
        time.sleep(every)
    sys.exit(f"FAIL {what}: still {last} after {timeout_s:.0f} s")


def main() -> None:
    failures: list[str] = []

    def expect(cond: bool, what: str) -> None:
        print(f"  {'ok  ' if cond else 'FAIL'} {what}")
        if not cond:
            failures.append(what)

    print(f"Container check against {B}")
    wait("server answers", lambda: (call("GET", "/api/health/live")[0] == 200, "starting"), 120, 1)

    # The container listens beyond loopback, so it must require signing in (a password is generated if none is set).
    global COOKIE
    try:
        call("GET", "/api/workspace")
        expect(False, "the API refuses requests that have not signed in")
    except urllib.error.HTTPError as exc:
        expect(exc.code == 401, f"the API refuses requests that have not signed in ({exc.code})")
    try:
        call("POST", "/api/auth/login", {"password": "not-the-password"})
        expect(False, "a wrong password is refused")
    except urllib.error.HTTPError as exc:
        expect(exc.code == 401, f"a wrong password is refused ({exc.code})")
    COOKIE = signin.session_cookie(B)
    expect(COOKIE is not None, "signing in with the password works")
    status = get("/api/auth/status")
    expect(status["mode"] == "password" and status["signed_in"], f"signed in ({status})")
    wait("Docker isolation ready", lambda: (lambda d: (d["available"], f"{d['state']}: {d['reason'][:120]}"))(
        get("/api/health")["sandbox"]["docker"]), 1200, 5)

    def samples_done():
        ws = get("/api/workspace")
        samples = [p for p in ws["projects"] if p.get("is_sample")]
        busy = [r for r in ws["runs"] if r["status"] in {"queued", "running"}]
        return len(samples) == 2 and ws["runs"] and not busy, f"{len(samples)} sample projects, {len(busy)} runs busy"
    wait("sample projects created and their runs finished", samples_done, 600, 3)

    ws = get("/api/workspace")
    runs = ws["runs"]
    expect(all(r["sandbox"].get("name") == "docker" for r in runs if r["status"] != "not_executed"),
           f"every executed run used a Docker container ({sorted({r['sandbox'].get('name') for r in runs})})")
    authors = [r for r in runs if r.get("code_origin") == "uploaded"]
    expect(bool(authors) and all(r["status"] == "succeeded" for r in authors),
           f"the authors' own code ran in a container ({[r['status'] for r in authors]})")
    expect(all(r["status"] in {"succeeded", "failed"} for r in runs if r.get("code_origin") == "template"),
           "analyses and reproductions executed")

    status, _h, body = call("POST", "/api/sandbox/check", {}, timeout=180)
    check = json.loads(body)
    docker = next((x for x in check["results"] if x["backend"] == "docker"), None)
    expect(docker is not None and docker["ok"], "isolation check ran inside a container")
    if docker:
        open_ = [c["key"] for c in docker["checks"] if not c["blocked"]]
        expect(not open_, f"isolation check: everything blocked (not blocked: {open_ or 'none'})")
        expect([x["backend"] for x in check["results"]] == ["docker"], "no other sandbox in use")

    _s, headers, page = call("GET", "/")
    headers = {k.lower(): v for k, v in headers.items()}
    expect(b'<div id="root">' in page, "the web app is served")
    expect("script-src 'self'" in headers.get("content-security-policy", ""), "pages carry a Content-Security-Policy")
    expect("server" not in headers, "no Server header")

    ids = sorted([p["id"] for p in ws["projects"]] + [r["id"] for r in runs])
    if "--snapshot" in sys.argv:
        with open(sys.argv[sys.argv.index("--snapshot") + 1], "w") as f:
            json.dump(ids, f)
    if "--compare" in sys.argv:
        with open(sys.argv[sys.argv.index("--compare") + 1]) as f:
            before = json.load(f)
        missing = sorted(set(before) - set(ids))
        expect(not missing, f"projects and runs kept across the restart ({len(before)} before, missing: {missing or 'none'})")
        one = next(r for r in runs if r["status"] == "succeeded")
        expect(get(f"/api/runs/{one['id']}")["outputs"] != {}, "a run's outputs still open after the restart")

    if failures:
        sys.exit(f"FAIL: {len(failures)} check(s) failed")
    print("PASS")


if __name__ == "__main__":
    main()
