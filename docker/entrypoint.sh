#!/bin/sh
# Entrypoint of the app's container image (see ../Dockerfile and ../compose.yaml).
#
# Started as root only to do two things, then the app runs as the unprivileged user "ors" (uid 10001):
#   1. If the host's Docker socket is mounted, give "ors" the socket's group, so the app can start the disposable
#      run containers. Nothing else is done with root rights.
#   2. Check that the data folder is writable by "ors", and say how to fix it if it is not.
# Started as any other user (for example `user:` in compose.yaml), it runs the command unchanged.
set -eu

DATA="${ORS_DATA_DIR:-/data}"
SOCK=/var/run/docker.sock

if [ "$(id -u)" != "0" ]; then
  exec "$@"
fi

if [ -S "$SOCK" ]; then
  GROUPS_OPT="--groups=$(stat -c %g "$SOCK")"
else
  GROUPS_OPT="--clear-groups"
  echo "ors: no Docker socket at $SOCK: runs cannot use disposable containers, and code supplied with papers is" \
       "not executed. Mount it to enable Docker isolation (compose.yaml does)." >&2
fi

if ! setpriv --reuid=ors --regid=ors --clear-groups sh -c 'test -w "$1"' sh "$DATA" 2>/dev/null; then
  echo "ors: the data folder $DATA is not writable by the app's user (uid 10001). If it is a folder on the host" \
       "(a bind mount), give it to that user first, for example: sudo chown -R 10001:10001 <host folder>" >&2
  exit 1
fi

# --reuid/--regid drop root; the kernel clears all capabilities when the user id changes, and no-new-privileges
# (compose.yaml) stops them from coming back.
exec setpriv --reuid=ors --regid=ors $GROUPS_OPT -- "$@"
