"""Isolation self-check: run a fixed probe in each sandbox the app is using right now and report what it observed.

Settings & privacy shows the result, so "which isolation is active" is backed by a check, not only a description.
"""
from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ...config import settings
from .runner import run_system_script
from .sandbox import BACKENDS, Limits, in_container, sandbox_status

# Variable names that look like credentials. Only the names are passed to the probe, never the values.
SECRET_NAME = re.compile(r"API_?KEY|SECRET|TOKEN|PASSWORD|ACCESS_KEY|CREDENTIAL", re.I)


def check_isolation() -> dict:
    status = sandbox_status(refresh=True)
    used: dict[str, list[str]] = {}
    for origin in ("system", "template", "uploaded"):
        name = status[origin]["backend"]
        if name:
            used.setdefault(name, []).append(origin)
    secret_names = sorted({"ANTHROPIC_API_KEY", *(k for k in os.environ if SECRET_NAME.search(k))})
    results = []
    for name, origins in used.items():
        backend = BACKENDS[name]
        probe = settings.data_dir / f".isolation-check-{uuid.uuid4().hex[:8]}"
        # In the app's own container there is no one's home folder to protect (HOME is a scratch folder).
        home = None if in_container() else str(Path.home())
        sockets = ["/var/run/docker.sock", str(Path.home() / ".docker" / "run" / "docker.sock")]
        if os.environ.get("DOCKER_HOST", "").startswith("unix://"):
            sockets.append(os.environ["DOCKER_HOST"][len("unix://"):])
        args = {"backend": name, "projects_dir": str(settings.projects_dir), "home": home, "docker_sockets": sockets,
                "write_probe": str(probe), "data_dir": str(settings.data_dir), "secret_names": secret_names}
        out = run_system_script("isolation_probe.py", [], args, timeout_s=30, backend=backend)
        probe.unlink(missing_ok=True)  # if a weak sandbox let the probe write here and it could not delete it
        result = out.get("result") or {}
        results.append({
            "backend": name, "label": backend.info(Limits()).label, "used_for": origins, "ok": bool(out.get("ok")),
            "checks": result.get("checks", []), "limits": result.get("limits", {}), "error": out.get("error"),
        })
    return {"checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "status": status,
            "results": results}
