#!/usr/bin/env bash
# Goonj backup: everything that is NOT in git and cannot be rebuilt.
#   voices/   saved voices (recordings + voices.json)
#   usage/    request history (SQLite, copied safely while the server runs)
#   lora/     training data + trained adapters
# Add --with-keys to also include /root/.goonj_env (API + admin keys).
# The archive then holds SECRETS: keep it private, never upload it to GitHub.
#
# Usage: scripts/goonj_backup.sh [--with-keys] [output_dir]     (default output_dir: ./backups)
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$(pwd)
WITH_KEYS=0
OUT="$ROOT/backups"
for a in "$@"; do
  case "$a" in
    --with-keys) WITH_KEYS=1 ;;
    *) OUT="$a" ;;
  esac
done
PY="$ROOT/.venv/bin/python"; [ -x "$PY" ] || PY=python3
ENV_FILE="${GOONJ_ENV_FILE:-/root/.goonj_env}"
mkdir -p "$OUT"; chmod 700 "$OUT"
STAMP=$(date +%Y%m%d-%H%M%S)
STAGE=$(mktemp -d); trap 'rm -rf "$STAGE"' EXIT

[ -d voices ] && cp -a voices "$STAGE/voices"
[ -d lora ] && cp -a lora "$STAGE/lora"
if [ -f usage/usage.db ]; then
  mkdir -p "$STAGE/usage"
  "$PY" - <<PYEOF
import sqlite3
src = sqlite3.connect("usage/usage.db"); dst = sqlite3.connect("$STAGE/usage/usage.db")
src.backup(dst); dst.close(); src.close()
PYEOF
fi
if [ "$WITH_KEYS" = 1 ]; then
  if [ -f "$ENV_FILE" ]; then cp "$ENV_FILE" "$STAGE/goonj_env"; else echo "warning: $ENV_FILE not found, keys not included"; WITH_KEYS=0; fi
fi

FILE="$OUT/goonj-backup-$STAMP.tar.gz"
tar -czf "$FILE" -C "$STAGE" .
chmod 600 "$FILE"
echo "Backup written: $FILE ($(du -h "$FILE" | cut -f1))"
[ "$WITH_KEYS" = 1 ] && echo "NOTE: contains your API/admin keys. Keep it private."
tar -tzf "$FILE" | head -20
