"""FastAPI application entry point."""
from __future__ import annotations

import ctypes
import html
import logging
import sys
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import REPO_ROOT, settings
from .db import init_db
from .schema import SchemaError
from .access import AccessControl
from .access import config as access_config
from .routers import auth, datasets, notes, papers, projects, runs
from .services import plans as _plans  # noqa: F401  (registers run post-processors)
from .services.common import recover_interrupted_processing
from .services.execution.runner import recover_interrupted_runs
from .services.execution.sandbox import prepare_docker
from .logs import RequestLog, setup_logging
from .ops import readiness
from .web import SecurityHeaders

setup_logging()


def _not_dumpable() -> None:
    """Linux: make this process non-dumpable, so code running as the same user (a run in the separate-process
    sandbox) cannot read the server's memory or /proc/<pid>/environ, where API keys live."""
    if sys.platform.startswith("linux"):
        try:
            ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE = 4
        except (OSError, AttributeError):  # pragma: no cover
            logging.getLogger("ors").warning("Could not make the server process non-dumpable")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _not_dumpable()
    access_config()  # settle who may use the app (and generate a password if one is needed) before serving
    try:
        init_db()
    except SchemaError as exc:  # a database this version must not use: say why, and do not start
        logging.getLogger("ors").error("The server did not start: %s", exc)
        raise
    recover_interrupted_runs()
    recover_interrupted_processing()
    # In the background: remove containers a previous server process left behind (stopped mid-run), and check
    # Docker (which builds the worker image on a new server, if ORS_WORKER_AUTOBUILD is on).
    threading.Thread(target=prepare_docker, name="ors-docker", daemon=True).start()
    if settings.seed_samples:
        from .samples.seed import seed_in_background

        seed_in_background()
    yield


# No interactive API pages (/docs, /redoc): they load scripts from a CDN, which the Content-Security-Policy blocks and
# which would contact a third party. The schema stays at /openapi.json.
app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins), allow_methods=["*"],
                   allow_headers=["*"])
app.add_middleware(AccessControl)  # who may use the app (app/access.py); runs before everything but the headers
app.add_middleware(SecurityHeaders)
app.add_middleware(RequestLog)  # outermost: every request is logged, refusals included (app/logs.py)
app.include_router(auth.router)
app.include_router(projects.router)
app.include_router(papers.router)
app.include_router(datasets.router)
app.include_router(runs.router)
app.include_router(notes.router)


@app.api_route("/api/health/live", methods=["GET", "HEAD"], include_in_schema=False)
def live() -> dict:
    """Liveness: the server process answers. Used by the container's health check."""
    return {"status": "ok"}


@app.api_route("/api/health/ready", methods=["GET", "HEAD"], include_in_schema=False)
def ready() -> JSONResponse:
    """Readiness: the database answers at the current schema, the data folder is writable, and its disk has room.
    503 with the names of what failed otherwise (no details: it answers without signing in)."""
    ok, checks = readiness()
    return JSONResponse({"status": "ready" if ok else "not_ready", "checks": checks}, status_code=200 if ok else 503)


@app.post("/api/samples")
def restore_samples() -> dict:
    from .samples.seed import seed_samples

    return {"created": seed_samples(only_missing=True)}


def _error_page(status: int, detail: dict) -> HTMLResponse:
    """A readable page for links the browser opens directly (files, exports) when the target is gone."""
    msg = html.escape(str(detail.get("message", "Something went wrong.")))
    hint = html.escape(str(detail.get("hint", "")))
    name = html.escape(settings.app_name)
    body = (f"<!doctype html><html lang=en><head><meta charset=utf-8><title>{msg} · {name}</title>"
            "<meta name=viewport content='width=device-width, initial-scale=1'><style>body{font:16px/1.5 system-ui,"
            "sans-serif;max-width:36rem;margin:12vh auto;padding:0 1.25rem;color:#1f2328}a{color:#0b5cad}"
            "p.h{color:#57606a}</style></head><body>"
            f"<h1 style='font-size:1.4rem'>{msg}</h1>" + (f"<p class=h>{hint}</p>" if hint else "") +
            f"<p><a href='/'>Back to {name}</a></p></body></html>")
    return HTMLResponse(body, status_code=status)


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
    # A file or export link opened in a browser tab gets a page with a way back, not raw JSON.
    accept = request.headers.get("accept", "")
    if request.method == "GET" and "text/html" in accept and "application/json" not in accept:
        return _error_page(exc.status_code, detail)
    return JSONResponse(status_code=exc.status_code, content={"error": detail})


FIELD_NAMES = {"url": "The link", "question": "The question", "title": "The title", "text": "The note",
               "name": "The name", "label": "The label", "description": "The description", "body": "The text"}


def _plain_error(e: dict) -> tuple[str, str]:
    """One validation error as a sentence the user can act on, and what to do about it."""
    loc = [str(x) for x in e.get("loc", []) if x not in {"body", "query", "path"}]
    field = FIELD_NAMES.get(loc[-1] if loc else "", f"'{loc[-1]}'" if loc else "A value")
    ctx = e.get("ctx") or {}
    kind = e.get("type", "")
    if kind == "string_too_long":
        return (f"{field} is too long (at most {ctx.get('max_length')} characters).",
                f"Shorten it to {ctx.get('max_length')} characters and try again.")
    if kind == "string_too_short":
        return f"{field} is empty or too short.", "Fill it in and try again."
    if kind == "missing":
        return f"{field} is missing.", "Fill it in and try again."
    if kind in {"less_than_equal", "greater_than_equal", "less_than", "greater_than"}:
        return f"{field} is out of range ({e.get('msg', '')}).", "Enter a value in the allowed range."
    return (f"{field}: {e.get('msg', 'invalid')}.",
            "Correct it and try again. If it keeps happening, reload the page: it may be out of date with the server.")


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, exc: RequestValidationError):
    # Readable validation errors: which field, what was wrong and what to do (not a raw pydantic dump).
    errs = [_plain_error(e) for e in exc.errors()[:5]]
    return JSONResponse(status_code=422, content={"error": {
        "message": " ".join(m for m, _ in errs) or "Some of the information sent was not valid.",
        "hint": errs[0][1] if errs else "Correct it and try again."}})


@app.exception_handler(Exception)
async def unhandled(_request: Request, exc: Exception):  # pragma: no cover - safety net
    logging.getLogger("ors").exception("Unhandled error")
    return JSONResponse(status_code=500, content={"error": {
        "message": "Something went wrong on the server.", "hint": "Try again. Details are in the server log."}})


# Serve the built frontend (single-process mode) when it exists.
DIST = REPO_ROOT / "frontend" / "dist"
if DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found")
        candidate = (DIST / path).resolve()
        if path and candidate.is_file() and DIST.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(DIST / "index.html")
