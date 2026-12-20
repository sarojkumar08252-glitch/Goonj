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
