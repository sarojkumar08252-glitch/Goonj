"""
Goonj fast-generation engine (Nano-vLLM-VoxCPM) - a small local HTTP service.

eleven_server.py starts this as a child process (in its own virtualenv, because it needs
torch >= 2.7 while the main environment uses torch 2.6) and sends it plain text-to-speech
work. It batches many requests on the GPU at once, so 30 simultaneous requests take
seconds instead of minutes. Binds to 127.0.0.1 only.

Run by hand (normally eleven_server does it):
    /root/nanovllm_trial/.venv/bin/python nano_engine.py
Env: GOONJ_NANO_PORT (8810), GOONJ_NANO_GPU_UTIL (0.38), GOONJ_NANO_MAX_SEQS (32),
     GOONJ_NANO_TIMESTEPS (10), GOONJ_MODEL_ID (openbmb/VoxCPM2)
"""

import asyncio
import os
from collections import OrderedDict
from pathlib import Path
from typing import Optional

import numpy as np
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

MODEL_ID = os.environ.get("GOONJ_MODEL_ID", "openbmb/VoxCPM2")
PORT = int(os.environ.get("GOONJ_NANO_PORT", "8810"))
SAMPLE_RATE = 48000

_S: dict = {"srv": None, "ready": False}
_latents: "OrderedDict[tuple, bytes]" = OrderedDict()  # (path, mtime, size) -> encoded reference
_lat_lock = asyncio.Lock()
app = FastAPI()


class GenReq(BaseModel):
    text: str
    ref_path: Optional[str] = None       # reference recording (voice cloning)
    prompt_text: Optional[str] = None    # transcript of ref_path -> "ultimate" cloning
    seed: Optional[int] = None
    cfg_value: float = 2.0
    temperature: float = 1.0


@app.on_event("startup")
async def _startup():
    from nanovllm_voxcpm import VoxCPM

    _S["srv"] = VoxCPM.from_pretrained(
        MODEL_ID,
        inference_timesteps=int(os.environ.get("GOONJ_NANO_TIMESTEPS", "10")),
        max_num_seqs=int(os.environ.get("GOONJ_NANO_MAX_SEQS", "32")),
        max_num_batched_tokens=8192,
        max_model_len=4096,
        gpu_memory_utilization=float(os.environ.get("GOONJ_NANO_GPU_UTIL", "0.38")),
        devices=[0],
    )
    await _S["srv"].wait_for_ready()
    _S["ready"] = True
    print("nano engine ready", flush=True)


@app.get("/health")
async def health():
    return {"ready": _S["ready"]}


async def _ref_latents(path: str) -> bytes:
    p = Path(path)
    if not p.is_file():
        raise HTTPException(422, f"reference not found: {path}")
    st = p.stat()
    key = (str(p), st.st_mtime_ns, st.st_size)
    async with _lat_lock:
        if key in _latents:
            _latents.move_to_end(key)
            return _latents[key]
    lat = await _S["srv"].encode_latents(p.read_bytes(), (p.suffix.lstrip(".") or "wav").lower())
    async with _lat_lock:
        _latents[key] = lat
        while len(_latents) > 64:
            _latents.popitem(last=False)
    return lat


@app.post("/generate")
async def generate(req: GenReq):
    if not _S["ready"]:
        raise HTTPException(503, "engine not ready")
    kw: dict = {"seed": req.seed, "cfg_value": req.cfg_value, "temperature": req.temperature}
    if req.ref_path:
        lat = await _ref_latents(req.ref_path)
        kw["ref_audio_latents"] = lat
        if (req.prompt_text or "").strip():
            kw["prompt_latents"] = lat
            kw["prompt_text"] = req.prompt_text.strip()
    chunks = []
    try:
        async for w in _S["srv"].generate(target_text=req.text, **kw):
            chunks.append(np.asarray(w, dtype=np.float32))
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)[:300])
    if not chunks:
        raise HTTPException(500, "engine returned no audio")
    pcm = np.concatenate(chunks).astype("<f4")
    return Response(pcm.tobytes(), media_type="application/octet-stream", headers={"X-Sample-Rate": str(SAMPLE_RATE)})


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
