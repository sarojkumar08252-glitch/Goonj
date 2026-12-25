# Goonj — run it on another server / your own machine

Goonj = `eleven_server.py` (ElevenLabs-compatible API, port 8809) + `frontend/` (React UI, port 5173).

## What is NOT in git (bring it yourself)

| What | Why | How |
|---|---|---|
| `/root/.goonj_env` | API keys + admin key | `scripts/goonj_backup.sh --with-keys`, or create new keys (below) |
| `voices/store/` | saved voice recordings | `scripts/goonj_backup.sh` |
| `usage/usage.db` | request history | `scripts/goonj_backup.sh` |
| `lora/` | training data + trained adapters | `scripts/goonj_backup.sh` |

Rebuilt automatically (do not copy): `.venv/` (8–9 GB), `frontend/node_modules/`, the model weights
(`openbmb/VoxCPM2`, ~4.7 GB, downloaded on first start; needs internet and an NVIDIA GPU).

## 1. Back up (old server)

```bash
scripts/goonj_backup.sh --with-keys      # -> backups/goonj-backup-<time>.tar.gz  (contains SECRETS)
```
Leave out `--with-keys` to back up only voices/usage/lora. Keep the archive private; never put it on GitHub.
Copy it over: `scp root@OLD:/root/VoxCPM/backups/goonj-backup-*.tar.gz .`

## 2. Set up (new server)

```bash
git clone https://github.com/sarojkumar08252-glitch/Goonj.git && cd Goonj && git checkout mine
pip install uv && uv sync                       # python env (.venv)
# Node 20+ for the UI:  cd frontend && npm install
```

## 3. Restore, or create fresh keys

Restore (server must be stopped):
```bash
scripts/goonj_restore.sh /path/to/goonj-backup-XXXX.tar.gz
```
Or make a new `/root/.goonj_env` (chmod 600) — then update the key in the app that calls Goonj:
```
GOONJ_API_KEYS=app1=sk_<random>
GOONJ_ADMIN_KEY=adm_<random>
```
Random value: `python3 -c "import secrets;print(secrets.token_hex(24))"`

## 4. Start

```bash
./start_eleven.sh      # API  :8809 (first start downloads the model and compiles, ~2 min)
./start_ui.sh          # UI   :5173
```
`start_ui.sh` points at `/root/node/bin` for Node; edit `PATH` there if Node lives elsewhere.
The UI asks for the admin key on the Usage and Train pages (it is stored in the browser only).

## Notes
- Fine-tuning (Train page) takes the whole GPU: voice generation is off until it finishes.
- Both services are started with `nohup`; they do not survive a reboot until you add systemd units.
- Only train / clone voices that are yours or whose owner consented.

## API keys for users (self-service)

Anyone who can open the UI can create their own key on the **API keys** page (name + email; `POST /account/keys`).
The key is shown once and only its SHA-256 hash is stored in `usage/usage.db` (table `api_keys`, so the normal backup covers it).
Usage is tracked per key: users see their own on the same page (`GET /account/usage` with their key) and you see everyone's on the
**Usage** page ("API key owners": name, email, requests, characters, audio, Revoke/Restore).
Keys from `GOONJ_API_KEYS` keep working as before. Limits: `GOONJ_MAX_KEYS_PER_EMAIL` (3), `GOONJ_SIGNUPS_PER_IP_HOUR` (5).
**Voice access:** keys from `GOONJ_API_KEYS` (the UI, your apps) see and manage everything. A self-service key sees only the built-in sample voices
plus voices it created itself (max `GOONJ_MAX_VOICES_PER_KEY`, 5); it cannot see, use or delete anyone else's voices and cannot use LoRA adapters.
Voices without an owner (all voices created before this feature) are therefore private to the server's own keys.
`GOONJ_SIGNUP=0` closes sign-up. The email is **not verified** (no mail is sent), so treat it as a label, not proof.

## Fast engine (Nano-vLLM) — optional, 20x faster for many users at once

Goonj starts a second, batching engine ([Nano-vLLM-VoxCPM](https://pypi.org/project/nano-vllm-voxcpm/)) as a child process.
On an L4 it served 30 simultaneous requests in ~7 s instead of ~146 s. It needs torch ≥ 2.7, so it lives in its own virtualenv:

```bash
scripts/setup_nano.sh          # creates /root/nanovllm_trial/.venv (override with GOONJ_NANO_VENV)
```

- If that interpreter exists, `eleven_server.py` starts it on its own and `/health` shows `fast_engine.ready: true` (~30 s after start).
  Set `GOONJ_NANO_PY=/path/to/python` for another location, or `GOONJ_NANO=0` to switch it off.
- Used for normal generation (design, clone, ultimate clone, styles, script mode). **Falls back to the built-in model** for LoRA voices,
  while training runs, and if the engine ever crashes (it restarts itself). Denoise and Transcribe always use the built-in side.
- GPU memory: about 8 GB for the engine. While it is up the ~9 GB built-in model is **not kept loaded**: it loads on demand
  (LoRA voice, fallback, Denoise; first load after a restart can take ~90 s, later ones ~20 s) and is dropped again after
  `GOONJ_IDLE_UNLOAD_S` idle seconds (default 600; 0 = keep it). Whisper (~2 GB) is dropped with it. On a smaller GPU lower
  `GOONJ_NANO_GPU_UTIL` (default 0.38) or set `GOONJ_NANO=0` (then the built-in model loads at start as before).
- **Long text is cut into pieces** at sentence ends (about `GOONJ_CHUNK_CHARS`=160 characters; 0 = off) and the pieces are generated
  in parallel; script lines are generated in parallel too. A single very long generation tends to drop or truncate words, pieces don't.
- **Result cache**: the finished audio is kept in `usage/cache/` (`GOONJ_CACHE_MB`, default 512, 0 = off; `GOONJ_CACHE_DIR`).
  The same voice + text + settings + format is answered instantly, and identical requests arriving together share one generation.
  Requests with room ambience (random every time) and previews are never cached. Cached answers still count in usage.
- Training stops the engine first and starts it again afterwards, like the built-in model.
- Per-request `inference_timesteps` is fixed at engine start (`GOONJ_NANO_TIMESTEPS`, default 10) and `normalize` is not applied on this path.

## Cloning with a transcript

By default a voice is cloned from the recording alone: the transcript is stored but never sent to the model,
so it cannot be read out in the generated audio. To use it, send `use_transcript=true` together with
`prompt_text` (`/v1/voices/add` and `/v1/voices/preview`, or the switch in the Create voice dialog).
The server first transcribes the recording with Whisper and compares it with `prompt_text`; below
`GOONJ_TRANSCRIPT_MIN_MATCH` (default 0.85) the transcript is ignored and the response says why
(`transcript.message` on add, `x-transcript-*` headers on preview). Hindi must be in Devanagari to match.

## Run as services (start on boot, restart on crash)

    cp deploy/systemd/goonj-*.service /etc/systemd/system/
    systemctl daemon-reload && systemctl enable --now goonj-api goonj-ui

Logs: `journalctl -u goonj-api -f` or the Usage page. Do not also start `./start_eleven.sh` by hand while enabled.
Migrated 2026-12-24 to a new server: NVIDIA driver 580 (`apt install nvidia-driver-580`), `ffmpeg`, `python3.12-venv`,
Node 20 in /root/node, `uv sync` then `uv pip install -r <old freeze>` to pin torch 2.6.0+cu124, `scripts/setup_nano.sh`.

## Quality gate (opt-in)
Send `voice_settings.quality_gate=true` (Studio: Advanced > Quality check). Each spoken piece is transcribed with Whisper and compared to the text; below `GOONJ_GATE_MIN_MATCH` (0.92) it is redone on another seed, up to `quality_retries` (default `GOONJ_GATE_RETRIES`=2), keeping the best take. Slower (about 2-4x); off by default.

## Roman -> Devanagari and name greeting (opt-in)
`voice_settings.devanagari=true` writes Roman words in Devanagari before speaking (`translit_hi.py`: rules plus a dictionary of common names; markup like [pause] and (style) is untouched). `voice_settings.name_sentence=true` speaks a bare short text (<= 3 words) as "नमस्ते <name> जी।". Both are off by default and combine with `quality_gate`.
