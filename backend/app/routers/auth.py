"""Signing in and out (password mode), and what the access settings are (app/access.py)."""
from __future__ import annotations

import html
import json
import threading
import time
from urllib.parse import parse_qs, quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.requests import cookie_parser

from .. import access
from ..config import settings
from ..ratelimit import SlidingWindow

router = APIRouter()

# Guessing is limited two ways. Per address: 5 attempts that failed (or are being checked) per 15 minutes, then even
# the right password is refused for a while. In all: passwords are checked one at a time, and after 30 wrong ones in
# 15 minutes each check first waits 2 seconds. That slows guessing from many addresses without letting anyone lock
# everyone else out.
FAILED_PER_CLIENT = SlidingWindow(5, 900)
FAILED_IN_ALL = SlidingWindow(30, 900)
THROTTLE_S = 2.0
MAX_BODY = 16 * 1024
_one_at_a_time = threading.Lock()

MESSAGES = {"wrong": "That password is not right.", "ended": "Your session ended. Sign in again to continue."}


def _check(password: str) -> bool:
    """One password check at a time (in a worker thread), slowed down while many wrong ones are coming in."""
    with _one_at_a_time:
        if FAILED_IN_ALL.retry_after("all"):
            time.sleep(THROTTLE_S)
        return access.check_password(password)


def _login_page(next_url: str, error: str = "", status: int = 200, retry_after: int = 0) -> HTMLResponse:
    cfg = access.config()
    name = html.escape(settings.app_name)
    where = ""
    if cfg.password_source == "generated":
        where = ("<details><summary>Where is the password?</summary><p>This server generated it when it first started, "
                 "because none was set. Whoever runs the server can read it with "
                 "<code>docker compose exec -u ors app cat /data/.access-password</code> (or from the file "
                 "<code>.access-password</code> in the app's data folder), or choose one by setting "
                 "<code>ORS_PASSWORD</code>.</p></details>")
    err = f"<p class=err role=alert id=err>{html.escape(error)}</p>" if error else ""
    body = (
        "<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport "
        "content='width=device-width, initial-scale=1'>"
        f"<title>Sign in · {name}</title><link rel=icon href=/favicon.svg><style>"
        "body{font:16px/1.5 system-ui,sans-serif;margin:0;min-height:100vh;display:grid;place-items:center;"
        "background:#f6f7f9;color:#1f2328}main{background:#fff;border:1px solid #d8dee4;border-radius:12px;"
        "padding:2rem;width:min(26rem,calc(100vw - 2.5rem));box-sizing:border-box}h1{font-size:1.35rem;margin:0 0 .25rem}"
        "p{margin:.25rem 0 1rem;color:#57606a}label{display:block;font-weight:600;margin-bottom:.35rem}"
        "input{width:100%;box-sizing:border-box;font:inherit;padding:.6rem .7rem;border:1px solid #8c959f;"
        "border-radius:8px}input:focus{outline:3px solid #0b5cad55;border-color:#0b5cad}"
        "button{margin-top:1rem;width:100%;font:inherit;font-weight:600;padding:.65rem;border:0;border-radius:8px;"
        "background:#0b5cad;color:#fff;cursor:pointer}button:focus-visible{outline:3px solid #0b5cad55;"
        "outline-offset:2px}.err{color:#b42318;font-weight:600;margin:.75rem 0 0}details{margin-top:1.25rem;"
        "font-size:.9rem;color:#57606a}code{font-size:.85em;background:#f0f2f4;padding:.05rem .3rem;border-radius:4px;"
        "overflow-wrap:anywhere}</style></head><body><main>"
        f"<h1>Sign in to {name}</h1><p>This installation is protected by a password.</p>"
        "<form method=post action=/api/auth/login>"
        f"<input type=hidden name=next value='{html.escape(next_url, quote=True)}'>"
        "<label for=password>Password</label>"
        "<input id=password name=password type=password autocomplete=current-password required autofocus "
        + ("aria-invalid=true aria-describedby=err " if error else "") + ">"
        f"{err}<button type=submit>Sign in</button></form>{where}</main></body></html>")
    headers = {"Retry-After": str(retry_after)} if retry_after else None
    return HTMLResponse(body, status_code=status, headers=headers)


@router.get("/login", include_in_schema=False)
def login_page(request: Request, next: str = "/", error: str = "", wait: int = 0) -> Response:  # noqa: A002
    target = access.safe_next(next)
    if access.config().mode != "password" or access.session_id(request.cookies.get(access.cookie_name())):
        return RedirectResponse(target, status_code=303)
    if error == "locked":
        return _login_page(target, _locked_message(wait))
    return _login_page(target, MESSAGES.get(error, ""))


def _locked_message(wait: int) -> str:
    minutes = max(1, round(max(wait, 1) / 60))
    return f"Too many wrong passwords. Try again in about {minutes} minute{'s' if minutes != 1 else ''}."


async def _read_small_body(request: Request) -> bytes | None:
    """The request body, or None if it is larger than a sign-in could need (read no further than that)."""
    if int(request.headers.get("content-length") or 0) > MAX_BODY:
        return None
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            return None
    return body


@router.post("/api/auth/login", include_in_schema=False)
async def login(request: Request) -> Response:
    ctype = request.headers.get("content-type", "").split(";")[0].strip()
    is_form = ctype != "application/json"
    raw = await _read_small_body(request)
    if raw is None:
        return JSONResponse({"error": {"message": "That request is too large to be a sign-in.", "hint": "",
                                       "code": "too_large"}}, status_code=413)
    if is_form:
        fields = parse_qs(raw.decode("utf-8", errors="replace"), keep_blank_values=True)
        password, target = (fields.get("password") or [""])[0], access.safe_next((fields.get("next") or ["/"])[0])
    else:
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = {}
        body = body if isinstance(body, dict) else {}
        password, target = str(body.get("password") or ""), "/"
    if access.config().mode != "password":
        return JSONResponse({"error": {"message": "This installation does not use a password.", "hint": "",
                                       "code": "no_password"}}, status_code=400)
    client = request.client.host if request.client else "unknown"
    back = f"/login?next={quote(target, safe='/')}"  # wrong or locked: back to the page (no resubmission on Back)
    # Check and reserve in one step (no await in between), so parallel guesses cannot all slip past the limit.
    if wait := FAILED_PER_CLIENT.take(client):
        if is_form:
            return RedirectResponse(f"{back}&error=locked&wait={wait}", status_code=303)
        return JSONResponse({"error": {"message": _locked_message(wait), "hint": "", "code": "too_many_attempts"}},
                            status_code=429, headers={"Retry-After": str(wait)})
    ok = await run_in_threadpool(_check, password)
    if not ok:
        FAILED_IN_ALL.hit("all")
        if is_form:
            return RedirectResponse(f"{back}&error=wrong", status_code=303)
        return JSONResponse({"error": {"message": MESSAGES["wrong"], "hint": "", "code": "wrong_password"}},
                            status_code=401)
    FAILED_PER_CLIENT.reset(client)
    response: Response = RedirectResponse(target, status_code=303) if is_form else JSONResponse({"ok": True})
    response.set_cookie(access.cookie_name(), access.new_session(), max_age=max(1, settings.session_days) * 86400,
                        path="/", httponly=True, samesite="strict", secure=request.url.scheme == "https")
    return response


@router.post("/api/auth/logout", include_in_schema=False)
def logout(request: Request) -> Response:
    is_form = "json" not in request.headers.get("content-type", "")
    response: Response = RedirectResponse("/login", status_code=303) if is_form else JSONResponse({"ok": True})
    response.delete_cookie(access.cookie_name(), path="/", httponly=True, samesite="strict",
                           secure=request.url.scheme == "https")
    return response


@router.get("/api/auth/status")
def status(request: Request) -> dict:
    """How this installation is protected, and whether this browser is signed in. Never includes a password."""
    cfg = access.config()
    signed_in = {"local": True, "password": access.session_id(cookie_parser(request.headers.get("cookie", ""))
                                                              .get(access.cookie_name())) is not None,
                 "proxy": bool((request.scope.get("state") or {}).get("user"))}[cfg.mode]
    return {"mode": cfg.mode, "signed_in": signed_in,
            "user": (request.scope.get("state") or {}).get("user") if cfg.mode == "proxy" else None,
            "password_source": cfg.password_source or None,
            "session_days": settings.session_days if cfg.mode == "password" else None}
