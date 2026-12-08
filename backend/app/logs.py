"""Server logs: one JSON object per line (ORS_LOG_FORMAT=json, the container image's setting) or readable text (the
default when run directly).

The request log has one line per request: method, the route as a template (/api/projects/{project_id}, never the
query string, which can hold search terms), status, duration, response size, the client's address and a request id
(the client's X-Request-ID if it sent a sensible one, else a new one; echoed back in the response). Never bodies,
headers, cookies or file contents. Successful health checks are not logged (they come every few seconds).

Every line is filtered before it is written: the values of the app's secrets (ANTHROPIC_API_KEY, ORS_PASSWORD,
ORS_SECRET_KEY and any variable named like a key, token, secret or password) and anything shaped like an Anthropic key
are replaced by [redacted], so a secret that ends up in an error message does not end up in the log.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import sys
import threading
import time
import uuid
from datetime import datetime, timezone

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .config import settings

SECRET_NAME = re.compile(r"API_?KEY|SECRET|TOKEN|PASSWORD|ACCESS_KEY|CREDENTIAL", re.I)
KEY_SHAPES = [re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}")]
REQUEST_ID = re.compile(r"[A-Za-z0-9._\-]{1,64}")
QUIET_PATHS = {"/api/health/live", "/api/health/ready"}
ID_SEGMENT = re.compile(r"/[0-9a-f]{12}(?=/|$)")


NOT_A_SECRET = re.compile(r"_(FILE|PATH|DIR)$", re.I)  # ORS_PASSWORD_FILE names a file; the file holds the secret


def _secret_values() -> list[str]:
    values = {v for k, v in os.environ.items() if SECRET_NAME.search(k) and not NOT_A_SECRET.search(k) and len(v) >= 6}
    values |= {v for v in (settings.password, settings.secret_key) if v and len(v) >= 6}
    return sorted(values, key=len, reverse=True)


_SECRETS = _secret_values()


def add_secret(value: str) -> None:
    """Mask a secret the app learned after starting (a generated password, one read from a file)."""
    global _SECRETS
    if value and len(value) >= 6 and value not in _SECRETS:
        _SECRETS = sorted([*_SECRETS, value], key=len, reverse=True)


def mask(text: str) -> str:
    for value in _SECRETS:
        if value in text:
            text = text.replace(value, "[redacted]")
    for pattern in KEY_SHAPES:
        text = pattern.sub("[redacted]", text)
    return text


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {"time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
               "level": record.levelname.lower(), "logger": record.name, "message": record.getMessage()}
        out.update(getattr(record, "fields", None) or {})
        if record.exc_info:
            out["exception"] = self.formatException(record.exc_info)
        # Mask the values before JSON escapes them (a secret with a quote or backslash would slip past afterwards).
        out = {k: mask(v) if isinstance(v, str) else v for k, v in out.items()}
        return mask(json.dumps(out, ensure_ascii=False, default=str))


class TextFormatter(logging.Formatter):
    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")

    def format(self, record: logging.LogRecord) -> str:
        fields = getattr(record, "fields", None)
        if fields:  # format a copy: other handlers (and tests) must see the record as it was logged
            record = copy.copy(record)
        if fields and record.name == "ors.request":
            record.msg, record.args = ("%s %s %s %sms %sB %s id=%s" % (
                fields["method"], fields["route"], fields["status"], fields["ms"], fields["bytes"], fields["client"],
                fields["request_id"])), None
        elif fields and fields.get("request_id"):
            record.msg, record.args = f"{record.getMessage()} (request id {fields['request_id']})", None
        return mask(super().format(record))


def setup_logging() -> None:
    """One handler on the root logger for everything (the app, uvicorn, alembic), in the chosen format."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter() if settings.log_format == "json" else TextFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.propagate = True
    logging.getLogger("uvicorn.access").disabled = True  # replaced by the request log below
    logging.captureWarnings(True)  # Python warnings go through the same handler (and masking)

    def _thread_error(args: threading.ExceptHookArgs) -> None:
        logging.getLogger("ors").error("Error in background thread %s", getattr(args.thread, "name", "?"),
                                       exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    threading.excepthook = _thread_error


_log = logging.getLogger("ors.request")


def _route(scope: Scope) -> str:
    route = scope.get("route")
    path = getattr(route, "path", None) or getattr(route, "path_format", None)
    if path:
        return path if path != "/{path:path}" else "/{page}"
    return ID_SEGMENT.sub("/{id}", scope.get("path", ""))[:200]


class RequestLog:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = dict(scope.get("headers") or []).get(b"x-request-id", b"").decode("latin-1")
        rid = incoming if REQUEST_ID.fullmatch(incoming) else uuid.uuid4().hex[:16]
        start = time.perf_counter()
        sent = {"status": 500, "bytes": 0, "started": False}

        async def send_logged(message: Message) -> None:
            if message["type"] == "http.response.start":
                sent["status"], sent["started"] = message["status"], True
                MutableHeaders(scope=message)["X-Request-ID"] = rid
            elif message["type"] == "http.response.body":
                sent["bytes"] += len(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, receive, send_logged)
        except Exception:  # anything the app did not handle: logged once, with the id the person is shown
            logging.getLogger("ors").error("Unhandled error", exc_info=True, extra={"fields": {"request_id": rid}})
            if not sent["started"]:
                body = json.dumps({"error": {"message": "Something went wrong on the server.", "hint": (
                    f"Try again. If it keeps happening, report it with the request id {rid} (the details are in the "
                    "server's log)."), "request_id": rid}}).encode()
                await send_logged({"type": "http.response.start", "status": 500, "headers": [
                    (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
                await send_logged({"type": "http.response.body", "body": body})
        finally:
            status = sent["status"]
            quiet = scope.get("path") in QUIET_PATHS
            if not (quiet and status < 400):
                client = (scope.get("client") or ("", 0))[0]
                level = logging.WARNING if quiet else logging.ERROR if status >= 500 else logging.INFO
                _log.log(level, "request", extra={"fields": {
                    "request_id": rid, "method": scope.get("method"), "route": _route(scope), "status": status,
                    "ms": round((time.perf_counter() - start) * 1000, 1), "bytes": sent["bytes"], "client": client}})
