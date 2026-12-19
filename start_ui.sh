#!/usr/bin/env bash
# Goonj UI (dev server). The API key is injected by the proxy, never sent to the browser.
cd "$(dirname "$0")/frontend"
set -a; . /root/.goonj_env; set +a
export GOONJ_UI_API_KEY="${GOONJ_API_KEYS#*=}"   # first key's secret
export PATH=/root/node/bin:$PATH
exec npx vite
