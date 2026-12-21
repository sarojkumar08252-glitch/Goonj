#!/usr/bin/env bash
# Creates the virtualenv for the fast generation engine (Nano-vLLM-VoxCPM).
# It needs torch >= 2.7, so it cannot share the main .venv (torch 2.6). eleven_server.py starts it
# automatically when the interpreter below exists; otherwise Goonj just uses the built-in model.
#
#   scripts/setup_nano.sh            # creates /root/nanovllm_trial/.venv
#   GOONJ_NANO_VENV=/opt/nano scripts/setup_nano.sh   (then start the server with GOONJ_NANO_PY=/opt/nano/bin/python)
#
# Needs an NVIDIA GPU + driver for CUDA 12.x, Python 3.10-3.12, and internet access.
set -euo pipefail
VENV="${GOONJ_NANO_VENV:-/root/nanovllm_trial/.venv}"
PY="${PYTHON:-python3}"
FA_WHEEL="https://github.com/Dao-AILab/flash-attention/releases/download/v2.8.3.post2/flash_attn-2.8.3.post2%2Bcu12torch2.7cxx11abiTRUE-cp312-cp312-linux_x86_64.whl"

"$PY" -m venv "$VENV"
"$VENV/bin/pip" install -q -U pip
"$VENV/bin/pip" install torch==2.7.1 torchaudio==2.7.1 --index-url https://download.pytorch.org/whl/cu126
# flash-attn has no pip wheel; use the prebuilt one (Python 3.12 / torch 2.7 / CUDA 12). Other Python versions: pick the matching wheel
# from https://github.com/Dao-AILab/flash-attention/releases
"$VENV/bin/pip" install "$FA_WHEEL"
"$VENV/bin/pip" install nano-vllm-voxcpm fastapi uvicorn python-multipart
"$VENV/bin/python" -c "import flash_attn, nanovllm_voxcpm, torch; print('ok: torch', torch.__version__)"
echo "Done. Interpreter: $VENV/bin/python  (restart Goonj; /health shows fast_engine.ready=true after ~30 s)"
