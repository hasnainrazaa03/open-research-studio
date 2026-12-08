"""Who may use the app (README → "Access protection").

One of three modes, chosen from the settings when the server starts:

  local     No password. Only requests made on this computer are answered: the default for `make dev` and
            `make run`, which listen on 127.0.0.1. The Host header must name this computer as well, so a web page
            cannot reach the app by pointing its own domain at 127.0.0.1 (DNS rebinding), and a request that came
            through a reverse proxy is refused, since it may come from anywhere.
  password  A shared password (ORS_PASSWORD, or ORS_PASSWORD_FILE for a secrets file) signs a browser in for
            ORS_SESSION_DAYS days with a signed, HttpOnly, SameSite=Strict cookie. Used automatically whenever the
            server listens on any other address (the container image does): if no password is set, one is generated
            on first start and stored in <data>/.access-password, readable only by the server's user. It is never
            written to the log.
  proxy     A reverse proxy signs people in and names them in the header ORS_AUTH_PROXY_HEADER (for example
            X-Forwarded-User). The header is believed only on requests from ORS_TRUSTED_PROXIES.

In every mode a state-changing request (POST, PUT, PATCH, DELETE) that another website's page started is refused,
judged by the browser's Origin and Sec-Fetch-Site headers, so a page elsewhere cannot create, change or delete
anything here through the browser. X-Forwarded-For and X-Forwarded-Proto are applied only from trusted proxies.
"""
from __future__ import annotations

import contextvars
import hashlib
import hmac
import ipaddress
import logging
import os
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit

from starlette.datastructures import Headers
from starlette.requests import cookie_parser
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from .config import settings

log = logging.getLogger("ors.access")

COOKIE_PREFIX = "ors_session"
# Headers that only a proxy adds: a request carrying any of them did not come straight from a browser on this computer.
PROXY_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip", "x-forwarded-host", "x-forwarded-proto", "via")
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# Answered without signing in: health checks (they reveal nothing), and what signing in needs.
OPEN_PATHS = {"/api/health/live", "/api/health/ready", "/login", "/api/auth/login", "/api/auth/status",
              "/favicon.svg"}
LOOPBACK_NAMES = {"localhost", "127.0.0.1", "::1"}

# Who is making the current request, for per-person limits (language-model calls): "session:…", "user:…" or "ip:…".
current_client: contextvars.ContextVar[str] = contextvars.ContextVar("ors_client", default="")


@dataclass(frozen=True)
class AccessConfig:
    mode: str                        # local | password | proxy
    password_source: str = ""        # env | file | generated
    salt: bytes = b""
    password_key: bytes = b""        # scrypt of the password; the password itself is not kept
    secret: bytes = b""              # signs session cookies
    fingerprint: str = ""            # changes with the password, so changing it signs everyone out
    proxy_header: str = ""
    proxies: tuple = ()
    generated_file: Path | None = None
    # Per installation: browsers keep cookies per host, not per port, so two installations on one machine must not
    # share a cookie name (signing in to one would sign you out of the other).
    cookie_name: str = COOKIE_PREFIX


_config: AccessConfig | None = None
_lock = threading.Lock()


def _networks(spec: str) -> tuple:
    nets = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            nets.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            log.warning("Ignoring an entry of ORS_TRUSTED_PROXIES that is not an address or network: %r", part)
    return tuple(nets)


def _ip(text: str):
    try:
        return ipaddress.ip_address(text.strip().strip("[]"))
    except ValueError:
        return None


def is_loopback(text: str) -> bool:
    ip = _ip(text)
    return bool(ip and (ip.is_loopback or (ip.version == 6 and ip.ipv4_mapped and ip.ipv4_mapped.is_loopback)))


def _private_file(path: Path, make) -> str:
    """Read a small secret file, creating it (readable only by this user) if it does not exist."""
    try:
        return path.read_text().strip()
    except FileNotFoundError:
        value = make()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(value + "\n")
        return value


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode()[:1024], salt=salt, n=2**14, r=8, p=1, dklen=32)


def _build() -> AccessConfig:
    proxies = _networks(settings.trusted_proxies)
    if settings.auth_proxy_header:
        return AccessConfig(mode="proxy", proxy_header=settings.auth_proxy_header.lower(), proxies=proxies)
    password, source, generated = settings.password, "env" if settings.password else "", None
    if not password and settings.password_file:
        try:
            password, source = Path(settings.password_file).read_text().strip(), "file"
        except OSError as exc:
            raise RuntimeError(f"ORS_PASSWORD_FILE ({settings.password_file}) cannot be read: {exc}") from exc
        if not password:
            raise RuntimeError(f"ORS_PASSWORD_FILE ({settings.password_file}) is empty.")
    if not password and not (settings.host in LOOPBACK_NAMES or is_loopback(settings.host)):
        # Listening beyond this computer without a password: generate one rather than serve everyone.
        generated = settings.data_dir / ".access-password"
        password, source = _private_file(generated, lambda: secrets.token_urlsafe(12)), "generated"
        from .services.execution.sandbox import in_container

        how = (f"read it with: docker compose exec -u ors app cat {generated}" if in_container()
               else f"read it from the file {generated}")
        log.warning("Sign-in is required because the server listens on %s. A password was generated (%s). "
                    "Set ORS_PASSWORD to choose your own.", settings.host, how)
    if not password:
        return AccessConfig(mode="local", proxies=proxies)
    from .logs import add_secret

    add_secret(password)  # also when generated or read from a file, it must never reach the log
    secret = (settings.secret_key or _private_file(settings.data_dir / ".secret-key",
                                                   lambda: secrets.token_hex(32))).encode()
    salt = os.urandom(16)
    key = _hash(password, salt)
    fingerprint = hmac.new(secret, hashlib.sha256(password.encode()).digest(), hashlib.sha256).hexdigest()[:16]
    cookie = f"{COOKIE_PREFIX}_{hmac.new(secret, b'cookie-name', hashlib.sha256).hexdigest()[:8]}"
    return AccessConfig(mode="password", password_source=source, salt=salt, password_key=key, secret=secret,
                        fingerprint=fingerprint, proxies=proxies, generated_file=generated, cookie_name=cookie)


def config() -> AccessConfig:
    global _config
    if _config is None:
        with _lock:
            if _config is None:
                _config = _build()
    return _config


def cookie_name() -> str:
    return config().cookie_name


def reset_config() -> None:
    """Re-read the settings (tests)."""
    global _config
    with _lock:
        _config = None


# --- sessions --------------------------------------------------------------------------------------------------------

def check_password(candidate: str) -> bool:
    cfg = config()
    return cfg.mode == "password" and hmac.compare_digest(_hash(candidate or "", cfg.salt), cfg.password_key)


def _mac(cfg: AccessConfig, body: str) -> str:
    return hmac.new(cfg.secret, f"{body}.{cfg.fingerprint}".encode(), hashlib.sha256).hexdigest()


def new_session() -> str:
    cfg = config()
    now = int(time.time())
    body = f"{now}.{now + max(1, settings.session_days) * 86400}.{secrets.token_urlsafe(9)}"
    return f"{body}.{_mac(cfg, body)}"


def session_id(token: str | None) -> str | None:
    """The session's id if the cookie is genuine, unexpired and from the current password; else None."""
    cfg = config()
    if cfg.mode != "password" or not token or len(token) > 300:
        return None
    parts = token.split(".")
    if len(parts) != 4 or not parts[0].isdigit() or not parts[1].isdigit():
        return None
    body = ".".join(parts[:3])
    if not hmac.compare_digest(_mac(cfg, body), parts[3]) or int(parts[1]) < time.time():
        return None
    return parts[2]


def safe_next(target: str | None) -> str:
    """Where to go after signing in: a path on this site only (never another site, never //host)."""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/"
    parts = urlsplit(target)
    if parts.scheme or parts.netloc:
        return "/"
    return target[:2000]


# --- the middleware --------------------------------------------------------------------------------------------------

def _trusted(cfg: AccessConfig, peer: str) -> bool:
    ip = _ip(peer)
    return bool(ip and any(ip in net for net in cfg.proxies))


def _forwarded_client(cfg: AccessConfig, xff: str) -> str | None:
    """The client a trusted proxy names: the right-most address in X-Forwarded-For that is not itself a proxy."""
    for part in reversed([p.strip() for p in xff.split(",") if p.strip()]):
        if not _trusted(cfg, part):
            return part if _ip(part) else None
    return None


def _host_is_local(host_header: str) -> bool:
    host = host_header.strip().lower()
    if host.startswith("["):
        host = host[1:host.find("]")] if "]" in host else host
    elif host.count(":") == 1:
        host = host.split(":", 1)[0]
    return host in LOOPBACK_NAMES or is_loopback(host) or host in settings.allowed_hosts


def _cross_site(headers: Headers, scheme: str, via_proxy: bool) -> bool:
    origin = headers.get("origin")
    if origin is not None:
        if origin == "null":
            return True
        hosts = {headers.get("host", "")}
        if via_proxy and (fwd := headers.get("x-forwarded-host")):  # a proxy that rewrites Host keeps the original here
            hosts.add(fwd.split(",")[0].strip())
        own = {f"{scheme}://{h}".lower() for h in hosts if h}
        return origin.lower().rstrip("/") not in own and origin.rstrip("/") not in settings.cors_origins
    return headers.get("sec-fetch-site") == "cross-site"


def _wants_html(scope: Scope, headers: Headers) -> bool:
    accept = headers.get("accept", "")
    if scope["method"] in {"GET", "HEAD"}:
        return not scope["path"].startswith("/api/") and "text/html" in accept
    # A form the browser submits (the sign-in page) gets a page back, not JSON.
    form = headers.get("content-type", "").split(";")[0].strip() in {"application/x-www-form-urlencoded",
                                                                       "multipart/form-data"}
    return form and "text/html" in accept


def _refusal(scope: Scope, headers: Headers, status: int, message: str, hint: str, code: str) -> Response:
    if _wants_html(scope, headers):
        from .main import _error_page  # the app's readable error page

        return _error_page(status, {"message": message, "hint": hint})
    return JSONResponse(status_code=status, content={"error": {"message": message, "hint": hint, "code": code}})


class AccessControl:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        cfg = config()
        headers = Headers(scope=scope)
        peer = (scope.get("client") or ("", 0))[0]
        client, forwarded = peer, False
        if _trusted(cfg, peer):
            if xff := headers.get("x-forwarded-for"):
                forwarded = True
                client = _forwarded_client(cfg, xff) or peer
                scope["client"] = (client, 0)
            proto = (headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
            if proto in {"http", "https"}:
                scope["scheme"] = proto
        path = scope["path"]
        user = ""
        if cfg.mode == "proxy" and _trusted(cfg, peer):
            user = headers.get(cfg.proxy_header, "").strip()[:200]
            if user:
                scope.setdefault("state", {})["user"] = user

        if scope["method"] not in SAFE_METHODS and _cross_site(headers, scope.get("scheme", "http"), _trusted(cfg, peer)):
            await _refusal(scope, headers, 403, "Refused a change requested by another website.",
                           "Make the change from this app's own pages. If this keeps happening on the app's own pages, "
                           "it is behind a reverse proxy that does not pass the original address: it must keep the "
                           "Host header (or send X-Forwarded-Host) and send X-Forwarded-Proto, and ORS_TRUSTED_PROXIES "
                           "must include it (README → Run it with Docker Compose).", "cross_site")(scope, receive, send)
            return

        if cfg.mode == "local":
            proxied = forwarded or any(h in headers for h in PROXY_HEADERS)
            if not (is_loopback(peer) and not proxied):
                await _refusal(scope, headers, 403, "This app only answers requests made on the computer it runs on.",
                               "To open it from other machines, give it a password (ORS_PASSWORD) or put it behind a "
                               "proxy that signs people in: see README → Access protection.",
                               "local_only")(scope, receive, send)
                return
            if not _host_is_local(headers.get("host", "")):
                await _refusal(scope, headers, 403, "This app answers only to localhost and 127.0.0.1.",
                               "Open it at http://127.0.0.1 or http://localhost. If you reach it under another name on "
                               "this computer, add that name to ORS_ALLOWED_HOSTS.", "host_not_allowed")(
                    scope, receive, send)
                return
            token = current_client.set(f"ip:{client}")
        elif path in OPEN_PATHS:
            token = current_client.set(f"ip:{client}")
        elif cfg.mode == "password":
            sid = session_id(cookie_parser(headers.get("cookie", "")).get(cfg.cookie_name))
            if sid is None:
                if _wants_html(scope, headers):
                    target = path + (f"?{scope['query_string'].decode('latin-1')}" if scope.get("query_string") else "")
                    await RedirectResponse(f"/login?next={quote(target, safe='/')}", status_code=303)(
                        scope, receive, send)
                    return
                await _refusal(scope, headers, 401, "Sign in to use this app.",
                               "Your session has ended, or this browser has not signed in yet.",
                               "auth_required")(scope, receive, send)
                return
            token = current_client.set(f"session:{sid}")
        else:  # proxy
            if not user:
                await _refusal(scope, headers, 401, "Sign in through your organization's sign-in page first.",
                               "This app relies on the proxy in front of it to sign people in, and this request did "
                               "not come through it.", "auth_required")(scope, receive, send)
                return
            token = current_client.set(f"user:{user}")
        try:
            await self.app(scope, receive, send)
        finally:
            current_client.reset(token)
