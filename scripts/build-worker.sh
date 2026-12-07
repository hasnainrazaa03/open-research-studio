#!/usr/bin/env bash
# Build the Docker image that isolated runs use.
#
#   scripts/build-worker.sh              build ors-worker:<tag> (and ors-worker:latest)
#   scripts/build-worker.sh --print-tag  print the image name the app expects, without building
#
# The tag is the first 12 hex digits of SHA-256 over worker/Dockerfile followed by worker/requirements.txt. The app
# computes the same value (sandbox.py: expected_worker_image), so it only uses an image built from the current
# recipe; after an update that changes either file, Settings & privacy asks you to rebuild.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if command -v shasum >/dev/null 2>&1; then SHA="shasum -a 256"; else SHA="sha256sum"; fi
TAG="$(cat "$ROOT/worker/Dockerfile" "$ROOT/worker/requirements.txt" | $SHA | cut -c1-12)"
IMAGE="ors-worker:$TAG"
if [ "${1:-}" = "--print-tag" ]; then echo "$IMAGE"; exit 0; fi
if ! command -v docker >/dev/null 2>&1; then
  echo "Docker is not installed. Install Docker Desktop (or Docker Engine), start it, and run this again." >&2; exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "Docker is installed but not running. Start Docker Desktop, wait until it says it is running, and run this again." >&2; exit 1
fi
docker build -t "$IMAGE" -t ors-worker:latest --label "org.openresearchstudio.worker=$TAG" "$ROOT/worker"
# Images built from earlier recipes are no longer used by this checkout; remove them to free disk space.
OLD="$(docker image ls ors-worker --format '{{.Repository}}:{{.Tag}}' | grep -v -e ":$TAG\$" -e ':latest$' -e ':<none>$' || true)"
if [ -n "$OLD" ]; then docker image rm $OLD >/dev/null && echo "Removed older worker images: $(echo $OLD)"; fi
echo "Built $IMAGE. Runs now use Docker isolation (see Settings & privacy in the app)."
