#!/usr/bin/env bash
# Start the API (with reload) on :8000 and the Vite dev server on :5173. Ctrl-C stops both.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cleanup() { kill 0 2>/dev/null || true; }
trap cleanup EXIT INT TERM
(cd "$ROOT/backend" && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir app --no-proxy-headers) &
(cd "$ROOT/frontend" && npm run dev -- --host 127.0.0.1) &
echo ""
echo "  App:  http://127.0.0.1:5173"
echo "  API:  http://127.0.0.1:8000/openapi.json"
echo ""
wait
