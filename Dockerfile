# syntax=docker/dockerfile:1
# Open Research Studio: the web app and its API in one image, with production settings.
#
#   docker compose up -d        (see compose.yaml and README → "Run it on a server")
#
# Runs do not execute in this container: the app starts a separate, disposable container for each one from the
# worker image (worker/Dockerfile), through the host's Docker. On first start the app builds that image itself if it
# is missing. The app runs as the unprivileged user "ors" (uid 10001); docker/entrypoint.sh starts as root only to
# give that user the Docker socket's group.

# 1. The web app's static files.
FROM node:24-slim AS ui
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# 2. Python packages, exactly as pinned in backend/uv.lock (plus the optional Anthropic SDK).
FROM python:3.12-slim AS deps
COPY --from=ghcr.io/astral-sh/uv:0.11.21 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PYTHON=/usr/local/bin/python3.12
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --extra anthropic

# 3. The Docker command-line tool (client only), to start run containers on the host's Docker.
FROM docker:29-cli AS dockercli

# 4. The app.
FROM python:3.12-slim
LABEL org.opencontainers.image.title="Open Research Studio" \
      org.opencontainers.image.description="Understand and reproduce papers, explore datasets: web app and API."
ENV PATH=/app/backend/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    HOME=/tmp DOCKER_CONFIG=/tmp/.docker MPLCONFIGDIR=/tmp \
    ORS_DATA_DIR=/data ORS_HOST=0.0.0.0 ORS_PORT=8000 ORS_WORKER_AUTOBUILD=true ORS_LOG_FORMAT=json
RUN groupadd --system --gid 10001 ors \
 && useradd --system --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin ors \
 && mkdir -p /data && chown ors:ors /data
COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=dockercli /usr/local/libexec/docker/cli-plugins/docker-buildx /usr/local/libexec/docker/cli-plugins/docker-buildx
COPY --from=deps /app/backend/.venv /app/backend/.venv
# The worker image's recipe: the app builds it if missing and checks that the image it uses matches it.
COPY worker/Dockerfile worker/requirements.txt /app/worker/
COPY backend/app /app/backend/app
COPY --from=ui /src/frontend/dist /app/frontend/dist
COPY --chmod=0755 docker/entrypoint.sh /usr/local/bin/ors-entrypoint
WORKDIR /app/backend
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --start-interval=2s --retries=3 CMD ["python", "-m", "app.healthcheck"]
ENTRYPOINT ["ors-entrypoint"]
CMD ["python", "-m", "app.serve"]
