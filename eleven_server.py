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
import math
import os
import difflib
import re
import unicodedata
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
from translit_hi import frame_name, to_devanagari  # noqa: E402

log = logging.getLogger("goonj.eleven")
# Same lines also go to a file that survives restarts (shown on the Usage page): usage/server.log, 5 MB x 3 files.
LOG_FILE = Path(os.environ.get("GOONJ_LOG_FILE", Path(__file__).resolve().parent / "usage" / "server.log"))
try:
    from logging.handlers import RotatingFileHandler

    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    _fh = RotatingFileHandler(LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
    _fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logging.getLogger().addHandler(_fh)
    logging.getLogger("uvicorn.error").addHandler(_fh)
except Exception:  # noqa: BLE001 - a read-only folder must not stop the server
    pass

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
# Self-service keys: anyone can create their own key (name + email) on the Keys page / POST /account/keys.
# They are stored hashed in usage.db; usage is tracked per key. GOONJ_SIGNUP=0 closes sign-up (admin can still revoke keys).
SIGNUP_ENABLED = os.environ.get("GOONJ_SIGNUP", "1") != "0"
MAX_KEYS_PER_EMAIL = int(os.environ.get("GOONJ_MAX_KEYS_PER_EMAIL", "3"))
SIGNUPS_PER_IP_HOUR = int(os.environ.get("GOONJ_SIGNUPS_PER_IP_HOUR", "5"))
_user_keys: Dict[str, dict] = {}  # sha256(api key) -> {"id","name","email","label"}  (active keys only)
_signup_hits: Dict[str, list] = {}
USAGE_DB = Path(os.environ.get("GOONJ_USAGE_DB", ROOT / "usage" / "usage.db"))

# GPU work is serialized: seed handling is process-global, so >1 thread would let
# concurrent requests corrupt each other's seed (= voice drift). Scale by running
# more processes (one per GPU / port) behind a load balancer instead.
_gpu_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gpu")
_state: Dict[str, Any] = {"model": None, "voices": {}, "pending": 0}
STORE_DIR = VOICES_FILE.parent / "store"  # one folder per saved voice: store/<voice_id>/reference.wav
_voices_lock = threading.Lock()
MAX_REF_SECONDS = 30
LORA_DIR = Path(os.environ.get("GOONJ_LORA_DIR", ROOT / "lora"))  # lora/runs/<run>/{data,checkpoints,train.log}
# One fixed LoRA shape for training AND serving, so any adapter can be hot-swapped onto the loaded model.
LORA_CFG = {"enable_lm": True, "enable_dit": True, "enable_proj": False, "r": 32, "alpha": 32, "dropout": 0.0}
DEFAULT_CFG = float(os.environ.get("GOONJ_DEFAULT_CFG", "1.5"))  # guidance strength when neither the request nor the voice sets one
ASR_MODEL = os.environ.get("GOONJ_ASR_MODEL", "large-v3")
# Fast engine (Nano-vLLM-VoxCPM): runs as a child process in its own virtualenv (needs torch >= 2.7) and batches
# many requests on the GPU at once. If it is missing or fails, requests silently fall back to the model below.
NANO_PY = os.environ.get("GOONJ_NANO_PY", "/root/nanovllm_trial/.venv/bin/python")
NANO_PORT = int(os.environ.get("GOONJ_NANO_PORT", "8810"))
NANO_ENABLED = os.environ.get("GOONJ_NANO", "1") != "0" and Path(NANO_PY).exists()
NANO_LOG = ROOT / "usage" / "nano_engine.log"
_nano_pool = ThreadPoolExecutor(max_workers=64, thread_name_prefix="nano")
_nano: Dict[str, Any] = {"proc": None, "ready": False, "gen": 0}
# While the fast engine is up the built-in model (~9 GB) is not kept in GPU memory: it loads on demand (LoRA voices,
# fallback, denoise) and is dropped again after this many idle seconds (0 = keep it once loaded).
IDLE_UNLOAD_S = float(os.environ.get("GOONJ_IDLE_UNLOAD_S", "600"))
# Long text / long scripts are cut at sentence ends into pieces of about this many characters (0 = off), and the pieces
# are generated in parallel on the fast engine.
CHUNK_CHARS = int(os.environ.get("GOONJ_CHUNK_CHARS", "160"))
CHUNK_GAP_S = 0.12
_chunk_pool = ThreadPoolExecutor(max_workers=64, thread_name_prefix="chunk")
# Finished audio is kept on disk, so the same request (same voice, text, settings) is answered instantly.
CACHE_DIR = Path(os.environ.get("GOONJ_CACHE_DIR", ROOT / "usage" / "cache"))
CACHE_MAX_BYTES = int(float(os.environ.get("GOONJ_CACHE_MB", "512")) * 1024 * 1024)
_inflight: Dict[str, "asyncio.Future"] = {}
_RUN_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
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


def _key_hash(key: str) -> str:
    import hashlib

    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _label_for(key: Optional[str]) -> Optional[str]:
    """Usage label of a valid key (env keys: their label; self-service keys: 'name (id)'), else None."""
    if not key:
        return None
    if key in API_KEYS:
        return KEY_LABELS[key]
    row = _user_keys.get(_key_hash(key))
    return row["label"] if row else None


MAX_VOICES_PER_KEY = int(os.environ.get("GOONJ_MAX_VOICES_PER_KEY", "5"))


def check_key(xi_api_key: Optional[str], authorization: Optional[str]) -> str:
    key = xi_api_key
    if not key and authorization and authorization.lower().startswith("bearer "):
        key = authorization[7:].strip()
    label = _label_for(key)
    if label is None:
        raise _err(401, "invalid_api_key", "Invalid or missing xi-api-key.")
    return label


def _caller(xi_api_key: Optional[str], authorization: Optional[str]) -> dict:
    """Who is calling. Keys from GOONJ_API_KEYS (the UI, your own apps) have full access; self-service keys only see
    the built-in sample voices plus the voices they created themselves, and cannot use LoRA adapters."""
    label = check_key(xi_api_key, authorization)
    key = xi_api_key or (authorization or "")[7:].strip()
    row = _user_keys.get(_key_hash(key))
    return {"label": label, "id": row["id"] if row else None, "full": row is None}


def _can_use(v: dict, caller: dict) -> bool:
    return caller["full"] or not v.get("created") or v.get("owner") == caller["id"]


def _no_lora_for(caller: dict, *adapters: Optional[str]) -> None:
    if not caller["full"] and any(adapters):
        raise _err(403, "lora_not_allowed", "Fine-tuned (LoRA) voices are not available for this API key.")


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


# ----------------------------------------------------------------- result cache (finished, encoded audio on disk)
def _cache_key(voice: dict, text: str, speed: float, seed: Optional[int], opts: dict, fmt: str) -> Optional[str]:
    """Same voice settings + reference audio + text + options -> same key. Room ambience is random per take: never cached."""
    if CACHE_MAX_BYTES <= 0 or opts.get("ambience"):
        return None
    import hashlib

    stats = []
    ref = voice.get("reference_wav")
    if ref:
        try:
            st = os.stat(ref)
            stats.append([ref, st.st_mtime_ns, st.st_size])
        except OSError:
            return None
    lora = opts.get("lora") or voice.get("lora")
    if lora:
        d = adapter_path(lora)
        if d is None:
            return None
        stats.append([lora, max(f.stat().st_mtime_ns for f in d.iterdir() if f.is_file())])
    blob = json.dumps([voice, stats, DEFAULT_CFG, text, round(float(speed), 4), seed, {k: v for k, v in opts.items() if v is not None}, fmt], sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _cache_paths(key: str) -> tuple[Path, Path]:
    d = CACHE_DIR / key[:2]
    return d / f"{key}.bin", d / f"{key}.json"


def _cache_get(key: str) -> Optional[tuple[bytes, str, float]]:
    binp, metap = _cache_paths(key)
    try:
        meta = json.loads(metap.read_text(encoding="utf-8"))
        data = binp.read_bytes()
        os.utime(binp)  # recently used = kept longest
        return data, meta["mime"], float(meta["audio_sec"])
    except Exception:  # noqa: BLE001
        return None


def _cache_put(key: str, audio: bytes, mime: str, audio_sec: float) -> None:
    try:
        binp, metap = _cache_paths(key)
        binp.parent.mkdir(parents=True, exist_ok=True)
        tmp = binp.with_suffix(f".tmp{os.getpid()}{threading.get_ident()}")
        tmp.write_bytes(audio)
        os.replace(tmp, binp)
        metap.write_text(json.dumps({"mime": mime, "audio_sec": audio_sec}), encoding="utf-8")
        _cache_trim()
    except Exception:  # noqa: BLE001
        log.exception("cache write failed")


_cache_lock = threading.Lock()


def _cache_trim() -> None:
    """Keep the cache under its size limit by removing the least recently used entries."""
    if not _cache_lock.acquire(blocking=False):
        return
    try:
        files = [(f.stat().st_mtime, f.stat().st_size, f) for f in CACHE_DIR.glob("*/*.bin")]
        total = sum(sz for _, sz, _ in files)
        if total <= CACHE_MAX_BYTES:
            return
        target = CACHE_MAX_BYTES * 0.85
        for _, sz, f in sorted(files, key=lambda x: x[0]):
            f.unlink(missing_ok=True)
            f.with_suffix(".json").unlink(missing_ok=True)
            total -= sz
            if total <= target:
                break
    finally:
        _cache_lock.release()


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


def _finish_audio(wav: np.ndarray, sr: int, speed: float, opts: dict) -> tuple[np.ndarray, int]:
    if abs(speed - 1.0) > 1e-3:
        import librosa

        wav = librosa.effects.time_stretch(wav, rate=float(speed))
    if opts.get("ambience"):
        wav = mix_room_ambience(wav, sr, float(opts.get("ambience_db", -30.0)))
    return np.clip(wav, -1.0, 1.0), sr


def _prompt_of(voice: dict) -> str:
    """The transcript of the recording, ONLY when the voice was set to use it (and it matched the audio when
    saved). Otherwise cloning runs from the recording alone, which cannot read the transcript out in the output."""
    return (voice.get("prompt_text") or "") if voice.get("use_transcript") else ""


def _norm_text(t: str) -> str:
    import unicodedata

    t = unicodedata.normalize("NFKC", t or "").lower()
    return "".join(ch for ch in t if ch.isalnum())


TRANSCRIPT_MIN_MATCH = float(os.environ.get("GOONJ_TRANSCRIPT_MIN_MATCH", "0.85"))


async def _check_transcript(ref_path: str, transcript: str) -> dict:
    """Listen to the recording and compare it with the transcript the user typed. Returns
    {ok, match (0-1), heard, message}. A transcript that does not match makes the model speak it aloud."""
    import difflib

    try:
        res = await asyncio.get_running_loop().run_in_executor(_gpu_pool, transcribe_path, ref_path, None)
    except Exception as e:  # noqa: BLE001
        log.exception("transcript check failed")
        return {"ok": False, "match": 0.0, "heard": "", "message": f"Could not check the transcript ({str(e)[:80]}), so it was not used."}
    a, b = _norm_text(res["text"]), _norm_text(transcript)
    match = difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() if a and b else 0.0
    ok = match >= TRANSCRIPT_MIN_MATCH
    msg = (f"Transcript matches the recording ({round(match * 100)}%)." if ok else
           f"Transcript matches the recording only {round(match * 100)}% (needs {round(TRANSCRIPT_MIN_MATCH * 100)}%), so it was NOT used - "
           "the voice is cloned from the recording alone. Fix the transcript to the exact spoken words (same script) to use it.")
    return {"ok": ok, "match": round(match, 2), "heard": res["text"], "message": msg}


# ----------------------------------------------------------------- optional quality gate (opt-in per request)
GATE_MIN_MATCH = float(os.environ.get("GOONJ_GATE_MIN_MATCH", "0.92"))
GATE_RETRIES = int(os.environ.get("GOONJ_GATE_RETRIES", "2"))
_asr_lock = threading.Lock()


def _script_of(text: str) -> str:
    dev = sum(1 for c in text if "\u0900" <= c <= "\u097f")
    lat = sum(1 for c in text if c.isascii() and c.isalpha())
    return "hi" if dev > lat else "en"


def _gate_norm(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", t).casefold() if c.isalnum())


def _gate_score(wav: np.ndarray, sr: int, text: str) -> tuple[float, str]:
    """Whisper listens to the audio; returns how closely the heard words match the intended text (0..1)."""
    import librosa

    audio = np.asarray(wav, dtype=np.float32)
    if sr != 16000:
        audio = librosa.resample(audio, orig_sr=sr, target_sr=16000)
    audio = np.concatenate([audio, np.zeros(max(0, 16000 * 3 - len(audio)), dtype=np.float32)])  # very short clips confuse Whisper
    lang = _script_of(text)
    with _asr_lock:
        asr = _get_asr()
        segs, _ = asr.transcribe(audio, language=lang, beam_size=5, condition_on_previous_text=False)
        heard = " ".join(x.text.strip() for x in segs).strip()
    a, b = _gate_norm(heard), _gate_norm(text)
    if not b:
        return 1.0, heard
    if not a:
        return 0.0, heard
    return round(difflib.SequenceMatcher(None, a, b, autojunk=False).ratio(), 3), heard


REPEAT_RETRIES = int(os.environ.get("GOONJ_REPEAT_RETRIES", "2"))


def _synth_nano(voice: dict, text: str, speed: float, seed: Optional[int], opts: dict) -> tuple[np.ndarray, int]:
    """Fast path: batched on the Nano-vLLM engine. Safe to call from many threads at once."""
    spoken_text = text
    spoken_chars = len(text)   # the style prefix below is not spoken: measure the repeat guard on the real text
    control = (opts.get("control") or voice.get("control") or "").strip()
    if control and not _prompt_of(voice):
        text = f"({re.sub(r'[()（）]', '', control)}){text}"
    payload: dict = {
        "text": text,
        "seed": int(seed if seed is not None else voice.get("seed", 42)),
        "cfg_value": float(opts.get("cfg_value") or voice.get("cfg_value", DEFAULT_CFG)),
    }
    if voice.get("reference_wav"):
        payload["ref_path"] = voice["reference_wav"]
        if _prompt_of(voice):
            payload["prompt_text"] = _prompt_of(voice)
    wav, sr = _nano_generate(payload)
    # Repeat guard: when the model loops on a phrase the audio comes out far longer than the text
    # needs (normal Hindi/English ~0.08 s per character). Redo that piece on another seed.
    chars = max(1, spoken_chars)
    limit = max(3.0, chars * 0.08 * 2.2 + 1.0)
    for k in range(1, REPEAT_RETRIES + 1):
        if len(wav) / sr <= limit:
            break
        log.warning("repeat guard: %.1fs audio for %d chars (limit %.1fs) - retry %d on another seed", len(wav) / sr, chars, limit, k)
        payload["seed"] = int(payload["seed"]) + 7919 * k
        w2, sr2 = _nano_generate(payload)
        if len(w2) / sr2 < len(wav) / sr:
            wav, sr = w2, sr2
    if opts.get("quality_gate") and sum(c.isalnum() for c in spoken_text) >= 2:
        wav, sr = _quality_gate(payload, wav, sr, spoken_text, int(opts.get("quality_retries") or GATE_RETRIES))
    return _finish_audio(wav, sr, speed, opts)


def _quality_gate(payload: dict, wav: np.ndarray, sr: int, spoken_text: str, retries: int) -> tuple[np.ndarray, int]:
    """Keep the best of up to 1+retries takes: stop as soon as Whisper hears the intended words."""
    try:
        best = (wav, sr)
        best_score, heard = _gate_score(wav, sr, spoken_text)
        first = best_score
        k = 0
        while best_score < GATE_MIN_MATCH and k < retries:
            k += 1
            payload["seed"] = int(payload["seed"]) + 104729 * k
            w2, sr2 = _nano_generate(payload)
            s2, heard = _gate_score(w2, sr2, spoken_text)
            if s2 > best_score:
                best, best_score = (w2, sr2), s2
        log.info("quality gate: %r heard=%r first=%.2f best=%.2f takes=%d", spoken_text[:40], heard[:40], first, best_score, k + 1)
        return best
    except Exception:  # noqa: BLE001 - the gate must never turn a good request into an error
        log.exception("quality gate failed - using the first take")
        return wav, sr


def synth(voice: dict, text: str, speed: float, seed: Optional[int], opts: Optional[dict] = None) -> tuple[np.ndarray, int]:
    """Fast engine when available, otherwise (or on any engine error) the built-in model on the single GPU thread."""
    opts = opts or {}
    if _nano_usable(voice, opts):
        try:
            return _synth_nano(voice, text, speed, seed, opts)
        except Exception:  # noqa: BLE001
            log.exception("nano engine failed - falling back to the built-in model")
    if threading.current_thread().name.startswith("gpu"):
        return _synth_builtin(voice, text, speed, seed, opts)
    return _gpu_pool.submit(_synth_builtin, voice, text, speed, seed, opts).result()


def _ensure_model() -> None:
    """GPU thread only: the built-in model is loaded the first time something needs it."""
    _state["gpu_used"] = time.time()
    if _state["model"] is None:
        t = time.time()
        _load_model()
        log.info("Built-in model loaded on demand in %.1fs", time.time() - t)
        _state["gpu_used"] = time.time()


def _synth_builtin(voice: dict, text: str, speed: float, seed: Optional[int], opts: Optional[dict] = None) -> tuple[np.ndarray, int]:
    """Runs on the single GPU thread. `opts` = per-request overrides (control, ambience, cfg, steps)."""
    opts = opts or {}
    _ensure_model()
    model = _state["model"]
    _apply_lora(model, opts.get("lora") or voice.get("lora"))
    kwargs = dict(
        text=text,
        cfg_value=float(opts.get("cfg_value") or voice.get("cfg_value", DEFAULT_CFG)),
        inference_timesteps=int(opts.get("inference_timesteps") or voice.get("inference_timesteps", 10)),
        normalize=bool(voice.get("normalize", False)),
        denoise=False,
        seed=seed if seed is not None else voice.get("seed", 42),
    )
    ref = voice.get("reference_wav")
    if ref:
        kwargs["reference_wav_path"] = ref
        if _prompt_of(voice):
            kwargs["prompt_wav_path"] = ref
            kwargs["prompt_text"] = _prompt_of(voice)
    control = (opts.get("control") or voice.get("control") or "").strip()
    if control and not _prompt_of(voice):
        control = re.sub(r"[()（）]", "", control)
        kwargs["text"] = f"({control}){text}"
    wav = np.asarray(model.generate(**kwargs), dtype=np.float32)
    return _finish_audio(wav, model.tts_model.sample_rate, speed, opts)


# ----------------------------------------------------------------- script markup
# Plain text behaves exactly as before. "Script mode" switches on only when the text has
#   [pause 0.5]  or  <break time="0.5s" />   -> that much silence
#   a line starting with (style)             -> style applies to that line only
# In script mode every line is generated separately (the model takes one style per run),
# the same seed keeps the voice identical, and silence is placed between the pieces.
_PAUSE_RE = re.compile(r"""\[\s*pause\s+([0-9]*\.?[0-9]+)\s*(ms|s)?\s*\]|<\s*break\s+time\s*=\s*["']([0-9]*\.?[0-9]+)\s*(ms|s)?["']\s*/?>""", re.I)
_STYLE_RE = re.compile(r"^\s*\(([^()]{1,200})\)\s*")
# [fade 2] (or [fade-out 2s] / [fade 500ms]) right after a line: that line's voice fades out over its last 2 seconds.
_FADE_RE = re.compile(r"\[\s*fade(?:[\s-]*out)?\s+([0-9]*\.?[0-9]+)\s*(ms|s)?\s*\]", re.I)
MAX_PAUSE_S = 5.0
MAX_FADE_S = 10.0
MAX_SEGMENTS = 40
LINE_GAP_S = 0.25   # between two lines
BLANK_GAP_S = 0.45  # extra for a blank line (paragraph break)


def is_script(text: str) -> bool:
    return bool(_PAUSE_RE.search(text)) or bool(_FADE_RE.search(text)) or any(_STYLE_RE.match(l) for l in text.splitlines())


def parse_script(text: str) -> list[tuple]:
    """-> [("say", style|None, text, fade_out_seconds), ("pause", seconds)]"""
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
        for pm in sorted([*_PAUSE_RE.finditer(line), *_FADE_RE.finditer(line)], key=lambda m: m.start()):
            chunk = line[pos:pm.start()].strip()
            if chunk:
                items.append(("say", style, chunk, 0.0))
            if pm.re is _FADE_RE:  # fades the spoken line before it
                sec = min(MAX_FADE_S, float(pm.group(1)) / (1000 if (pm.group(2) or "s").lower() == "ms" else 1))
                for k in range(len(items) - 1, -1, -1):
                    if items[k][0] == "say":
                        items[k] = (*items[k][:3], sec)
                        break
            else:
                val = float(pm.group(1) or pm.group(3))
                unit = (pm.group(2) or pm.group(4) or "s").lower()
                items.append(("pause", min(MAX_PAUSE_S, val / 1000 if unit == "ms" else val)))
            pos = pm.end()
        tail = line[pos:].strip()
        if tail:
            items.append(("say", style, tail, 0.0))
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


_SENT_RE = re.compile(r"(?<=[।॥.!?…])\s+|\n+")
_CLAUSE_RE = re.compile(r"(?<=[,;，、])\s+")


def split_text(text: str, limit: int) -> list[str]:
    """Cut long plain text at sentence ends into pieces of about `limit` characters (never mid-word)."""
    text = text.strip()
    if limit <= 0 or len(text) <= limit:
        return [text]
    units: list[str] = []
    for sent in (x.strip() for x in _SENT_RE.split(text) if x.strip()):
        if len(sent) > 2 * limit:  # one huge sentence: fall back to its clauses
            units.extend(c.strip() for c in _CLAUSE_RE.split(sent) if c.strip())
        else:
            units.append(sent)
    chunks: list[str] = []
    cur = ""
    for u in units:
        if cur and len(cur) + 1 + len(u) > limit:
            chunks.append(cur)
            cur = u
        else:
            cur = f"{cur} {u}" if cur else u
    if cur:
        chunks.append(cur)
    if len(chunks) > 1 and len(chunks[-1]) < 25:  # no tiny tail piece
        chunks[-2] = f"{chunks[-2]} {chunks.pop()}"
    return chunks or [text]


def fade_out(wav: np.ndarray, sr: int, secs: float) -> np.ndarray:
    """Smooth (raised-cosine) fade to silence over the last `secs` seconds."""
    n = min(len(wav), int(sr * max(0.0, secs)))
    if n < 2:
        return wav
    out = np.array(wav, dtype=np.float32, copy=True)
    out[-n:] *= (0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, n)))).astype(np.float32)
    return out


def _run_jobs(voice: dict, jobs: list[tuple[str, dict]], speed: float, seed: Optional[int]) -> list[tuple[np.ndarray, int]]:
    """Generate every (text, opts) piece. In parallel when the fast engine can batch them (never from the GPU thread:
    pieces that fall back to the built-in model need that thread), otherwise one after another."""
    parallel = len(jobs) > 1 and not threading.current_thread().name.startswith("gpu") and _nano_usable(voice, jobs[0][1])
    if parallel:
        futs = [_chunk_pool.submit(synth, voice, t, speed, seed, o) for t, o in jobs]
        return [f.result() for f in futs]
    return [synth(voice, t, speed, seed, o) for t, o in jobs]


def synth_script(voice: dict, text: str, speed: float, seed: Optional[int], opts: Optional[dict] = None) -> tuple[np.ndarray, int]:
    """Whole request: the text (see _synth_script) plus the optional fade-out of the very end of the audio."""
    wav, sr = _synth_script(voice, text, speed, seed, opts)
    secs = float((opts or {}).get("fade_out") or 0.0)
    return (fade_out(wav, sr, secs), sr) if secs > 0 else (wav, sr)


def _synth_script(voice: dict, text: str, speed: float, seed: Optional[int], opts: Optional[dict] = None) -> tuple[np.ndarray, int]:
    """Plain text: one synth() call (long text is cut into sentence groups, generated in parallel).
    Script markup: every line / pause becomes its own piece, generated in parallel on the fast engine."""
    opts = dict(opts or {})
    if not is_script(text):
        chunks = split_text(text, CHUNK_CHARS)
        if len(chunks) < 2:
            return synth(voice, text, speed, seed, opts)
        mix_ambience, amb_db = bool(opts.pop("ambience", False)), float(opts.get("ambience_db", -30.0))
        results = _run_jobs(voice, [(c, dict(opts)) for c in chunks], speed, seed)
        sr = results[0][1]
        gap = np.zeros(int(sr * CHUNK_GAP_S), dtype=np.float32)
        parts: list[np.ndarray] = []
        for i, (w, _) in enumerate(results):
            if i:
                parts.append(gap)
            parts.append(w)
        out = np.concatenate(parts)
        if mix_ambience:
            out = mix_room_ambience(out, sr, amb_db)
        return np.clip(out, -1.0, 1.0), sr
    items = parse_script(text)
    if sum(1 for i in items if i[0] == "say") > MAX_SEGMENTS:
        raise ValueError(f"Script has more than {MAX_SEGMENTS} spoken parts.")
    mix_ambience, amb_db = bool(opts.pop("ambience", False)), float(opts.get("ambience_db", -30.0))
    seg_seed = seed if seed is not None else voice.get("seed", 42)
    jobs: list[tuple[str, dict]] = []
    fades: list[float] = []
    order: list[tuple] = []  # ("pause", seconds) | ("say", index into jobs)
    for it in items:
        if it[0] == "pause":
            order.append(it)
            continue
        _, style, chunk, fade = it
        seg_opts = dict(opts)
        if style:
            seg_opts["control"] = style
        order.append(("say", len(jobs)))
        jobs.append((chunk, seg_opts))
        fades.append(fade)
    if not jobs:
        raise ValueError("Script has nothing to say.")
    results = _run_jobs(voice, jobs, speed, seg_seed)
    sr = results[0][1]
    pieces: list[np.ndarray] = []
    for kind, val in order:
        if kind == "pause":
            pieces.append(np.zeros(int(sr * val), dtype=np.float32))
        else:
            pieces.append(fade_out(results[val][0], sr, fades[val]) if fades[val] > 0 else results[val][0])
    out = np.concatenate(pieces)
    if mix_ambience:
        out = mix_room_ambience(out, sr, amb_db)
    return np.clip(out, -1.0, 1.0), sr


# ----------------------------------------------------------------- LoRA (per-voice adapters)
def adapter_path(adapter_id: str) -> Optional[Path]:
    """adapter id = '<run>/<checkpoint>' (e.g. 'rahul/latest'); returns its folder if it holds weights."""
    try:
        run, ck = adapter_id.split("/", 1)
    except ValueError:
        return None
    if not _RUN_RE.match(run) or not re.match(r"^[A-Za-z0-9_.-]+$", ck):
        return None
    d = LORA_DIR / "runs" / run / "checkpoints" / ck
    return d if (d / "lora_weights.safetensors").exists() or (d / "lora_weights.ckpt").exists() else None


def _apply_lora(model, adapter_id: Optional[str]) -> None:
    """Runs on the GPU thread. No adapter -> LoRA layers off, i.e. the untouched base model."""
    if not adapter_id:
        if _state.get("lora_active") is not None or not _state.get("lora_off"):
            model.set_lora_enabled(False)
            _state["lora_active"], _state["lora_off"] = None, True
        return
    path = adapter_path(adapter_id)
    if path is None:
        raise ValueError(f"LoRA adapter '{adapter_id}' not found.")
    if _state.get("lora_active") != adapter_id:
        model.load_lora(str(path))
        _state["lora_active"] = adapter_id
        log.info("LoRA adapter active: %s", adapter_id)
    if _state.get("lora_off"):
        model.set_lora_enabled(True)
        _state["lora_off"] = False


def list_adapters() -> list[dict]:
    out = []
    runs = LORA_DIR / "runs"
    if runs.is_dir():
        for rd in sorted(runs.iterdir()):
            ck = rd / "checkpoints"
            if not ck.is_dir():
                continue
            for c in sorted(ck.iterdir()):
                if c.is_dir() and adapter_path(f"{rd.name}/{c.name}"):
                    out.append({"id": f"{rd.name}/{c.name}", "run": rd.name, "checkpoint": c.name, "mtime": int(c.stat().st_mtime)})
    return out


def _load_model():
    """Blocking. Loads the base model with LoRA layers present (but switched off until a voice asks for one)."""
    import voxcpm
    from voxcpm.model.utils import resolve_runtime_device
    from voxcpm.model.voxcpm2 import LoRAConfig

    device = resolve_runtime_device(DEVICE, "cuda")
    log.info("Loading %s on %s ...", MODEL_ID, device)
    _state["model"] = voxcpm.VoxCPM.from_pretrained(
        MODEL_ID, optimize=device.startswith("cuda"), device=device, lora_config=LoRAConfig(**LORA_CFG)
    )
    _state["model"].set_lora_enabled(False)
    _state["lora_active"], _state["lora_off"] = None, True


def _unload_model() -> None:
    import gc

    import torch

    _state["model"] = None
    _state["asr"] = None
    _state["lora_active"] = None
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def _idle_unload() -> None:
    """GPU thread: drop the built-in model / Whisper when nothing has used them for a while and the fast engine is up."""
    if _train_busy() or not _nano["ready"] or IDLE_UNLOAD_S <= 0:
        return
    if (_state["model"] is None and _state.get("asr") is None) or time.time() - _state.get("gpu_used", 0) < IDLE_UNLOAD_S:
        return
    _unload_model()
    log.info("Built-in model idle for %.0fs - unloaded to free GPU memory", IDLE_UNLOAD_S)


def _idle_watcher() -> None:
    while True:
        time.sleep(30)
        try:
            if _state["model"] is not None or _state.get("asr") is not None:
                _gpu_pool.submit(_idle_unload).result()
        except Exception:  # noqa: BLE001
            log.exception("idle unload failed")


# ----------------------------------------------------------------- fast engine (Nano-vLLM) process
def _nano_start() -> None:
    """Start the engine child process (non-blocking); a watcher thread flips `ready` once it answers /health."""
    if not NANO_ENABLED or (_nano["proc"] and _nano["proc"].poll() is None):
        return
    import urllib.request

    NANO_LOG.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, GOONJ_NANO_PORT=str(NANO_PORT), GOONJ_MODEL_ID=MODEL_ID)
    lf = open(NANO_LOG, "ab")
    proc = subprocess.Popen([NANO_PY, str(ROOT / "nano_engine.py")], cwd=str(ROOT), env=env, stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
    _nano.update(proc=proc, ready=False)
    _nano["gen"] += 1
    gen = _nano["gen"]
    log.info("Nano engine starting (pid %s) ...", proc.pid)

    def watch():
        t0 = time.time()
        while _nano["gen"] == gen and proc.poll() is None and time.time() - t0 < 900:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{NANO_PORT}/health", timeout=3) as r:
                    if json.loads(r.read()).get("ready"):
                        _nano["ready"] = True
                        log.info("Nano engine ready after %.0fs - fast generation is ON", time.time() - t0)
                        return
            except Exception:  # noqa: BLE001
                pass
            time.sleep(3)
        if _nano["gen"] == gen:
            log.error("Nano engine did not become ready; using the built-in model only (see %s)", NANO_LOG)

    threading.Thread(target=watch, name="nano-watch", daemon=True).start()


def _nano_stop() -> None:
    """Stop the engine and wait until its GPU memory is released."""
    import signal

    _nano["ready"] = False
    _nano["gen"] += 1
    proc = _nano.get("proc")
    _nano["proc"] = None
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=30)
    except Exception:  # noqa: BLE001
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            pass
    time.sleep(2)  # let the driver reclaim memory
    log.info("Nano engine stopped")


_nano_retry = {"last": 0.0}


def _nano_recover() -> None:
    """The engine died: free whatever it left on the GPU and start it again (at most once a minute)."""
    import signal

    if not NANO_ENABLED or _train_busy() or time.time() - _nano_retry["last"] < 60:
        return
    _nano_retry["last"] = time.time()
    _nano["ready"] = False
    proc = _nano.get("proc")
    if proc is not None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # its worker process can outlive it and hold GPU memory
        except Exception:  # noqa: BLE001
            pass
        _nano["proc"] = None
        time.sleep(3)
    log.warning("Nano engine is not running - restarting it (requests use the built-in model meanwhile)")
    _nano_start()


def _nano_usable(voice: dict, opts: Optional[dict]) -> bool:
    """Fast path only for plain generation. LoRA adapters and training stay on the built-in model."""
    opts = opts or {}
    if not _nano["ready"] or _train_busy():
        return False
    proc = _nano.get("proc")
    if proc is None or proc.poll() is not None:
        _nano_recover()
        return False
    return not (opts.get("lora") or voice.get("lora"))


def _nano_generate(payload: dict) -> tuple[np.ndarray, int]:
    import urllib.error
    import urllib.request

    req = urllib.request.Request(
        f"http://127.0.0.1:{NANO_PORT}/generate", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            sr = int(r.headers.get("X-Sample-Rate", "48000"))
            return np.frombuffer(r.read(), dtype="<f4").astype(np.float32), sr
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"nano engine {e.code}: {e.read()[:200]!r}") from e


# ----------------------------------------------------------------- transcribe + denoise (reference audio tools)
def _preload_cuda_libs() -> None:
    """faster-whisper needs libcublas/libcudnn. They ship inside the venv (nvidia/*/lib) but are only on the
    loader path once torch has initialised CUDA - which no longer happens at startup (lazy built-in model)."""
    import ctypes
    import glob
    import site

    for base in site.getsitepackages():
        for sub in ("cublas", "cudnn"):
            for so in sorted(glob.glob(os.path.join(base, "nvidia", sub, "lib", "lib*.so*"))):
                try:
                    ctypes.CDLL(so, mode=ctypes.RTLD_GLOBAL)
                except OSError:
                    pass


def _get_asr():
    """Whisper large-v3 (int8 on GPU, ~2 GB). Handles Hindi well. Loaded on first use, dropped before training."""
    if _state.get("asr") is None:
        _preload_cuda_libs()
        from faster_whisper import WhisperModel

        log.info("Loading ASR model (Whisper %s) ...", ASR_MODEL)
        try:
            _state["asr"] = WhisperModel(ASR_MODEL, device="cuda", compute_type="int8_float16")
        except Exception:  # noqa: BLE001 - no GPU memory / cuda libs: slower but works
            log.exception("Whisper on GPU failed, using CPU")
            _state["asr"] = WhisperModel(ASR_MODEL, device="cpu", compute_type="int8")
    return _state["asr"]


def transcribe_path(path: str, language: Optional[str] = None) -> dict:
    """Runs on the GPU thread. `language` = ISO code like 'hi'/'en'; None = auto-detect.
    Returns text plus how sure Whisper was, so the UI can warn before a doubtful transcript is used."""
    import librosa
    import soundfile as sf

    audio, sr = sf.read(path, dtype="float32")
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if sr != 16000:
        audio = librosa.resample(audio, orig_sr=sr, target_sr=16000)
    _state["gpu_used"] = time.time()
    asr = _get_asr()

    def run(lang):
        segs, info = asr.transcribe(audio, language=lang, beam_size=5, condition_on_previous_text=False)
        segs = list(segs)
        text = " ".join(x.text.strip() for x in segs).strip()
        # mean token probability across segments (1.0 = certain), weighted by segment length
        w = [max(0.1, x.end - x.start) for x in segs]
        conf = float(sum(math.exp(x.avg_logprob) * wi for x, wi in zip(segs, w)) / sum(w)) if segs else 0.0
        return text, info, conf

    text, info, conf = run(language or None)
    lang = language or info.language
    if not language and lang == "ur":
        # Hindi speech is very often detected as Urdu, which writes it in Arabic script - the clone model reads
        # Devanagari, so redo it as Hindi.
        text, info, conf = run("hi")
        lang = "hi"
    _state["gpu_used"] = time.time()
    return {"text": text, "language": lang, "confidence": round(conf, 2),
            "language_probability": round(float(getattr(info, "language_probability", 1.0)), 2)}


def denoise_inplace(path: str) -> None:
    """Runs on the GPU thread. Replaces the file with a denoised, loudness-normalised copy (ZipEnhancer)."""
    _ensure_model()
    den = getattr(_state["model"], "denoiser", None)
    if den is None:
        raise RuntimeError("Denoiser is not available on this server.")
    out = path + ".clean.wav"
    den.enhance(path, output_path=out)
    os.replace(out, path)


# ----------------------------------------------------------------- training job
# Training needs most of the GPU, so the serving model is unloaded first and reloaded afterwards.
# While a job runs, TTS requests get 503 (training_in_progress).
_train: Dict[str, Any] = {"status": "idle"}  # idle | preparing | running | finishing | done | failed | stopped
_train_lock = threading.Lock()
_LOG_STEP_RE = re.compile(r"step[^0-9]{0,6}(\d+)", re.I)


def _train_busy() -> bool:
    return _train.get("status") in ("preparing", "running", "finishing")


def _train_thread(run: str, cfg_path: Path, log_path: Path, iters: int) -> None:
    loop = _state["loop"]
    try:
        # wait for in-flight generations, then free the GPU on the GPU thread (so nothing overlaps)
        _nano_stop()
        _gpu_pool.submit(_unload_model).result(timeout=300)
        _train.update(status="running", started=time.time())
        with open(log_path, "w", encoding="utf-8") as lf:
            proc = subprocess.Popen(
                [sys.executable, str(ROOT / "scripts" / "train_voxcpm_finetune.py"), "--config_path", str(cfg_path)],
                cwd=str(ROOT), stdout=lf, stderr=subprocess.STDOUT, text=True, start_new_session=True,
            )
            _train["proc"] = proc
            code = proc.wait()
        _train["exit_code"] = code
        if _train.get("stop_requested"):
            _train["status"] = "stopped"
        else:
            _train["status"] = "done" if code == 0 else "failed"
    except Exception as e:  # noqa: BLE001
        log.exception("training thread failed")
        _train.update(status="failed", error=str(e)[:300])
    finally:
        _train["ended"] = time.time()
        _train["finishing_reload"] = True
        try:
            if not NANO_ENABLED:  # with the fast engine the built-in model just loads again when needed
                _gpu_pool.submit(_load_model).result()
        except Exception:  # noqa: BLE001
            log.exception("model reload after training failed")
            _train["error"] = "Model reload failed - restart the server."
        _train["finishing_reload"] = False
        _nano_start()
        _train.pop("proc", None)
        log.info("training %s finished: %s", run, _train.get("status"))


# ----------------------------------------------------------------- app
@asynccontextmanager
async def lifespan(_: FastAPI):
    if not API_KEYS and not _user_keys and not SIGNUP_ENABLED:
        raise SystemExit("Set GOONJ_API_KEYS (comma separated) before starting, e.g. GOONJ_API_KEYS=my-secret-key, or leave sign-up on (GOONJ_SIGNUP=1)")
    _state["voices"] = load_voices()
    _state["loop"] = asyncio.get_running_loop()
    if NANO_ENABLED:
        # fast engine serves normal requests; the built-in model stays out of GPU memory until something needs it
        log.info("Fast engine enabled - built-in model loads on demand. Voices: %s", list(_state["voices"]))
        _nano_start()
        if IDLE_UNLOAD_S > 0:
            threading.Thread(target=_idle_watcher, daemon=True, name="idle-watcher").start()
    else:
        await asyncio.get_running_loop().run_in_executor(_gpu_pool, _load_model)
        first = next(iter(_state["voices"].values()))
        t = time.time()
        await asyncio.get_running_loop().run_in_executor(_gpu_pool, synth, first, "Namaste.", 1.0, 1)
        log.info("Warm-up done in %.1fs. Voices: %s", time.time() - t, list(_state["voices"]))
    try:
        yield
    finally:
        _nano_stop()


app = FastAPI(title="Goonj ElevenLabs-compatible TTS", lifespan=lifespan)


@app.exception_handler(HTTPException)
async def _http_err(request: Request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, dict) else {"status": "error", "message": str(exc.detail)}
    request.state.error = f"{detail.get('status', 'error')}: {detail.get('message', '')}"[:400]
    return JSONResponse(status_code=exc.status_code, content={"detail": detail})


@app.exception_handler(RequestValidationError)
async def _val_err(request: Request, exc: RequestValidationError):
    request.state.error = "invalid request: " + "; ".join(f"{'.'.join(str(x) for x in e.get('loc', [])[1:])}: {e.get('msg')}" for e in exc.errors())[:380]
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
    fade_out: Optional[float] = Field(default=0.0, ge=0.0, le=10.0)    # seconds: fade the end of the whole audio to silence
    cfg_value: Optional[float] = Field(default=None, ge=1.0, le=3.0)
    inference_timesteps: Optional[int] = Field(default=None, ge=1, le=50)
    devanagari: Optional[bool] = False                                 # write Roman words in Devanagari before speaking (names sound clearer)
    name_sentence: Optional[bool] = False                              # a bare short name is spoken inside 'नमस्ते <name> जी।' (adds that greeting to the audio)
    quality_gate: Optional[bool] = False                               # listen to each piece with Whisper, redo it on another seed if the words are wrong
    quality_retries: Optional[int] = Field(default=None, ge=1, le=5)


class TTSRequest(BaseModel):
    text: str
    model_id: Optional[str] = None
    language_code: Optional[str] = None
    voice_settings: Optional[VoiceSettings] = None
    seed: Optional[int] = Field(default=None, ge=0, le=4294967295)
    lora: Optional[str] = None  # extension: LoRA adapter id ('run/checkpoint'); default = the voice's own


async def _run_tts(voice_id: str, body: TTSRequest, output_format: str, caller: dict) -> tuple[bytes, str, str]:
    voice = _state["voices"].get(voice_id)
    if not voice or not _can_use(voice, caller):
        raise _err(404, "voice_not_found", f"Voice '{voice_id}' not found.")
    _no_lora_for(caller, body.lora, voice.get("lora"))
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
    if _train_busy():
        raise _err(503, "training_in_progress", "The model is being fine-tuned right now; try again when training finishes.")
    if (body.lora or voice.get("lora")) and not adapter_path(body.lora or voice["lora"]):
        raise _err(422, "lora_not_found", "That LoRA adapter does not exist.")
    speed = (body.voice_settings.speed if body.voice_settings and body.voice_settings.speed else 1.0)
    vs = body.voice_settings
    opts = (
        {
            "control": vs.control, "ambience": vs.ambience, "ambience_db": vs.ambience_db, "fade_out": vs.fade_out or None,
            "cfg_value": vs.cfg_value, "inference_timesteps": vs.inference_timesteps,
            "quality_gate": bool(vs.quality_gate) or None, "quality_retries": vs.quality_retries if vs.quality_gate else None,
            "lora": body.lora,
        }
        if vs else {"lora": body.lora}
    )
    if vs and vs.name_sentence:
        text = frame_name(text)
    if vs and vs.devanagari:
        text = to_devanagari(text)
    rid = uuid.uuid4().hex[:16]
    t0 = time.time()
    key = None if voice_id == "preview" else _cache_key(voice, text, float(speed), body.seed, opts, output_format)
    leader: Optional["asyncio.Future"] = None
    if key:
        hit = await asyncio.to_thread(_cache_get, key)
        if hit is None and key in _inflight:  # the identical request is already being generated: share its result
            shared = await asyncio.shield(_inflight[key])
            hit = shared if shared else await asyncio.to_thread(_cache_get, key)
        if hit:
            audio, mime, audio_sec = hit
            _req_meta[rid] = {"chars": len(text), "audio_sec": audio_sec}
            log.info("req=%s voice=%s chars=%d audio=%.1fs total=%.2fs (cached)", rid, voice_id, len(text), audio_sec, time.time() - t0)
            return audio, mime, rid
        leader = asyncio.get_running_loop().create_future()
        _inflight[key] = leader
    try:
        audio, mime, audio_sec = await _generate_tts(voice, voice_id, text, float(speed), body.seed, opts, output_format, rid, t0)
    except BaseException:
        if leader is not None:
            leader.set_result(None)
        raise
    finally:
        if key:
            _inflight.pop(key, None)
    if leader is not None:
        leader.set_result((audio, mime, audio_sec))
        asyncio.get_running_loop().run_in_executor(None, _cache_put, key, audio, mime, audio_sec)
    return audio, mime, rid


async def _generate_tts(voice: dict, voice_id: str, text: str, speed: float, seed: Optional[int], opts: dict, output_format: str, rid: str, t0: float) -> tuple[bytes, str, float]:
    if _state["pending"] >= MAX_QUEUE:
        raise _err(429, "too_many_concurrent_requests", "Server queue is full, retry shortly.")
    _state["pending"] += 1
    try:
        loop = asyncio.get_running_loop()
        pool = _nano_pool if _nano_usable(voice, opts) else _gpu_pool
        wav, sr = await loop.run_in_executor(pool, synth_script, voice, text, speed, seed, opts)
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
    return audio, mime, len(wav) / sr


@app.post("/v1/text-to-speech/{voice_id}")
async def tts(
    voice_id: str,
    body: TTSRequest,
    output_format: str = Query("mp3_44100_128"),
    xi_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
):
    caller = _caller(xi_api_key, authorization)
    audio, mime, rid = await _run_tts(voice_id, body, output_format, caller)
    return Response(audio, media_type=mime, headers={"request-id": rid})


@app.post("/v1/text-to-speech/{voice_id}/stream")
async def tts_stream(
    voice_id: str,
    body: TTSRequest,
    output_format: str = Query("mp3_44100_128"),
    xi_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
):
    caller = _caller(xi_api_key, authorization)
    audio, mime, rid = await _run_tts(voice_id, body, output_format, caller)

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
_db.execute(
    """CREATE TABLE IF NOT EXISTS api_keys (
        id TEXT PRIMARY KEY, name TEXT, email TEXT, key_hash TEXT UNIQUE, prefix TEXT,
        created REAL, revoked REAL, ip TEXT)"""
)
try:
    _db.execute("ALTER TABLE requests ADD COLUMN error TEXT")  # why a request failed (added later; old rows stay empty)
except sqlite3.OperationalError:
    pass
_db.execute("CREATE INDEX IF NOT EXISTS idx_req_ts ON requests(ts)")
_db.execute("CREATE INDEX IF NOT EXISTS idx_req_key ON requests(key_label, ts)")
_db.commit()
for _id, _name, _email, _hash in _db.execute("SELECT id,name,email,key_hash FROM api_keys WHERE revoked IS NULL"):
    _user_keys[_hash] = {"id": _id, "name": _name, "email": _email, "label": f"{_name} ({_id})"}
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
    if path == "/health" or path.startswith(("/admin", "/account")):
        return await call_next(request)
    t0 = time.time()
    key = _extract_key(request)
    label = _label_for(key) or "unauthenticated"
    status, rid, response, crash = 500, None, None, None
    try:
        response = await call_next(request)
        status = response.status_code
        rid = response.headers.get("request-id")
        return response
    except Exception as e:  # noqa: BLE001 - unhandled error: remember it, then let it propagate
        crash = f"{type(e).__name__}: {e}"[:400]
        raise
    finally:
        meta = _req_meta.pop(rid, {}) if rid else {}
        route = request.scope.get("route")
        try:
            with _db_lock:
                _db.execute(
                    "INSERT INTO requests (ts,key_label,method,endpoint,voice_id,status,chars,audio_sec,latency,ip,error) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        t0, label, request.method, getattr(route, "path", path),
                        request.path_params.get("voice_id"), status,
                        meta.get("chars", 0), meta.get("audio_sec", 0.0), time.time() - t0,
                        request.client.host if request.client else None,
                        (crash or getattr(request.state, "error", None) or (f"HTTP {status}" if status >= 400 else None)),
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


# ----------------------------------------------------------------- self-service API keys (/account/*) + admin key list
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
_TTS_WHERE = "(endpoint LIKE '/v1/text-to-speech/%' OR endpoint='/v1/voices/preview')"


class NewKey(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    email: str = Field(max_length=120)


def _client_ip(request: Request) -> str:
    ip = request.client.host if request.client else "?"
    if ip in ("127.0.0.1", "::1"):  # behind the UI's dev proxy
        ip = request.headers.get("x-forwarded-for", ip).split(",")[0].strip() or ip
    return ip


def _usage_totals(label: str, since: float = 0.0) -> dict:
    with _db_lock:
        r = _db.execute(
            f"SELECT COUNT(*), COALESCE(SUM(status BETWEEN 200 AND 299),0), COALESCE(SUM(chars),0), COALESCE(SUM(audio_sec),0), MAX(ts) "
            f"FROM requests WHERE key_label=? AND ts>=? AND {_TTS_WHERE}", (label, since),
        ).fetchone()
    return {"requests": r[0], "fulfilled": int(r[1]), "characters": int(r[2]), "audio_seconds": round(float(r[3]), 1),
            "last_request": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r[4])) if r[4] else None, "last_epoch": r[4]}


@app.post("/account/keys")
async def create_key(body: NewKey, request: Request):
    """Public: create your own API key. The key is shown ONCE (only a hash is stored)."""
    if not SIGNUP_ENABLED:
        raise _err(403, "signup_disabled", "Creating new API keys is switched off on this server.")
    name, email = " ".join(body.name.split()), body.email.strip().lower()
    if len(name) < 2:
        raise _err(422, "invalid_name", "Enter your name.")
    if not _EMAIL_RE.match(email):
        raise _err(422, "invalid_email", "Enter a valid email address.")
    ip, now = _client_ip(request), time.time()
    hits = [t for t in _signup_hits.get(ip, []) if now - t < 3600]
    if len(hits) >= SIGNUPS_PER_IP_HOUR:
        raise _err(429, "too_many_signups", "Too many keys created from this address. Try again in an hour.")
    import secrets

    key = "gk_" + secrets.token_urlsafe(24)
    kid = secrets.token_hex(3)
    with _db_lock:
        active = _db.execute("SELECT COUNT(*) FROM api_keys WHERE lower(email)=? AND revoked IS NULL", (email,)).fetchone()[0]
        if active >= MAX_KEYS_PER_EMAIL:
            raise _err(429, "too_many_keys", f"This email already has {active} active keys. Revoke one first.")
        _db.execute("INSERT INTO api_keys VALUES (?,?,?,?,?,?,NULL,?)", (kid, name, email, _key_hash(key), key[:7], now, ip))
        _db.commit()
    _signup_hits[ip] = [*hits, now]
    _user_keys[_key_hash(key)] = {"id": kid, "name": name, "email": email, "label": f"{name} ({kid})"}
    log.info("API key created: %s (%s)", kid, name)
    return {"api_key": key, "key_id": kid, "name": name, "email": email,
            "note": "Copy this key now - it is not shown again. Send it as the xi-api-key header."}


def _my_row(xi_api_key: Optional[str], authorization: Optional[str]) -> dict:
    label = check_key(xi_api_key, authorization)
    key = xi_api_key or authorization[7:].strip()
    row = _user_keys.get(_key_hash(key))
    return row or {"id": None, "name": label, "email": None, "label": label}


@app.get("/account/usage")
async def my_usage(xi_api_key: Optional[str] = Header(None), authorization: Optional[str] = Header(None)):
    """Usage of the key sent in the header: totals for 24 h / 7 days / all time and the latest requests."""
    row = _my_row(xi_api_key, authorization)
    now = time.time()
    with _db_lock:
        recent = _db.execute(
            f"SELECT ts,endpoint,voice_id,status,chars,audio_sec,latency FROM requests WHERE key_label=? AND {_TTS_WHERE} ORDER BY ts DESC LIMIT 20",
            (row["label"],),
        ).fetchall()
    return {
        "key_id": row["id"], "name": row["name"], "email": row["email"],
        "windows": {"24h": _usage_totals(row["label"], now - 86400), "7d": _usage_totals(row["label"], now - 7 * 86400), "all": _usage_totals(row["label"])},
        "recent": [{"epoch": r[0], "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r[0])), "endpoint": r[1], "voice_id": r[2], "status": r[3],
                    "chars": r[4], "audio_sec": round(r[5] or 0, 1), "latency_s": round(r[6], 2)} for r in recent],
    }


@app.delete("/account/key")
async def revoke_my_key(xi_api_key: Optional[str] = Header(None), authorization: Optional[str] = Header(None)):
    """Switch off the key sent in the header (self-service keys only)."""
    row = _my_row(xi_api_key, authorization)
    if not row["id"]:
        raise _err(403, "not_revocable", "This key is configured on the server and cannot be revoked here.")
    _set_revoked(row["id"], True)
    return {"revoked": row["id"]}


def _set_revoked(kid: str, revoked: bool) -> None:
    with _db_lock:
        r = _db.execute("SELECT name,email,key_hash FROM api_keys WHERE id=?", (kid,)).fetchone()
        if not r:
            raise _err(404, "key_not_found", "No such key.")
        _db.execute("UPDATE api_keys SET revoked=? WHERE id=?", (time.time() if revoked else None, kid))
        _db.commit()
    if revoked:
        _user_keys.pop(r[2], None)
    else:
        _user_keys[r[2]] = {"id": kid, "name": r[0], "email": r[1], "label": f"{r[0]} ({kid})"}
    log.info("API key %s %s", kid, "revoked" if revoked else "restored")


@app.get("/admin/keys")
async def admin_keys(x_admin_key: Optional[str] = Header(None)):
    """Every self-service key with its owner and all-time usage."""
    check_admin(x_admin_key)
    with _db_lock:
        rows = _db.execute("SELECT id,name,email,prefix,created,revoked,ip FROM api_keys ORDER BY created DESC").fetchall()
    out = []
    for kid, name, email, prefix, created, revoked, ip in rows:
        out.append({"key_id": kid, "name": name, "email": email, "prefix": prefix, "label": f"{name} ({kid})", "ip": ip,
                    "created": time.strftime("%Y-%m-%d %H:%M", time.localtime(created)), "created_epoch": created, "revoked": revoked is not None,
                    **_usage_totals(f"{name} ({kid})")})
    return {"signup_enabled": SIGNUP_ENABLED, "keys": out}


@app.post("/admin/keys/{key_id}/revoke")
async def admin_revoke_key(key_id: str, x_admin_key: Optional[str] = Header(None)):
    check_admin(x_admin_key)
    _set_revoked(key_id, True)
    return {"revoked": key_id}


@app.post("/admin/keys/{key_id}/restore")
async def admin_restore_key(key_id: str, x_admin_key: Optional[str] = Header(None)):
    check_admin(x_admin_key)
    _set_revoked(key_id, False)
    return {"restored": key_id}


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
                "last_epoch": last,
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
        {"epoch": b, "time": time.strftime("%Y-%m-%d %H:%M", time.localtime(b)), "key": k, "requests": n, "fulfilled": ok or 0}
        for b, k, n, ok in rows
    ]


@app.get("/admin/recent")
async def admin_recent(limit: int = Query(50, ge=1, le=500), key: Optional[str] = None, window: str = Query("all"),
                       failed: bool = False, x_admin_key: Optional[str] = Header(None)):
    check_admin(x_admin_key)
    q = "SELECT ts,key_label,method,endpoint,voice_id,status,chars,audio_sec,latency,ip,error FROM requests WHERE ts>=?"
    args: list = [_since(window)]
    if failed:
        q += " AND status>=400"
    if key:
        q += " AND key_label=?"
        args.append(key)
    q += " ORDER BY ts DESC LIMIT ?"
    args.append(limit)
    with _db_lock:
        rows = _db.execute(q, args).fetchall()
    cols = ["ts", "key", "method", "endpoint", "voice_id", "status", "chars", "audio_sec", "latency_s", "ip", "error"]
    return [{**dict(zip(cols, (time.strftime("%H:%M:%S", time.localtime(r[0])), *r[1:]))), "date": time.strftime("%Y-%m-%d", time.localtime(r[0])), "epoch": r[0]} for r in rows]


_TS_LINE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")


@app.get("/admin/logs")
async def admin_logs(lines: int = Query(200, ge=10, le=2000), level: str = Query("all"), x_admin_key: Optional[str] = Header(None)):
    """Tail of the server log (usage/server.log). level=warn keeps only WARNING/ERROR entries (with their tracebacks)."""
    check_admin(x_admin_key)
    try:
        with open(LOG_FILE, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 1_500_000))
            text = f.read().decode("utf-8", errors="replace")
    except OSError:
        return {"path": str(LOG_FILE), "lines": []}
    rows = text.splitlines()
    if level == "warn":
        keep, on = [], False
        for ln in rows:
            if _TS_LINE.match(ln):
                on = " [WARNING] " in ln or " [ERROR] " in ln or " [CRITICAL] " in ln
            if on:
                keep.append(ln)
        rows = keep
    return {"path": str(LOG_FILE), "lines": rows[-lines:]}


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


async def _denoise_file(path: str) -> None:
    if _train_busy():
        raise _err(503, "training_in_progress", "The model is being fine-tuned right now; try again when training finishes.")
    try:
        await asyncio.get_running_loop().run_in_executor(_gpu_pool, denoise_inplace, path)
    except Exception as e:  # noqa: BLE001
        log.exception("denoise failed")
        raise _err(500, "denoise_failed", str(e)[:300])


@app.post("/v1/voices/transcribe")
async def transcribe_voice(
    files: List[UploadFile] = File(...),
    language: Optional[str] = Form(None),   # e.g. "hi" or "en"; empty = auto-detect
    xi_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
):
    """Extension: write down what is said in a recording (for the clone transcript). Nothing is stored."""
    check_key(xi_api_key, authorization)
    files = [f for f in files if f.filename]
    if not files:
        raise _err(422, "missing_input", "Upload an audio file.")
    if _train_busy():
        raise _err(503, "training_in_progress", "The model is being fine-tuned right now; try again when training finishes.")
    wav = await _read_reference(files)
    if len(wav) == 0:
        raise _err(422, "missing_input", "Upload an audio file.")
    import soundfile as sf

    with tempfile.TemporaryDirectory(prefix="goonj_asr_") as tmp:
        p = Path(tmp) / "in.wav"
        sf.write(str(p), wav, 48000, subtype="PCM_16")
        try:
            res = await asyncio.get_running_loop().run_in_executor(_gpu_pool, transcribe_path, str(p), (language or "").strip().lower()[:8] or None)
        except Exception as e:  # noqa: BLE001
            log.exception("transcribe failed")
            raise _err(500, "transcribe_failed", str(e)[:300])
    return {**res, "seconds": round(len(wav) / 48000, 1)}


@app.post("/v1/voices/preview")
async def preview_voice(
    text: str = Form(...),
    files: Optional[List[UploadFile]] = File(None),
    control: Optional[str] = Form(None),
    prompt_text: Optional[str] = Form(None),
    use_transcript: bool = Form(False),      # clone with the transcript (only if it matches the recording)
    seed: Optional[int] = Form(None),
    cfg_value: Optional[float] = Form(None, ge=1.0, le=3.0),   # guidance strength (default 1.5)
    speed: float = Form(1.0),
    ambience: bool = Form(False),
    ambience_db: float = Form(-30.0),
    fade_out: float = Form(0.0, ge=0.0, le=10.0),   # seconds
    lora: Optional[str] = Form(None),
    denoise: bool = Form(False),             # clean background noise from the uploaded recording first
    output_format: str = Query("mp3_44100_128"),
    xi_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
):
    """Try a voice WITHOUT saving it: the recording lives in a temp folder for this request only."""
    _no_lora_for(_caller(xi_api_key, authorization), lora)
    files = [f for f in (files or []) if f.filename]
    if not files and not (control or "").strip() and not lora:
        raise _err(422, "missing_input", "Upload audio file(s) to clone a voice, or give a 'control' description to design one.")
    wav = await _read_reference(files)
    body = TTSRequest(
        text=text, seed=seed if seed is not None else 42, lora=(lora or None),
        voice_settings=VoiceSettings(speed=speed, ambience=ambience, ambience_db=ambience_db, fade_out=fade_out, cfg_value=cfg_value),
    )
    extra: dict = {}
    with tempfile.TemporaryDirectory(prefix="goonj_preview_") as tmp:  # deleted even on errors
        voice = {"reference_wav": None, "prompt_text": "", "control": (control or "").strip(), "seed": body.seed}
        if len(wav):
            import soundfile as sf

            ref = Path(tmp) / "reference.wav"
            sf.write(str(ref), wav, 48000, subtype="PCM_16")
            if denoise:
                await _denoise_file(str(ref))
            voice.update(reference_wav=str(ref), prompt_text=(prompt_text or "").strip())
            if use_transcript and voice["prompt_text"]:
                chk = await _check_transcript(str(ref), voice["prompt_text"])
                voice["use_transcript"] = chk["ok"]
                extra = {"x-transcript-used": "1" if chk["ok"] else "0", "x-transcript-match": str(chk["match"]),
                         "x-transcript-note": chk["message"].encode("ascii", "replace").decode()}
        audio, mime, rid = await _run_tts_voice(voice, "preview", body, output_format)
    return Response(audio, media_type=mime, headers={"request-id": rid, **extra})


@app.post("/v1/voices/add")
async def add_voice(
    name: str = Form(...),
    files: Optional[List[UploadFile]] = File(None),  # omit for a "design" voice (description only)
    description: Optional[str] = Form(None),
    labels: Optional[str] = Form(None),
    prompt_text: Optional[str] = Form(None),  # extension: exact transcript of the sample -> best cloning
    use_transcript: bool = Form(False),       # extension: clone with the transcript (checked against the recording first)
    control: Optional[str] = Form(None),      # extension: default style instruction
    seed: Optional[int] = Form(None),
    cfg_value: Optional[float] = Form(None, ge=1.0, le=3.0),  # extension: guidance strength saved with the voice
    lora: Optional[str] = Form(None),         # extension: fine-tuned adapter id ('run/checkpoint')
    denoise: bool = Form(False),              # extension: store a noise-cleaned copy of the recording
    xi_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
):
    caller = _caller(xi_api_key, authorization)
    _no_lora_for(caller, lora)
    if not caller["full"] and sum(1 for v in _state["voices"].values() if v.get("owner") == caller["id"]) >= MAX_VOICES_PER_KEY:
        raise _err(429, "too_many_voices", f"This API key can keep up to {MAX_VOICES_PER_KEY} voices. Delete one first.")
    if lora and not adapter_path(lora):
        raise _err(422, "lora_not_found", "That LoRA adapter does not exist.")
    if not name.strip():
        raise _err(422, "invalid_name", "name must not be empty.")
    files = [f for f in (files or []) if f.filename]
    if not files and not (control or "").strip() and not lora:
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
        if denoise:
            try:
                await _denoise_file(str(ref))
            except Exception:
                shutil.rmtree(vdir, ignore_errors=True)
                raise
    transcript_info = None
    use_tr = False
    if parts and use_transcript and (prompt_text or "").strip():
        transcript_info = await _check_transcript(str(ref), (prompt_text or "").strip())
        use_tr = transcript_info["ok"]
    entry = {
        "name": name.strip(),
        "description": description,
        "labels": lab,
        "reference_wav": str(ref) if parts else None,
        "prompt_text": (prompt_text or "").strip() if parts else "",
        "use_transcript": use_tr,
        "control": (control or "").strip(),
        "seed": seed if seed is not None else 42,
        "lora": lora or None,
        "denoised": bool(denoise and parts),
        "cfg_value": cfg_value if cfg_value is not None else DEFAULT_CFG,
        "inference_timesteps": 10,
        "created": int(time.time()),
        **({} if caller["full"] else {"owner": caller["id"]}),   # self-service keys own what they create
    }
    with _voices_lock:
        _state["voices"][vid] = entry
        save_voices()
    log.info("saved %s voice %s (%s), %.1fs reference", "clone" if parts else "design", vid, entry["name"], len(wav) / 48000)
    out = {"voice_id": vid, "requires_verification": False}
    if transcript_info:
        out["transcript"] = {"used": use_tr, "match": transcript_info["match"], "message": transcript_info["message"]}
    return out


@app.delete("/v1/voices/{voice_id}")
async def delete_voice(voice_id: str, xi_api_key: Optional[str] = Header(None), authorization: Optional[str] = Header(None)):
    caller = _caller(xi_api_key, authorization)
    with _voices_lock:
        v = _state["voices"].get(voice_id)
        if v is None or not _can_use(v, caller):
            raise _err(404, "voice_not_found", f"Voice '{voice_id}' not found.")
        if not caller["full"] and v.get("owner") != caller["id"]:
            raise _err(403, "not_your_voice", "You can only delete voices you created.")
        _state["voices"].pop(voice_id)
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
        "type": "clone" if v.get("reference_wav") else ("finetuned" if v.get("lora") else "design"),
        "control": v.get("control") or "",
        "has_transcript": bool(v.get("prompt_text")),
        "use_transcript": bool(v.get("use_transcript")),
        "seed": v.get("seed"),
        "lora": v.get("lora"),
    }


@app.get("/v1/voices")
async def list_voices(xi_api_key: Optional[str] = Header(None), authorization: Optional[str] = Header(None)):
    caller = _caller(xi_api_key, authorization)
    return {"voices": [_voice_json(k, v) for k, v in _state["voices"].items() if _can_use(v, caller)]}


@app.get("/v1/voices/{voice_id}")
async def get_voice(voice_id: str, xi_api_key: Optional[str] = Header(None), authorization: Optional[str] = Header(None)):
    caller = _caller(xi_api_key, authorization)
    v = _state["voices"].get(voice_id)
    if not v or not _can_use(v, caller):
        raise _err(404, "voice_not_found", f"Voice '{voice_id}' not found.")
    return _voice_json(voice_id, v)


@app.get("/v1/models")
async def list_models(xi_api_key: Optional[str] = Header(None), authorization: Optional[str] = Header(None)):
    check_key(xi_api_key, authorization)
    return [{"model_id": "goonj_voxcpm2", "name": "Goonj VoxCPM2", "can_do_text_to_speech": True}]


# ----------------------------------------------------------------- training admin API (x-admin-key)
def _train_public() -> dict:
    d = {k: v for k, v in _train.items() if k not in ("proc", "stop_requested")}
    d["busy"] = _train_busy()
    d["reloading"] = bool(_train.get("finishing_reload"))
    d["model_loaded"] = _state["model"] is not None or bool(_nano["ready"])
    lp = d.get("log_path")
    tail, last_step = [], None
    if lp and Path(lp).exists():
        try:
            lines = Path(lp).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        tail = [ln[-400:] for ln in lines[-60:]]
        for ln in reversed(lines[-400:]):
            m = _LOG_STEP_RE.search(ln)
            if m:
                last_step = int(m.group(1))
                break
    d["log_tail"], d["last_step"] = tail, last_step
    if d.get("started"):
        d["elapsed_s"] = int((d.get("ended") or time.time()) - d["started"])
    d.pop("log_path", None)
    return d


@app.get("/admin/train/status")
async def train_status(x_admin_key: Optional[str] = Header(None)):
    check_admin(x_admin_key)
    return {**_train_public(), "adapters": list_adapters()}


@app.post("/admin/train/start")
async def train_start(
    name: str = Form(...),
    files: List[UploadFile] = File(...),
    transcripts: str = Form(...),          # JSON array, one exact transcript per file (same order)
    iters: int = Form(500),
    learning_rate: float = Form(1e-4),
    x_admin_key: Optional[str] = Header(None),
):
    check_admin(x_admin_key)
    name = name.strip().lower()
    if not _RUN_RE.match(name):
        raise _err(422, "invalid_name", "Run name: a-z, 0-9, - or _ (max 40 chars).")
    if not 20 <= iters <= 5000:
        raise _err(422, "invalid_iters", "iters must be between 20 and 5000.")
    if not 1e-6 <= learning_rate <= 1e-3:
        raise _err(422, "invalid_lr", "learning_rate must be between 1e-6 and 1e-3.")
    try:
        texts = [str(t).strip() for t in json.loads(transcripts)]
    except Exception:
        raise _err(422, "invalid_transcripts", "transcripts must be a JSON array of strings.")
    files = [f for f in files if f.filename]
    if len(files) < 3:
        raise _err(422, "too_few_clips", "Upload at least 3 clips (10+ clips of 3-15 s each works much better).")
    if len(files) != len(texts) or not all(texts):
        raise _err(422, "transcript_mismatch", "Every clip needs exactly one non-empty transcript.")
    run_dir = LORA_DIR / "runs" / name
    with _train_lock:
        if _train_busy():
            raise _err(409, "training_busy", "A training job is already running.")
        if run_dir.exists():
            raise _err(409, "run_exists", f"Run '{name}' already exists - pick another name.")
        _train.clear()
        _train.update(status="preparing", run=name, iters=iters, queued=time.time())
    try:
        import soundfile as sf

        data_dir = run_dir / "data"
        data_dir.mkdir(parents=True)
        rows, total = [], 0.0
        for i, (f, t) in enumerate(zip(files, texts)):
            data = await f.read()
            if len(data) > MAX_UPLOAD_BYTES:
                raise _err(422, "file_too_large", f"{f.filename}: over {MAX_UPLOAD_BYTES // 1024 // 1024} MB.")
            wav = await asyncio.to_thread(decode_to_mono, data)
            dur = len(wav) / 48000
            if not 1.0 <= dur <= 40.0:
                raise _err(422, "bad_clip_length", f"{f.filename}: {dur:.1f}s - use clips of 1-40 s (3-15 s is ideal).")
            wp = data_dir / f"{i:04d}.wav"
            sf.write(str(wp), wav, 48000, subtype="PCM_16")
            rows.append({"audio": str(wp), "text": t, "duration": round(dur, 3)})
            total += dur
        manifest = run_dir / "train.jsonl"
        manifest.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        from voxcpm import resolve_model_path

        base = await asyncio.to_thread(resolve_model_path, MODEL_ID)
        cfg = {
            "pretrained_path": base, "train_manifest": str(manifest), "val_manifest": None,
            "sample_rate": 16000, "out_sample_rate": 48000,
            "batch_size": 2, "grad_accum_steps": 4, "num_workers": 2, "preprocessing_num_workers": 2,
            "num_iters": iters, "max_steps": iters, "log_interval": 5,
            "valid_interval": iters, "save_interval": max(50, min(500, iters // 2)),
            "learning_rate": learning_rate, "weight_decay": 0.01, "warmup_steps": max(5, min(100, iters // 10)),
            "max_batch_tokens": 8192, "max_grad_norm": 1.0,
            "save_path": str(run_dir / "checkpoints"), "tensorboard": str(run_dir / "tb"),
            "lambdas": {"loss/diff": 1.0, "loss/stop": 1.0},
            "lora": LORA_CFG,
        }
        cfg_path = run_dir / "config.yaml"
        cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")  # JSON is valid YAML
        (run_dir / "meta.json").write_text(json.dumps({"clips": len(rows), "audio_seconds": round(total, 1), "iters": iters, "lr": learning_rate, "created": int(time.time())}), encoding="utf-8")
    except Exception:
        shutil.rmtree(run_dir, ignore_errors=True)
        _train.clear()
        _train["status"] = "idle"
        raise
    log_path = run_dir / "train.log"
    _train.update(clips=len(rows), audio_seconds=round(total, 1), log_path=str(log_path), started=None, ended=None)
    threading.Thread(target=_train_thread, args=(name, cfg_path, log_path, iters), daemon=True).start()
    log.info("training '%s' started: %d clips, %.0fs audio, %d iters", name, len(rows), total, iters)
    return {"status": "started", "run": name, "clips": len(rows), "audio_seconds": round(total, 1)}


@app.post("/admin/train/stop")
async def train_stop(x_admin_key: Optional[str] = Header(None)):
    check_admin(x_admin_key)
    proc = _train.get("proc")
    if not _train_busy():
        raise _err(409, "not_training", "No training job is running.")
    _train["stop_requested"] = True
    if proc is not None and proc.poll() is None:
        import signal

        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)  # script saves a checkpoint on SIGTERM
    return {"status": "stopping"}


@app.delete("/admin/train/runs/{run}")
async def train_delete_run(run: str, x_admin_key: Optional[str] = Header(None)):
    check_admin(x_admin_key)
    if not _RUN_RE.match(run):
        raise _err(422, "invalid_name", "Bad run name.")
    if _train_busy() and _train.get("run") == run:
        raise _err(409, "training_busy", "Stop the job first.")
    used = [v.get("name", k) for k, v in _state["voices"].items() if (v.get("lora") or "").startswith(run + "/")]
    if used:
        raise _err(409, "adapter_in_use", f"Voices still use this adapter: {', '.join(used)}")
    rd = LORA_DIR / "runs" / run
    if not rd.exists():
        raise _err(404, "run_not_found", "No such run.")
    shutil.rmtree(rd, ignore_errors=True)
    if _train.get("run") == run:
        _train.clear()
        _train["status"] = "idle"
    return {"status": "ok"}


@app.get("/v1/loras")
async def loras(xi_api_key: Optional[str] = Header(None), authorization: Optional[str] = Header(None)):
    caller = _caller(xi_api_key, authorization)
    return {"loras": list_adapters() if caller["full"] else []}


@app.get("/health")
async def health():
    return {"status": "ok", "model_loaded": _state["model"] is not None or bool(_nano["ready"]), "builtin_loaded": _state["model"] is not None, "pending": _state["pending"], "max_queue": MAX_QUEUE, "training": _train_busy(), "fast_engine": {"enabled": NANO_ENABLED, "ready": bool(_nano["ready"])}}


if __name__ == "__main__":
    uvicorn.run(
        app,
        host=os.environ.get("GOONJ_HOST", "0.0.0.0"),
        port=int(os.environ.get("GOONJ_PORT", "8809")),
        log_level="info",
        timeout_keep_alive=120,
    )
