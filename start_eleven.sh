#!/usr/bin/env bash
# Starts the ElevenLabs-compatible API. Secrets are read from /root/.goonj_env (not in git).
cd "$(dirname "$0")"
set -a; . /root/.goonj_env; set +a
exec .venv/bin/python eleven_server.py
