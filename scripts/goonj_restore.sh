#!/usr/bin/env bash
# Restore a Goonj backup made by goonj_backup.sh.
# Usage: scripts/goonj_restore.sh <backup.tar.gz> [target_project_dir]
#   target defaults to this repo. Existing voices/, usage/, lora/ are moved aside
#   (never deleted) as <name>.before-restore-<time>. Stop the server first.
# If the archive has goonj_env (made with --with-keys) it is installed to
# /root/.goonj_env (or $GOONJ_ENV_FILE) with mode 600, unless that file already exists.
set -euo pipefail
ARCHIVE="${1:?usage: goonj_restore.sh <backup.tar.gz> [target_dir]}"
TARGET="${2:-$(cd "$(dirname "$0")/.." && pwd)}"
ENV_FILE="${GOONJ_ENV_FILE:-/root/.goonj_env}"
[ -f "$ARCHIVE" ] || { echo "no such file: $ARCHIVE"; exit 1; }
[ -d "$TARGET" ] || { echo "no such directory: $TARGET"; exit 1; }
if ss -ltn 2>/dev/null | grep -q ':8809 ' && [ "$TARGET" = "$(cd "$(dirname "$0")/.." && pwd)" ]; then
  echo "The API server is running on :8809. Stop it first, then restore."; exit 1
fi
STAGE=$(mktemp -d); trap 'rm -rf "$STAGE"' EXIT
tar -xzf "$ARCHIVE" -C "$STAGE"
STAMP=$(date +%Y%m%d-%H%M%S)
for d in voices usage lora; do
  [ -d "$STAGE/$d" ] || continue
  if [ -e "$TARGET/$d" ]; then
    # keep tracked files (e.g. voices.json from git) out of the way, but never delete anything
    mv "$TARGET/$d" "$TARGET/$d.before-restore-$STAMP"
    echo "moved existing $d -> $d.before-restore-$STAMP"
  fi
  cp -a "$STAGE/$d" "$TARGET/$d"
  echo "restored $d/"
done
if [ -f "$STAGE/goonj_env" ]; then
  if [ -e "$ENV_FILE" ]; then
    echo "keys NOT installed: $ENV_FILE already exists (delete it first if you want the archived one)."
  else
    cp "$STAGE/goonj_env" "$ENV_FILE"; chmod 600 "$ENV_FILE"; echo "installed keys -> $ENV_FILE"
  fi
fi
echo "Done. Start the server again (start_eleven.sh)."
