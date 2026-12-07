#!/usr/bin/env bash
# Serve one exact commit of the app on its own port with an empty workspace, for testing.
#
#   scripts/snapshot-server.sh <commit> <port> <work-dir>
#
# Creates <work-dir>/src as a git worktree at <commit> (reusing this checkout's installed Python and Node
# dependencies), builds the UI there, and serves API + UI on http://127.0.0.1:<port> with all data in
# <work-dir>/data. Nothing in your own workspace (./data) is read or changed. The server stays in the
# foreground; stop it with Ctrl-C or kill. Afterwards remove the worktree with:
#   git worktree remove --force <work-dir>/src
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REF="${1:-HEAD}"; PORT="${2:-8765}"; WORK="${3:?usage: snapshot-server.sh <commit> <port> <work-dir>}"
SRC="$WORK/src"
mkdir -p "$WORK"
if [ -e "$SRC" ]; then git -C "$ROOT" worktree remove --force "$SRC" 2>/dev/null || rm -rf "$SRC"; fi
git -C "$ROOT" worktree prune
git -C "$ROOT" worktree add --detach "$SRC" "$REF" >/dev/null
ln -s "$ROOT/frontend/node_modules" "$SRC/frontend/node_modules"
(cd "$SRC/frontend" && npm run build --silent >/dev/null)
rm -rf "$WORK/data" && mkdir -p "$WORK/data"
echo "Serving $(git -C "$SRC" rev-parse --short HEAD) on http://127.0.0.1:$PORT (data: $WORK/data)"
cd "$SRC/backend"
ORS_DATA_DIR="$WORK/data" exec "$ROOT/backend/.venv/bin/python" -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
