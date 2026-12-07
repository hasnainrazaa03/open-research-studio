"""FastAPI application entry point."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import REPO_ROOT, settings
from .db import init_db
from .routers import datasets, notes, papers, projects, runs
from .services import plans as _plans  # noqa: F401  (registers run post-processors)
from .services.execution.runner import recover_interrupted_runs

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    recover_interrupted_runs()
    if settings.seed_samples:
        from .samples.seed import seed_in_background

        seed_in_background()
    yield


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins), allow_methods=["*"],
                   allow_headers=["*"])
app.include_router(projects.router)
app.include_router(papers.router)
app.include_router(datasets.router)
app.include_router(runs.router)
app.include_router(notes.router)


@app.post("/api/samples")
def restore_samples() -> dict:
    from .samples.seed import seed_samples

    return {"created": seed_samples(only_missing=True)}


@app.exception_handler(HTTPException)
async def http_error(_request: Request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content={"error": detail})


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, exc: RequestValidationError):
    # Readable validation errors: which field, what was wrong (not a raw pydantic dump).
    parts = []
    for e in exc.errors()[:5]:
        field = " → ".join(str(x) for x in e.get("loc", []) if x not in {"body", "query", "path"})
        parts.append(f"{field}: {e.get('msg', 'invalid')}" if field else str(e.get("msg", "invalid")))
    return JSONResponse(status_code=422, content={"error": {
        "message": "Some of the information sent was not valid (" + "; ".join(parts) + ").",
        "hint": "Reload the page and try again. If it keeps happening, the page may be out of date with the server."}})


@app.exception_handler(Exception)
async def unhandled(_request: Request, exc: Exception):  # pragma: no cover - safety net
    logging.getLogger("ors").exception("Unhandled error")
    return JSONResponse(status_code=500, content={"error": {
        "message": "Something went wrong on the server.", "hint": "Try again. Details are in the server log."}})


# Serve the built frontend (single-process mode) when it exists.
DIST = REPO_ROOT / "frontend" / "dist"
if DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found")
        candidate = (DIST / path).resolve()
        if path and candidate.is_file() and DIST.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(DIST / "index.html")
