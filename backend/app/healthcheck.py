"""Container health check: ``python -m app.healthcheck`` exits 0 when the server answers its liveness endpoint."""
from __future__ import annotations

import os
import sys
import urllib.request


def main() -> int:
    url = f"http://127.0.0.1:{os.environ.get('ORS_PORT', '8000')}/api/health/live"
    try:
        with urllib.request.urlopen(url, timeout=4) as r:  # noqa: S310 - fixed local URL
            return 0 if r.status == 200 else 1
    except OSError:
        return 1


if __name__ == "__main__":
    sys.exit(main())
