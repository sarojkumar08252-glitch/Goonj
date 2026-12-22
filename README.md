# Goonj

A voice studio built on [VoxCPM2](https://huggingface.co/openbmb/VoxCPM2): design or clone a voice, save it once,
generate speech from text, and (optionally) fine-tune a voice with LoRA.

- **API** — `eleven_server.py`, ElevenLabs-compatible (`/v1/text-to-speech/{voice_id}`, `/v1/voices/add`, …) on port **8809**.
  Point an app that calls ElevenLabs at this server and send `xi-api-key`.
- **UI** — `frontend/` (React + shadcn) on port **5173**: Studio, Voices, Train, Usage, API.
- **API keys** — people create their own key (name + email) on the API keys page; usage is tracked per key (see `DEPLOY.md`).
- **Script markup** — `[pause 0.5]`, `<break time="1s" />`, `[fade 2]` (the line before it fades out over 2 s), and a leading `(style)` per line. `voice_settings.fade_out` (seconds) fades the end of the whole audio.
- **Monitoring** — per-API-key request counts, errors and latency (SQLite, `usage/usage.db`).

Only use voices that are yours or whose owner has agreed.

## Quick start

```bash
uv sync                                   # Python env
(cd frontend && npm install)              # UI deps
# create /root/.goonj_env with GOONJ_API_KEYS=app1=sk_... and GOONJ_ADMIN_KEY=adm_...  (see DEPLOY.md)
./start_eleven.sh                         # API  :8809
./start_ui.sh                             # UI   :5173
```

## More
- **[DEPLOY.md](DEPLOY.md)** — moving to another server / machine, and what is *not* in git (keys, saved voices, usage, LoRA adapters).
- `scripts/goonj_backup.sh` / `scripts/goonj_restore.sh` — back up and restore that data.
- `scripts/train_voxcpm_finetune.py` + `conf/` — the underlying LoRA training script (the Train page drives it).
