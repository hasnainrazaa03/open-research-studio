"""HTTP hardening applied to every response. Pure ASGI, so file downloads still stream.

- Pages may load scripts, styles, fonts and images only from this server (a Content-Security-Policy), so text taken
  from an uploaded paper or dataset can never run as script even if it slipped into the page unescaped.
- No page may be framed by another site (clickjacking), and browsers must not guess content types.
- API responses (which carry project data) are never cached; the UI's hashed assets are cached for good.
"""
from __future__ import annotations

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
       "frame-ancestors 'none'")


class SecurityHeaders:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                h = MutableHeaders(scope=message)
                h.setdefault("X-Content-Type-Options", "nosniff")
                h.setdefault("X-Frame-Options", "DENY")
                h.setdefault("Referrer-Policy", "same-origin")
                h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
                ctype = h.get("content-type", "")
                if ctype.startswith("text/html"):
                    h.setdefault("Content-Security-Policy", CSP)
                if path.startswith("/assets/"):
                    h["Cache-Control"] = "public, max-age=31536000, immutable"
                elif path.startswith("/api/"):
                    h.setdefault("Cache-Control", "no-store")
                elif ctype.startswith("text/html"):
                    h.setdefault("Cache-Control", "no-cache")
            await send(message)

        await self.app(scope, receive, send_with_headers)
