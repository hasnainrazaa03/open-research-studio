"""Production server: ``python -m app.serve`` (used by the container image and ``make run``).

One process, because runs are queued inside it and the database is SQLite; no auto-reload; no Server header.
X-Forwarded-For / X-Forwarded-Proto are applied by the app itself (app/access.py), only from ORS_TRUSTED_PROXIES,
because deciding who may use the app needs to know which proxy a request came through. Address and port come
from ORS_HOST and ORS_PORT (127.0.0.1:8000 unless set; the container image listens on 0.0.0.0, and compose.yaml
publishes it on the host's 127.0.0.1 only).
"""
from __future__ import annotations

import uvicorn

from .config import settings


def main() -> None:
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        workers=1,
        proxy_headers=False,  # applied by app/access.py
        server_header=False,
        timeout_graceful_shutdown=20,
        log_level="info",
        log_config=None,  # app/logs.py sets up logging (JSON in the container) and its own request log
        access_log=False,
    )


if __name__ == "__main__":
    main()
