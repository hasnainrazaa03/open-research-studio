"""Signing in for the checks, when the server is protected by a password (ORS_E2E_PASSWORD; see app/access.py)."""
from __future__ import annotations

import json
import os
import urllib.request

PASSWORD = os.environ.get("ORS_E2E_PASSWORD", "")


def session_cookie(base: str) -> str | None:
    """The session cookie ("name=value"; the name differs per installation) after signing in, or None when no
    password is given."""
    if not PASSWORD:
        return None
    req = urllib.request.Request(base + "/api/auth/login", method="POST", data=json.dumps({"password": PASSWORD}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        for header in r.headers.get_all("Set-Cookie") or []:
            if header.startswith("ors_session"):
                return header.split(";", 1)[0]
    raise RuntimeError("Signing in did not set a session cookie")


def headers(cookie: str | None) -> dict:
    return {"Cookie": cookie} if cookie else {}


def add_to(context, base: str, cookie: str | None) -> None:
    """Give a Playwright browser context the session."""
    if cookie:
        name, value = cookie.split("=", 1)
        context.add_cookies([{"name": name, "value": value, "url": base}])
