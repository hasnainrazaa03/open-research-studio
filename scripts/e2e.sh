#!/usr/bin/env bash
# Browser run-through of both workflows, then the accessibility check, against an isolated snapshot of a commit
# (default: HEAD), served with production settings.
# Needs Python Playwright (pip install playwright) and Google Chrome.
#
#   scripts/e2e.sh [commit] [port]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REF="${1:-HEAD}"; PORT="${2:-8765}"
WORK="$(mktemp -d -t ors-e2e)"
"$ROOT/scripts/snapshot-server.sh" "$REF" "$PORT" "$WORK" > "$WORK/server.log" 2>&1 &
SERVER=$!
cleanup() { kill "$SERVER" 2>/dev/null || true; wait "$SERVER" 2>/dev/null || true
            git -C "$ROOT" worktree remove --force "$WORK/src" 2>/dev/null || true; }
trap cleanup EXIT
for _ in $(seq 1 120); do
  curl -sf "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1 && break
  kill -0 "$SERVER" 2>/dev/null || { cat "$WORK/server.log"; exit 1; }
  sleep 1
done
ORS_BASE="http://127.0.0.1:$PORT" ORS_SHOTS="$WORK/shots" python3 "$ROOT/e2e/run_through.py"
echo "Screenshots: $WORK/shots"
ORS_BASE="http://127.0.0.1:$PORT" python3 "$ROOT/e2e/a11y_check.py"
