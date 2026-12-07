"""Application settings, read from environment variables (and an optional .env file).

Nothing in this module is ever sent to the browser except the fields exposed by
``public_settings()``. API keys stay server-side.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines, never overrides real environment."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(REPO_ROOT / ".env")


def _bool(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    app_name: str = field(default_factory=lambda: os.environ.get("ORS_APP_NAME", "Open Research Studio"))
    data_dir: Path = field(
        default_factory=lambda: Path(os.environ.get("ORS_DATA_DIR", str(REPO_ROOT / "data"))).resolve()
    )
    max_upload_mb: int = field(default_factory=lambda: _int("ORS_MAX_UPLOAD_MB", 50))
    max_columns: int = field(default_factory=lambda: _int("ORS_MAX_COLUMNS", 300))
    max_rows: int = field(default_factory=lambda: _int("ORS_MAX_ROWS", 1_000_000))
    max_pdf_pages: int = field(default_factory=lambda: _int("ORS_MAX_PDF_PAGES", 80))

    # Language model provider: "mock" (offline, deterministic) or "anthropic".
    llm_provider: str = field(default_factory=lambda: os.environ.get("ORS_LLM_PROVIDER", "mock").lower())
    anthropic_model: str = field(default_factory=lambda: os.environ.get("ORS_ANTHROPIC_MODEL", "claude-opus-5-5"))
    anthropic_effort: str = field(default_factory=lambda: os.environ.get("ORS_ANTHROPIC_EFFORT", "medium"))
    # Server-side refusal fallback ("default" or "off").
    anthropic_fallbacks: str = field(default_factory=lambda: os.environ.get("ORS_ANTHROPIC_FALLBACKS", "default"))

    # Execution sandbox: auto | docker | macos | process | demo
    sandbox: str = field(default_factory=lambda: os.environ.get("ORS_SANDBOX", "auto").lower())
    # Empty means the image built from this version's worker/ recipe (make worker-image), which the app checks for.
    docker_image: str = field(default_factory=lambda: os.environ.get("ORS_DOCKER_IMAGE", "").strip())
    # Build the worker image automatically when it is missing (on in the app's container image).
    worker_autobuild: bool = field(default_factory=lambda: _bool("ORS_WORKER_AUTOBUILD", False))
    # The data folder's path on the Docker host, when the app runs in a container and cannot find it by itself.
    host_data_dir: str = field(default_factory=lambda: os.environ.get("ORS_HOST_DATA_DIR", "").strip())
    run_timeout_s: int = field(default_factory=lambda: _int("ORS_RUN_TIMEOUT_S", 180))
    run_memory_mb: int = field(default_factory=lambda: _int("ORS_RUN_MEMORY_MB", 2048))
    run_cpu_s: int = field(default_factory=lambda: _int("ORS_RUN_CPU_S", 240))
    max_parallel_runs: int = field(default_factory=lambda: _int("ORS_MAX_PARALLEL_RUNS", 2))

    seed_samples: bool = field(default_factory=lambda: _bool("ORS_SEED_SAMPLES", True))

    # Serving (python -m app.serve, used by the container image and make run).
    host: str = field(default_factory=lambda: os.environ.get("ORS_HOST", "127.0.0.1").strip())
    port: int = field(default_factory=lambda: _int("ORS_PORT", 8000))
    # Reverse proxies whose X-Forwarded-For / X-Forwarded-Proto headers are believed (comma-separated IPs or CIDRs).
    trusted_proxies: str = field(default_factory=lambda: os.environ.get("ORS_TRUSTED_PROXIES", "127.0.0.1,::1").strip())

    # Access protection (app/access.py, README → "Access protection").
    password: str = field(default_factory=lambda: os.environ.get("ORS_PASSWORD", ""))
    password_file: str = field(default_factory=lambda: os.environ.get("ORS_PASSWORD_FILE", "").strip())
    # Header in which a trusted reverse proxy names the signed-in person (e.g. X-Forwarded-User, Remote-User).
    auth_proxy_header: str = field(default_factory=lambda: os.environ.get("ORS_AUTH_PROXY_HEADER", "").strip())
    secret_key: str = field(default_factory=lambda: os.environ.get("ORS_SECRET_KEY", ""))
    session_days: int = field(default_factory=lambda: _int("ORS_SESSION_DAYS", 14))
    # Extra host names the app answers to when it needs no password (it always answers to localhost / 127.0.0.1).
    allowed_hosts: tuple[str, ...] = field(default_factory=lambda: tuple(
        h.strip().lower() for h in os.environ.get("ORS_ALLOWED_HOSTS", "").split(",") if h.strip()))

    # Logs: "text" (readable, the default) or "json" (one object per line; the container image sets this).
    log_format: str = field(default_factory=lambda: os.environ.get("ORS_LOG_FORMAT", "text").strip().lower())
    # Readiness fails, and Settings warns, when the data folder's disk has less free space than this.
    min_free_mb: int = field(default_factory=lambda: _int("ORS_MIN_FREE_MB", 500))

    # Language-model call limits (0 = no limit). Beyond them the offline assistant answers, and says why.
    llm_max_per_minute: int = field(default_factory=lambda: _int("ORS_LLM_MAX_PER_MINUTE", 20))
    llm_max_per_person_minute: int = field(default_factory=lambda: _int("ORS_LLM_MAX_PER_PERSON_MINUTE", 10))
    llm_max_per_day: int = field(default_factory=lambda: _int("ORS_LLM_MAX_PER_DAY", 500))
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            o.strip()
            for o in os.environ.get("ORS_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
            if o.strip()
        )
    )

    @property
    def db_path(self) -> Path:
        return self.data_dir / "studio.db"

    @property
    def projects_dir(self) -> Path:
        return self.data_dir / "projects"

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


settings = Settings()


def ensure_dirs() -> None:
    for d in (settings.data_dir, settings.projects_dir, settings.jobs_dir):
        d.mkdir(parents=True, exist_ok=True)
