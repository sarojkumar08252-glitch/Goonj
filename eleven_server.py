"""
ElevenLabs-compatible TTS API for VoxCPM (Goonj).

Point your existing application at this server instead of api.elevenlabs.io:
    base URL : http://<server>:8809
    header   : xi-api-key: <one of GOONJ_API_KEYS>

Implemented (same paths / request / response shape as ElevenLabs):
    POST /v1/text-to-speech/{voice_id}          -> audio bytes
    POST /v1/text-to-speech/{voice_id}/stream   -> audio bytes (chunked)
    POST /v1/voices/add                         -> save a voice once, get a voice_id
    DELETE /v1/voices/{voice_id}                -> remove a saved voice
    GET  /v1/voices, /v1/voices/{voice_id}      -> voice list
    GET  /v1/models                             -> model list
    GET  /health                                -> status + queue depth

Voices live in voices/voices.json (voice_id -> reference audio + settings).
Only register voices you own or have explicit consent to use.

Run:
    GOONJ_API_KEYS=my-secret-key .venv/bin/python eleven_server.py
"""

import asyncio
import json
import logging
import os
import re
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
from typing import Any, Dict, List, Optional

import numpy as np
import uvicorn
from fastapi import FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("goonj.eleven")

ROOT = Path(__file__).parent.resolve()
VOICES_FILE = Path(os.environ.get("GOONJ_VOICES_FILE", ROOT / "voices" / "voices.json"))
MODEL_ID = os.environ.get("GOONJ_MODEL_ID", "openbmb/VoxCPM2")
DEVICE = os.environ.get("GOONJ_DEVICE", "auto")
MAX_QUEUE = int(os.environ.get("GOONJ_MAX_QUEUE", "100"))  # waiting + running
MAX_CHARS = int(os.environ.get("GOONJ_MAX_CHARS", "5000"))
# GOONJ_API_KEYS="appA=sk_abc123,appB=sk_def456"  (label=key). A bare key gets an auto label.
# Only the label is ever logged/stored, never the secret itself.
KEY_LABELS: Dict[str, str] = {}
for _item in os.environ.get("GOONJ_API_KEYS", "").split(","):
    _item = _item.strip()
    if not _item:
        continue
    if "=" in _item:
        _label, _key = _item.split("=", 1)
        KEY_LABELS[_key.strip()] = _label.strip()
    else:
        KEY_LABELS[_item] = f"{_item[:4]}...{_item[-2:]}"
API_KEYS = set(KEY_LABELS)
ADMIN_KEY = os.environ.get("GOONJ_ADMIN_KEY", "").strip()
USAGE_DB = Path(os.environ.get("GOONJ_USAGE_DB", ROOT / "usage" / "usage.db"))

# GPU work is serialized: seed handling is process-global, so >1 thread would let
# concurrent requests corrupt each other's seed (= voice drift). Scale by running
# more processes (one per GPU / port) behind a load balancer instead.
_gpu_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gpu")
_state: Dict[str, Any] = {"model": None, "voices": {}, "pending": 0}
STORE_DIR = VOICES_FILE.parent / "store"  # one folder per saved voice: store/<voice_id>/reference.wav
_voices_lock = threading.Lock()
MAX_REF_SECONDS = 30
MAX_UPLOAD_BYTES = 25 * 1024 * 1024


# ----------------------------------------------------------------- helpers
def _err(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"status": code, "message": message})


def load_voices() -> Dict[str, dict]:
    if not VOICES_FILE.exists():
        raise SystemExit(f"Voices file not found: {VOICES_FILE}")
    voices = json.loads(VOICES_FILE.read_text(encoding="utf-8"))
    for vid, v in voices.items():
        ref = v.get("reference_wav")
        if ref:
            p = Path(ref)
            if not p.is_absolute():
                p = ROOT / p
            if not p.exists():
                raise SystemExit(f"Voice '{vid}': reference_wav not found: {p}")
            v["reference_wav"] = str(p)
        v.setdefault("name", vid)
    return voices


def save_voices() -> None:
    """Atomically persist the voice registry (relative paths so the folder is portable)."""
    out = {}
    for vid, v in _state["voices"].items():
        d = dict(v)
        ref = d.get("reference_wav")
        if ref:
            try:
                d["reference_wav"] = str(Path(ref).resolve().relative_to(ROOT))
            except ValueError:
                pass
        out[vid] = d
    tmp = VOICES_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, VOICES_FILE)


def decode_to_mono(data: bytes, sr: int = 48000) -> np.ndarray:
    cmd = ["ffmpeg", "-v", "error", "-i", "pipe:0", "-f", "f32le", "-ar", str(sr), "-ac", "1", "pipe:1"]
    proc = subprocess.run(cmd, input=data, capture_output=True)
    if proc.returncode != 0 or not proc.stdout:
        raise _err(422, "invalid_audio", "Could not decode the uploaded audio file.")
    return np.frombuffer(proc.stdout, dtype=np.float32)


def check_key(xi_api_key: Optional[str], authorization: Optional[str]) -> None:
    key = xi_api_key
    if not key and authorization and authorization.lower().startswith("bearer "):
        key = authorization[7:].strip()
    if not key or key not in API_KEYS:
        raise _err(401, "invalid_api_key", "Invalid or missing xi-api-key.")


_FMT = re.compile(r"^(mp3|pcm|ulaw|wav)_(\d+)(?:_(\d+))?$")
_MIME = {"mp3": "audio/mpeg", "pcm": "audio/pcm", "ulaw": "audio/basic", "wav": "audio/wav"}


def encode_audio(wav: np.ndarray, sr: int, output_format: str) -> tuple[bytes, str]:
    m = _FMT.match(output_format)
    if not m:
        raise _err(422, "invalid_output_format", f"Unsupported output_format '{output_format}'.")
    kind, rate, kbps = m.group(1), int(m.group(2)), m.group(3)
    if kind == "mp3":
        args = ["-f", "mp3", "-ar", str(rate), "-ac", "1", "-b:a", f"{kbps or 128}k"]
    elif kind == "pcm":
        args = ["-f", "s16le", "-ar", str(rate), "-ac", "1"]
    elif kind == "ulaw":
        args = ["-f", "mulaw", "-ar", str(rate), "-ac", "1"]
    else:
        args = ["-f", "wav", "-ar", str(rate), "-ac", "1"]
    cmd = ["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(sr), "-ac", "1", "-i", "pipe:0", *args, "pipe:1"]
    proc = subprocess.run(cmd, input=np.asarray(wav, dtype=np.float32).tobytes(), capture_output=True)
    if proc.returncode != 0:
        raise _err(500, "encode_failed", proc.stderr.decode(errors="ignore")[:300])
    return proc.stdout, _MIME[kind]


def _synthetic_room_tone(n: int, sr: int, rng: np.random.Generator) -> np.ndarray:
    """Soft low-passed pink-ish noise with slow level drift, to mimic a quiet room."""
    white = rng.standard_normal(n).astype(np.float32)
    spec = np.fft.rfft(white)
    freqs = np.fft.rfftfreq(n, d=1.0 / sr)
    shape = 1.0 / np.sqrt(np.maximum(freqs, 20.0))
    shape[freqs > 4000] *= 0.2
    shape[freqs < 40] *= 0.3
    tone = np.fft.irfft(spec * shape, n=n).astype(np.float32)
    t = np.arange(n, dtype=np.float32) / sr
    return tone * (1.0 + 0.15 * np.sin(2 * np.pi * 0.2 * t + rng.uniform(0, 6.28)))


def mix_room_ambience(wav: np.ndarray, sr: int, level_db: float = -30.0) -> np.ndarray:
    """Quiet room tone under the voice; level_db is relative to the voice RMS."""
    wav = np.asarray(wav, dtype=np.float32)
    if len(wav) == 0:
        return wav
    amb = _synthetic_room_tone(len(wav), sr, np.random.default_rng())
    gain = (float(np.sqrt(np.mean(wav**2))) + 1e-8) * (10.0 ** (float(level_db) / 20.0)) / (float(np.sqrt(np.mean(amb**2))) + 1e-8)
    return np.clip(wav + amb * gain, -1.0, 1.0)


def synth(voice: dict, text: str, speed: float, seed: Optional[int], opts: Optional[dict] = None) -> tuple[np.ndarray, int]:
    """Runs on the single GPU thread. `opts` = per-request overrides (control, ambience, cfg, steps)."""
    opts = opts or {}
    model = _state["model"]
    kwargs = dict(
        text=text,
        cfg_value=float(opts.get("cfg_value") or voice.get("cfg_value", 2.0)),
        inference_timesteps=int(opts.get("inference_timesteps") or voice.get("inference_timesteps", 10)),
        normalize=bool(voice.get("normalize", False)),
        denoise=False,
        seed=seed if seed is not None else voice.get("seed", 42),
    )
    ref = voice.get("reference_wav")
    if ref:
        kwargs["reference_wav_path"] = ref
        if voice.get("prompt_text"):
            kwargs["prompt_wav_path"] = ref
            kwargs["prompt_text"] = voice["prompt_text"]
    control = (opts.get("control") or voice.get("control") or "").strip()
    if control and not voice.get("prompt_text"):
        control = re.sub(r"[()（）]", "", control)
        kwargs["text"] = f"({control}){text}"
    wav = np.asarray(model.generate(**kwargs), dtype=np.float32)
    sr = model.tts_model.sample_rate
    if abs(speed - 1.0) > 1e-3:
        import librosa

        wav = librosa.effects.time_stretch(wav, rate=float(speed))
    if opts.get("ambience"):
        wav = mix_room_ambience(wav, sr, float(opts.get("ambience_db", -30.0)))
    return np.clip(wav, -1.0, 1.0), sr


# ----------------------------------------------------------------- script markup
# Plain text behaves exactly as before. "Script mode" switches on only when the text has
#   [pause 0.5]  or  <break time="0.5s" />   -> that much silence
#   a line starting with (style)             -> style applies to that line only
# In script mode every line is generated separately (the model takes one style per run),
# the same seed keeps the voice identical, and silence is placed between the pieces.
_PAUSE_RE = re.compile(r"""\[\s*pause\s+([0-9]*\.?[0-9]+)\s*(ms|s)?\s*\]|<\s*break\s+time\s*=\s*["']([0-9]*\.?[0-9]+)\s*(ms|s)?["']\s*/?>""", re.I)
_STYLE_RE = re.compile(r"^\s*\(([^()]{1,200})\)\s*")
MAX_PAUSE_S = 5.0
MAX_SEGMENTS = 40
LINE_GAP_S = 0.25   # between two lines
BLANK_GAP_S = 0.45  # extra for a blank line (paragraph break)


def is_script(text: str) -> bool:
    return bool(_PAUSE_RE.search(text)) or any(_STYLE_RE.match(l) for l in text.splitlines())


def parse_script(text: str) -> list[tuple]:
    """-> [("say", style|None, text), ("pause", seconds)]"""
    items: list[tuple] = []
    for line in text.split("\n"):
        if not line.strip():
            items.append(("pause", BLANK_GAP_S))
            continue
        style = None
        m = _STYLE_RE.match(line)
        if m:
            style, line = m.group(1).strip(), line[m.end():]
        pos = 0
        for pm in _PAUSE_RE.finditer(line):
            chunk = line[pos:pm.start()].strip()
            if chunk:
                items.append(("say", style, chunk))
            val = float(pm.group(1) or pm.group(3))
            unit = (pm.group(2) or pm.group(4) or "s").lower()
            items.append(("pause", min(MAX_PAUSE_S, val / 1000 if unit == "ms" else val)))
            pos = pm.end()
        tail = line[pos:].strip()
        if tail:
            items.append(("say", style, tail))
        items.append(("pause", LINE_GAP_S))
    # merge neighbouring pauses, drop leading/trailing silence
    merged: list[tuple] = []
    for it in items:
        if it[0] == "pause" and merged and merged[-1][0] == "pause":
            merged[-1] = ("pause", min(MAX_PAUSE_S, merged[-1][1] + it[1]))
        else:
            merged.append(it)
    while merged and merged[0][0] == "pause":
        merged.pop(0)
    while merged and merged[-1][0] == "pause":
        merged.pop()
    return merged


def synth_script(voice: dict, text: str, speed: float, seed: Optional[int], opts: Optional[dict] = None) -> tuple[np.ndarray, int]:
    """Runs on the GPU thread. Falls back to a single synth() call for plain text."""
    if not is_script(text):
        return synth(voice, text, speed, seed, opts)
    opts = dict(opts or {})
    items = parse_script(text)
    if sum(1 for i in items if i[0] == "say") > MAX_SEGMENTS:
        raise ValueError(f"Script has more than {MAX_SEGMENTS} spoken parts.")
    mix_ambience, amb_db = bool(opts.pop("ambience", False)), float(opts.get("ambience_db", -30.0))
    seg_seed = seed if seed is not None else voice.get("seed", 42)
    pieces: list[np.ndarray] = []
    sr = 0
    for it in items:
        if it[0] == "pause":
            if sr:
                pieces.append(np.zeros(int(sr * it[1]), dtype=np.float32))
            continue
        _, style, chunk = it
        seg_opts = dict(opts)
        if style:
            seg_opts["control"] = style
        wav, sr = synth(voice, chunk, speed, seg_seed, seg_opts)
        pieces.append(wav)
    if not sr:
        raise ValueError("Script has nothing to say.")
    out = np.concatenate(pieces)
    if mix_ambience:
        out = mix_room_ambience(out, sr, amb_db)
    return np.clip(out, -1.0, 1.0), sr


# ----------------------------------------------------------------- app
@asynccontextmanager
async def lifespan(_: FastAPI):
    if not API_KEYS:
        raise SystemExit("Set GOONJ_API_KEYS (comma separated) before starting, e.g. GOONJ_API_KEYS=my-secret-key")
    _state["voices"] = load_voices()
    import voxcpm
    from voxcpm.model.utils import resolve_runtime_device

    device = resolve_runtime_device(DEVICE, "cuda")
    log.info("Loading %s on %s ...", MODEL_ID, device)
    _state["model"] = voxcpm.VoxCPM.from_pretrained(MODEL_ID, optimize=device.startswith("cuda"), device=device)
    first = next(iter(_state["voices"].values()))
    t = time.time()
    await asyncio.get_running_loop().run_in_executor(_gpu_pool, synth, first, "Namaste.", 1.0, 1)
    log.info("Warm-up done in %.1fs. Voices: %s", time.time() - t, list(_state["voices"]))
    yield


app = FastAPI(title="Goonj ElevenLabs-compatible TTS", lifespan=lifespan)


@app.exception_handler(HTTPException)
async def _http_err(_: Request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, dict) else {"status": "error", "message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content={"detail": detail})


@app.exception_handler(RequestValidationError)
async def _val_err(_: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"detail": exc.errors()})


class VoiceSettings(BaseModel):
    stability: Optional[float] = None
    similarity_boost: Optional[float] = None
    style: Optional[float] = None
    use_speaker_boost: Optional[bool] = None
    speed: Optional[float] = Field(default=1.0, ge=0.5, le=2.0)
    # Goonj extensions (optional; ElevenLabs clients simply never send them)
    control: Optional[str] = Field(default=None, max_length=300)       # style instruction for this request
    ambience: Optional[bool] = False                                   # quiet room tone under the voice
    ambience_db: Optional[float] = Field(default=-30.0, ge=-45, le=-10)
    cfg_value: Optional[float] = Field(default=None, ge=1.0, le=3.0)
    inference_timesteps: Optional[int] = Field(default=None, ge=1, le=50)


class TTSRequest(BaseModel):
    text: str
    model_id: Optional[str] = None
    language_code: Optional[str] = None
    voice_settings: Optional[VoiceSettings] = None
    seed: Optional[int] = Field(default=None, ge=0, le=4294967295)


async def _run_tts(voice_id: str, body: TTSRequest, output_format: str) -> tuple[bytes, str, str]:
    voice = _state["voices"].get(voice_id)
    if not voice:
        raise _err(404, "voice_not_found", f"Voice '{voice_id}' not found.")
    return await _run_tts_voice(voice, voice_id, body, output_format)


async def _run_tts_voice(voice: dict, voice_id: str, body: TTSRequest, output_format: str) -> tuple[bytes, str, str]:
    text = body.text.strip()
    if not text:
        raise _err(422, "empty_text", "text must not be empty.")
    if len(text) > MAX_CHARS:
        raise _err(422, "text_too_long", f"text exceeds {MAX_CHARS} characters.")
    if not _FMT.match(output_format):
        raise _err(422, "invalid_output_format", f"Unsupported output_format '{output_format}'.")
    if is_script(text):
        parts = sum(1 for i in parse_script(text) if i[0] == "say")
        if parts == 0:
            raise _err(422, "empty_script", "The script has nothing to say.")
        if parts > MAX_SEGMENTS:
            raise _err(422, "script_too_long", f"Script has {parts} spoken parts; the limit is {MAX_SEGMENTS}. Split it into several requests.")
    if _state["pending"] >= MAX_QUEUE:
        raise _err(429, "too_many_concurrent_requests", "Server queue is full, retry shortly.")
    speed = (body.voice_settings.speed if body.voice_settings and body.voice_settings.speed else 1.0)
    rid = uuid.uuid4().hex[:16]
    _state["pending"] += 1
    t0 = time.time()
    try:
        loop = asyncio.get_running_loop()
        vs = body.voice_settings
        opts = (
            {
                "control": vs.control, "ambience": vs.ambience, "ambience_db": vs.ambience_db,
                "cfg_value": vs.cfg_value, "inference_timesteps": vs.inference_timesteps,
            }
            if vs else {}
        )
        wav, sr = await loop.run_in_executor(_gpu_pool, synth_script, voice, text, float(speed), body.seed, opts)
        audio, mime = await asyncio.to_thread(encode_audio, wav, sr, output_format)
    except HTTPException:
        raise
    except Exception as e:  # model errors
        log.exception("generation failed")
        raise _err(500, "generation_failed", str(e)[:300])
    finally:
        _state["pending"] -= 1
    _req_meta[rid] = {"chars": len(text), "audio_sec": len(wav) / sr}
    log.info("req=%s voice=%s chars=%d audio=%.1fs total=%.1fs", rid, voice_id, len(text), len(wav) / sr, time.time() - t0)
    return audio, mime, rid


@app.post("/v1/text-to-speech/{voice_id}")
async def tts(
    voice_id: str,
    body: TTSRequest,
    output_format: str = Query("mp3_44100_128"),
    xi_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
):
    check_key(xi_api_key, authorization)
    audio, mime, rid = await _run_tts(voice_id, body, output_format)
    return Response(audio, media_type=mime, headers={"request-id": rid})


@app.post("/v1/text-to-speech/{voice_id}/stream")
async def tts_stream(
    voice_id: str,
    body: TTSRequest,
    output_format: str = Query("mp3_44100_128"),
    xi_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
):
    check_key(xi_api_key, authorization)
    audio, mime, rid = await _run_tts(voice_id, body, output_format)

    async def chunks():
        for i in range(0, len(audio), 16384):
            yield audio[i : i + 16384]

    return StreamingResponse(chunks(), media_type=mime, headers={"request-id": rid})


# ----------------------------------------------------------------- monitoring
USAGE_DB.parent.mkdir(parents=True, exist_ok=True)
_db = sqlite3.connect(str(USAGE_DB), check_same_thread=False)
_db_lock = threading.Lock()
_db.execute(
    """CREATE TABLE IF NOT EXISTS requests (
        ts REAL, key_label TEXT, method TEXT, endpoint TEXT, voice_id TEXT,
        status INTEGER, chars INTEGER, audio_sec REAL, latency REAL, ip TEXT)"""
)
_db.execute("CREATE INDEX IF NOT EXISTS idx_req_ts ON requests(ts)")
_db.execute("CREATE INDEX IF NOT EXISTS idx_req_key ON requests(key_label, ts)")
_db.commit()
_req_meta: Dict[str, dict] = {}  # request-id -> {chars, audio_sec}, consumed by the middleware


def _extract_key(request: Request) -> Optional[str]:
    k = request.headers.get("xi-api-key")
    if not k:
        a = request.headers.get("authorization", "")
        if a.lower().startswith("bearer "):
            k = a[7:].strip()
    return k


@app.middleware("http")
async def usage_middleware(request: Request, call_next):
    path = request.url.path
    if path == "/health" or path.startswith("/admin"):
        return await call_next(request)
    t0 = time.time()
    key = _extract_key(request)
    label = KEY_LABELS.get(key or "", "unauthenticated")
    status, rid, response = 500, None, None
    try:
        response = await call_next(request)
        status = response.status_code
        rid = response.headers.get("request-id")
        return response
    finally:
        meta = _req_meta.pop(rid, {}) if rid else {}
        route = request.scope.get("route")
        try:
            with _db_lock:
                _db.execute(
                    "INSERT INTO requests VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        t0, label, request.method, getattr(route, "path", path),
                        request.path_params.get("voice_id"), status,
                        meta.get("chars", 0), meta.get("audio_sec", 0.0), time.time() - t0,
                        request.client.host if request.client else None,
                    ),
                )
                _db.commit()
        except Exception:
            log.exception("usage logging failed")


def check_admin(x_admin_key: Optional[str]) -> None:
    if not ADMIN_KEY:
        raise _err(503, "admin_disabled", "Set GOONJ_ADMIN_KEY to enable monitoring endpoints.")
    if x_admin_key != ADMIN_KEY:
        raise _err(401, "invalid_admin_key", "Invalid or missing x-admin-key.")


def _since(window: str) -> float:
    m = re.match(r"^(\d+)([mhd])$", window)
    if window == "all":
        return 0.0
    if not m:
        raise _err(422, "invalid_window", "window must be like 30m, 24h, 7d or all.")
    return time.time() - int(m.group(1)) * {"m": 60, "h": 3600, "d": 86400}[m.group(2)]


@app.get("/admin/usage")
async def admin_usage(window: str = Query("24h"), x_admin_key: Optional[str] = Header(None)):
    """Per-key totals: received / fulfilled / failed, chars, audio seconds, latency."""
    check_admin(x_admin_key)
    since = _since(window)
    with _db_lock:
        rows = _db.execute(
            """SELECT key_label, COUNT(*),
                      SUM(status BETWEEN 200 AND 299),
                      SUM(status=429),
                      SUM(status BETWEEN 400 AND 499 AND status!=429),
                      SUM(status>=500),
                      SUM(chars), SUM(audio_sec), MAX(ts)
               FROM requests WHERE ts>=? AND (endpoint LIKE '/v1/text-to-speech/%' OR endpoint='/v1/voices/preview') GROUP BY key_label""",
            (since,),
        ).fetchall()
        lats = {}
        for lbl, lat in _db.execute(
            "SELECT key_label, latency FROM requests WHERE ts>=? AND status BETWEEN 200 AND 299 AND (endpoint LIKE '/v1/text-to-speech/%' OR endpoint='/v1/voices/preview')",
            (since,),
        ):
            lats.setdefault(lbl, []).append(lat)
    out = []
    for lbl, total, ok, rej, cerr, serr, chars, aud, last in rows:
        l = sorted(lats.get(lbl, []))
        out.append(
            {
                "key": lbl,
                "requests": total,
                "fulfilled": ok or 0,
                "rejected_429": rej or 0,
                "client_errors_4xx": cerr or 0,
                "server_errors_5xx": serr or 0,
                "success_rate": round((ok or 0) / total * 100, 1) if total else None,
                "characters": chars or 0,
                "audio_seconds": round(aud or 0, 1),
                "latency_avg_s": round(sum(l) / len(l), 2) if l else None,
                "latency_p95_s": round(l[int(len(l) * 0.95) - 1 if len(l) > 1 else 0], 2) if l else None,
                "last_request": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(last)),
            }
        )
    out.sort(key=lambda r: -r["requests"])
    return {"window": window, "in_flight_now": _state["pending"], "max_queue": MAX_QUEUE, "keys": out}


@app.get("/admin/usage/timeline")
async def admin_timeline(window: str = Query("24h"), bucket: str = Query("hour"), key: Optional[str] = None,
                         x_admin_key: Optional[str] = Header(None)):
    check_admin(x_admin_key)
    size = {"minute": 60, "hour": 3600, "day": 86400}.get(bucket)
    if not size:
        raise _err(422, "invalid_bucket", "bucket must be minute, hour or day.")
    q = """SELECT CAST(ts/? AS INTEGER)*? AS b, key_label, COUNT(*), SUM(status BETWEEN 200 AND 299)
           FROM requests WHERE ts>=? AND (endpoint LIKE '/v1/text-to-speech/%' OR endpoint='/v1/voices/preview')"""
    args: list = [size, size, _since(window)]
    if key:
        q += " AND key_label=?"
        args.append(key)
    q += " GROUP BY b, key_label ORDER BY b"
    with _db_lock:
        rows = _db.execute(q, args).fetchall()
    return [
        {"time": time.strftime("%Y-%m-%d %H:%M", time.localtime(b)), "key": k, "requests": n, "fulfilled": ok or 0}
        for b, k, n, ok in rows
    ]


@app.get("/admin/recent")
async def admin_recent(limit: int = Query(50, ge=1, le=500), key: Optional[str] = None,
                       x_admin_key: Optional[str] = Header(None)):
    check_admin(x_admin_key)
    q = "SELECT ts,key_label,method,endpoint,voice_id,status,chars,audio_sec,latency,ip FROM requests"
    args: list = []
    if key:
        q += " WHERE key_label=?"
        args.append(key)
    q += " ORDER BY ts DESC LIMIT ?"
    args.append(limit)
    with _db_lock:
        rows = _db.execute(q, args).fetchall()
    cols = ["ts", "key", "method", "endpoint", "voice_id", "status", "chars", "audio_sec", "latency_s", "ip"]
    return [dict(zip(cols, (time.strftime("%H:%M:%S", time.localtime(r[0])), *r[1:]))) for r in rows]


_DASH = """<!doctype html><meta charset=utf-8><title>Goonj usage</title>
<style>body{font:14px system-ui;margin:24px;color:#111}table{border-collapse:collapse;width:100%}th,td{padding:8px 10px;border-bottom:1px solid #eee;text-align:right}
th:first-child,td:first-child{text-align:left}th{background:#fafafa;font-weight:600}.ok{color:#15803d}.bad{color:#b91c1c}select,input,button{padding:6px 10px;border:1px solid #ddd;border-radius:8px}
h1{font-size:18px}.m{color:#666}</style>
<h1>Goonj API usage</h1>
<p><input id=k type=password placeholder="admin key" size=28> <select id=w><option>1h<option selected>24h<option>7d<option>all</select>
<button onclick=load()>Refresh</button> <span class=m id=info></span></p>
<table id=t></table>
<script>
const k=document.getElementById('k');k.value=localStorage.ak||'';
async function load(){localStorage.ak=k.value;
 const r=await fetch('/admin/usage?window='+w.value,{headers:{'x-admin-key':k.value}});const d=await r.json();
 if(!r.ok){info.textContent=JSON.stringify(d.detail);return}
 info.textContent='in flight now: '+d.in_flight_now+' / queue '+d.max_queue;
 t.innerHTML='<tr><th>API key<th>Requests<th>Fulfilled<th>Rejected(429)<th>4xx<th>5xx<th>Success %<th>Chars<th>Audio s<th>Avg s<th>p95 s<th>Last</tr>'+
 d.keys.map(x=>`<tr><td>${x.key}<td>${x.requests}<td class=ok>${x.fulfilled}<td>${x.rejected_429}<td>${x.client_errors_4xx}<td class=${x.server_errors_5xx?'bad':''}>${x.server_errors_5xx}<td>${x.success_rate??'-'}<td>${x.characters}<td>${x.audio_seconds}<td>${x.latency_avg_s??'-'}<td>${x.latency_p95_s??'-'}<td>${x.last_request}</tr>`).join('')}
setInterval(()=>k.value&&load(),10000);if(k.value)load();
</script>"""


@app.get("/admin/dashboard", response_class=HTMLResponse)
async def admin_dashboard():
    return _DASH  # page itself holds no data; it calls /admin/usage with your admin key


async def _read_reference(files: List[UploadFile]) -> np.ndarray:
    """Decode + validate uploaded reference audio (mono 48 kHz, capped length). Empty array if no files."""
    parts = []
    for f in files:
        data = await f.read()
        if len(data) > MAX_UPLOAD_BYTES:
            raise _err(422, "file_too_large", f"Each file must be under {MAX_UPLOAD_BYTES // 1024 // 1024} MB.")
        parts.append(await asyncio.to_thread(decode_to_mono, data))
    if not parts:
        return np.zeros(0, dtype=np.float32)
    wav = np.concatenate(parts)[: 48000 * MAX_REF_SECONDS]
    if len(wav) < 48000 * 2:
        raise _err(422, "audio_too_short", "Provide at least ~3 seconds of clean speech.")
    return wav


@app.post("/v1/voices/preview")
async def preview_voice(
    text: str = Form(...),
    files: Optional[List[UploadFile]] = File(None),
    control: Optional[str] = Form(None),
    prompt_text: Optional[str] = Form(None),
    seed: Optional[int] = Form(None),
    speed: float = Form(1.0),
    ambience: bool = Form(False),
    ambience_db: float = Form(-30.0),
    output_format: str = Query("mp3_44100_128"),
    xi_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
):
    """Try a voice WITHOUT saving it: the recording lives in a temp folder for this request only."""
    check_key(xi_api_key, authorization)
    files = [f for f in (files or []) if f.filename]
    if not files and not (control or "").strip():
        raise _err(422, "missing_input", "Upload audio file(s) to clone a voice, or give a 'control' description to design one.")
    wav = await _read_reference(files)
    body = TTSRequest(
        text=text, seed=seed if seed is not None else 42,
        voice_settings=VoiceSettings(speed=speed, ambience=ambience, ambience_db=ambience_db),
    )
    with tempfile.TemporaryDirectory(prefix="goonj_preview_") as tmp:  # deleted even on errors
        voice = {"reference_wav": None, "prompt_text": "", "control": (control or "").strip(), "seed": body.seed}
        if len(wav):
            import soundfile as sf

            ref = Path(tmp) / "reference.wav"
            sf.write(str(ref), wav, 48000, subtype="PCM_16")
            voice.update(reference_wav=str(ref), prompt_text=(prompt_text or "").strip())
        audio, mime, rid = await _run_tts_voice(voice, "preview", body, output_format)
    return Response(audio, media_type=mime, headers={"request-id": rid})


@app.post("/v1/voices/add")
async def add_voice(
    name: str = Form(...),
    files: Optional[List[UploadFile]] = File(None),  # omit for a "design" voice (description only)
    description: Optional[str] = Form(None),
    labels: Optional[str] = Form(None),
    prompt_text: Optional[str] = Form(None),  # extension: exact transcript of the sample -> best cloning
    control: Optional[str] = Form(None),      # extension: default style instruction
    seed: Optional[int] = Form(None),
    xi_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
):
    check_key(xi_api_key, authorization)
    if not name.strip():
        raise _err(422, "invalid_name", "name must not be empty.")
    files = [f for f in (files or []) if f.filename]
    if not files and not (control or "").strip():
        raise _err(422, "missing_input", "Upload audio file(s) to clone a voice, or give a 'control' description to design one.")
    wav = await _read_reference(files)
    parts = [wav] if len(wav) else []
    try:
        lab = json.loads(labels) if labels else {}
    except json.JSONDecodeError:
        lab = {}
    vid = uuid.uuid4().hex[:20]
    vdir = STORE_DIR / vid
    vdir.mkdir(parents=True, exist_ok=True)
    ref = vdir / "reference.wav"
    if parts:
        import soundfile as sf

        sf.write(str(ref), wav, 48000, subtype="PCM_16")
    entry = {
        "name": name.strip(),
        "description": description,
        "labels": lab,
        "reference_wav": str(ref) if parts else None,
        "prompt_text": (prompt_text or "").strip() if parts else "",
        "control": (control or "").strip(),
        "seed": seed if seed is not None else 42,
        "cfg_value": 2.0,
        "inference_timesteps": 10,
        "created": int(time.time()),
    }
    with _voices_lock:
        _state["voices"][vid] = entry
        save_voices()
    log.info("saved %s voice %s (%s), %.1fs reference", "clone" if parts else "design", vid, entry["name"], len(wav) / 48000)
    return {"voice_id": vid, "requires_verification": False}


@app.delete("/v1/voices/{voice_id}")
async def delete_voice(voice_id: str, xi_api_key: Optional[str] = Header(None), authorization: Optional[str] = Header(None)):
    check_key(xi_api_key, authorization)
    with _voices_lock:
        v = _state["voices"].pop(voice_id, None)
        if v is None:
            raise _err(404, "voice_not_found", f"Voice '{voice_id}' not found.")
        save_voices()
    vdir = (STORE_DIR / voice_id).resolve()
    if vdir.parent == STORE_DIR.resolve() and vdir.exists():
        shutil.rmtree(vdir, ignore_errors=True)
    return {"status": "ok"}


def _voice_json(vid: str, v: dict) -> dict:
    return {
        "voice_id": vid,
        "name": v.get("name", vid),
        "category": "cloned" if v.get("created") else "premade",
        "description": v.get("description"),
        "labels": v.get("labels", {}),
        "type": "clone" if v.get("reference_wav") else "design",
        "control": v.get("control") or "",
        "has_transcript": bool(v.get("prompt_text")),
        "seed": v.get("seed"),
    }


@app.get("/v1/voices")
async def list_voices(xi_api_key: Optional[str] = Header(None), authorization: Optional[str] = Header(None)):
    check_key(xi_api_key, authorization)
    return {"voices": [_voice_json(k, v) for k, v in _state["voices"].items()]}


@app.get("/v1/voices/{voice_id}")
async def get_voice(voice_id: str, xi_api_key: Optional[str] = Header(None), authorization: Optional[str] = Header(None)):
    check_key(xi_api_key, authorization)
    v = _state["voices"].get(voice_id)
    if not v:
        raise _err(404, "voice_not_found", f"Voice '{voice_id}' not found.")
    return _voice_json(voice_id, v)


@app.get("/v1/models")
async def list_models(xi_api_key: Optional[str] = Header(None), authorization: Optional[str] = Header(None)):
    check_key(xi_api_key, authorization)
    return [{"model_id": "goonj_voxcpm2", "name": "Goonj VoxCPM2", "can_do_text_to_speech": True}]


@app.get("/health")
async def health():
    return {"status": "ok", "model_loaded": _state["model"] is not None, "pending": _state["pending"], "max_queue": MAX_QUEUE}


if __name__ == "__main__":
    uvicorn.run(
        app,
        host=os.environ.get("GOONJ_HOST", "0.0.0.0"),
        port=int(os.environ.get("GOONJ_PORT", "8809")),
        log_level="info",
        timeout_keep_alive=120,
    )
