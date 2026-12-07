#!/usr/bin/env bash
# Check the app's container setup end to end, without touching your own data or compose project:
# start compose.yaml under a throwaway project name (its own volume and port), check it (e2e/container_check.py),
# restart it and recreate it and check that every project and run survived, then remove the throwaway containers
# and volume.
#
#   scripts/compose_check.sh [port]      default port 8790
#   ORS_CHECK_KEEP=1 scripts/compose_check.sh   leave it running afterwards (remove it with the command printed)
#   ORS_E2E_PYTHON=<python with Playwright>     also run the browser run-through against it (default: python3, if it
#                                               has Playwright; otherwise that part is skipped)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${1:-8790}"
PROJECT="ors-check-$(date +%s)"
WORK="$(mktemp -d -t ors-compose.XXXXXX)"
printf 'ORS_LLM_PROVIDER=mock\nORS_SEED_SAMPLES=true\n' > "$WORK/app.env"
export ORS_ENV_FILE="$WORK/app.env" ORS_PUBLISH_ADDRESS=127.0.0.1 ORS_PUBLISH_PORT="$PORT"
export ORS_IMAGE="${ORS_IMAGE:-open-research-studio:check}"
dc() { docker compose -f "$ROOT/compose.yaml" -p "$PROJECT" "$@"; }
RESTORED="$PROJECT-restored"
dr() { docker compose -f "$ROOT/compose.yaml" -p "$RESTORED" "$@"; }
cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then
    echo "== The check failed: the app's log (last 150 lines)"; dc logs --no-color --tail 150 app 2>&1 || true
  fi
  if [ -n "${ORS_CHECK_KEEP:-}" ]; then
    echo "Left running on http://127.0.0.1:$PORT. Remove with: docker compose -f $ROOT/compose.yaml -p $PROJECT down -v"
  else
    dc down -v --remove-orphans >/dev/null 2>&1 || true
  fi
  dr down -v --remove-orphans >/dev/null 2>&1 || true
}
trap cleanup EXIT
check() { ORS_BASE="http://127.0.0.1:$PORT" python3 "$ROOT/e2e/container_check.py" "$@"; }

echo "== Building and starting $PROJECT on port $PORT"
dc up -d --build --wait --wait-timeout 300
# No ORS_PASSWORD is set, so the app generated one on first start (as on a new server); read it as the app's user.
ORS_E2E_PASSWORD="$(dc exec -T -u ors app cat /data/.access-password)"
export ORS_E2E_PASSWORD
check --snapshot "$WORK/ids.json"
E2E_PY="${ORS_E2E_PYTHON:-python3}"  # a Python with Playwright installed
if "$E2E_PY" -c "import playwright" 2>/dev/null; then
  echo "== Browser run-through against the container (fails on any console error, e.g. a blocked resource)"
  ORS_BASE="http://127.0.0.1:$PORT" ORS_SHOTS="$WORK/shots" "$E2E_PY" "$ROOT/e2e/run_through.py"
else
  echo "== Skipped the browser run-through (Python Playwright is not installed)"
fi
echo "== Restarting the container"
dc restart >/dev/null
dc up -d --wait --wait-timeout 120 >/dev/null
check --compare "$WORK/ids.json"
echo "== Removing and recreating the container (the data volume stays)"
dc down >/dev/null
dc up -d --wait --wait-timeout 120 >/dev/null
check --compare "$WORK/ids.json"
echo "== Backing up inside the running container, restoring into a new volume, and serving that"
dc exec -T -u ors app python -m app.backup create /data/backups/compose-check.tar.gz
dc cp app:/data/backups/compose-check.tar.gz "$WORK/backup.tar.gz"
chmod 644 "$WORK/backup.tar.gz"  # readable by the app's user in the container that restores it
ORS_PUBLISH_PORT="$((PORT + 1))" dr run --rm --no-deps -v "$WORK/backup.tar.gz:/restore.tar.gz:ro" app \
  python -m app.backup restore /restore.tar.gz
ORS_PUBLISH_PORT="$((PORT + 1))" dr up -d --wait --wait-timeout 120 >/dev/null
# Sign-in secrets are not in backups: the restored installation generated its own password.
RESTORED_PASSWORD="$(dr exec -T -u ors app cat /data/.access-password)"
ORS_E2E_PASSWORD="$RESTORED_PASSWORD" ORS_BASE="http://127.0.0.1:$((PORT + 1))" \
  python3 "$ROOT/e2e/container_check.py" --compare "$WORK/ids.json"
dr down -v >/dev/null
echo "== Stopping: the app must shut down cleanly"
dc stop >/dev/null
LOG="$(dc logs --no-color app 2>&1)"
if ! printf '%s\n' "$LOG" | tail -n 20 | grep -q "Application shutdown complete"; then
  printf '%s\n' "$LOG" | tail -n 20; echo "FAIL: the app did not shut down cleanly"; exit 1
fi
echo "== Container log: errors"
if printf '%s\n' "$LOG" | grep -E "Traceback|ERROR|FATAL|CRITICAL"; then echo "FAIL: errors in the container log"; exit 1; fi
echo "Compose check passed."
