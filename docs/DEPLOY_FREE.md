# Deploying Misconception Tutor for free

The app is two separate pieces, and they are hosted separately:

| Piece | What it is | Needs a GPU? | Where to host free |
|---|---|---|---|
| **Web app** | Flask + the UI (`Dockerfile`, `render.yaml`) | No | Render free web service |
| **Model server** | The fine-tuned Gemma and Humex adapters behind an OpenAI-style API (`LLM/serve/model_server.py`) | Yes | Your own GPU PC (the home PC), reached over Tailscale or a tunnel |

The app never loads the model itself in production. It calls `LLM_BACKEND_URL`. If the model is unreachable,
the app answers **503 "model offline"**; it does not make up canned text.

## 1. Host the models (home GPU PC)

Both models run on one Windows PC with an NVIDIA GPU: Gemma on port 8001, Humex on port 8002.
The full steps are in [`deploy/home-pc/README.md`](../deploy/home-pc/README.md). In short:

```
git pull
git lfs pull
powershell -ExecutionPolicy Bypass -File deploy\home-pc\start-models.ps1
```

`start-models.ps1` loads every adapter (main and extra) and runs both servers in the background, so closing the
terminal does not stop them. `install-autostart.ps1` starts them again at sign-in, and `stop-models.ps1` stops them.
Point the app's `LLM_BACKEND_URL` / `HUMEX_MODEL_URL` at the PC's address (for example its Tailscale IP) and set the
matching tokens.

If the PC is off or asleep, the app has no model and answers 503 until it is back.

### Not recommended
- **Hugging Face Docker Spaces with GPU**: paid. **ZeroGPU**: small daily quota and a different programming model.
- **CPU-only hosting** (Render, HF CPU Space): the 4-bit models need a GPU.

## 2. Host the web app (Render free)
1. Push the repo to GitHub, then on render.com choose **New -> Blueprint** and select it (`render.yaml` is included).
2. Set the secret env vars: `LLM_BACKEND_URL`, `LLM_BACKEND_TOKEN` and `SUPABASE_SECRET_KEY`. `ADMIN_TOKEN` is generated for you.
3. Open the `/api/health` URL. `"loaded": true` means the app can reach your model.

Render's free tier sleeps after idle (about 30-60 s wake-up). Any Docker host works too: `docker compose up --build`.

**Where learner data lives.** The app reads and writes a SQLite file inside the container, and free hosts (Render,
Koyeb, Cloud Run) throw that file away on every restart, redeploy and wake from sleep. With `SUPABASE_SECRET_KEY`
set, every change a signed-in learner makes (answers, practice, mastery, XP, streaks, daily challenges, explain-back,
tutor sessions, notifications and issued practice keys) is also copied to the Supabase table `learner_records`
within a few seconds, and is put back into SQLite on that learner's first request after a restart
(`backend/cloud_sync.py`). Apply the migration `supabase/migrations/20261216120000_learner_records.sql` first.
Without the key, progress is local only and the app logs a warning at start-up in production.

## 3. Environment variables

| Variable | Where | Meaning |
|---|---|---|
| `LLM_BACKEND_URL` | app | Base URL of the model server (no trailing path) |
| `LLM_BACKEND_TOKEN` | app | Must equal the model server's `MODEL_SERVER_TOKEN` |
| `MODEL_SERVER_TOKEN` | model server | Bearer token required on `/v1/*` |
| `LLM_ADAPTER_PATH` / `LLM_ADAPTER_ID` | model server | Local folder or Hub id of the adapter |
| `LLM_ONLY_MODEL` | app | Default on: 503 instead of canned text |
| `LLM_PIPELINE` | app | `0` turns the 4-agent pipeline off |
| `TUTOR_MAX_CONCURRENT` | app | Simultaneous tutor requests (default 2) |
| `TUTOR_FAST` | app | Default `1`: short outputs, 3 practice problems, no retry or model self-review (about 3 model calls). `0` = full depth, much slower on a free T4 |
| `TUTOR_CACHE` | app | Default `1`: identical questions are replayed instantly. `0` turns it off |
| `PRACTICE_COUNT` | app | Practice problems per answer (default 3 in fast mode, else 6) |
| `LLM_BACKEND_TIMEOUT` | app | Seconds to wait for the model (default 180) |
| `LLM_LOCAL_MODEL` | app | `1` loads the model inside the app (GPU host only) |
| `ADMIN_TOKEN`, `APP_ENV` | app | `APP_ENV=production` hardens defaults and refuses to start unless `ADMIN_TOKEN` is at least 16 characters (Render generates one; for Docker put it in `.env`) |
| `SUPABASE_SECRET_KEY` | app | Server key for Supabase writes: graded scores and the copy of every signed-in learner's data that survives restarts. Without it progress is local only |
| `TRUST_PROXY_HOPS` | app | Proxies in front of the app (default 1, max 3); used for rate limits and admin checks |
| `TUTOR_DB_PATH` | app | Local SQLite file (a working copy; Supabase keeps the durable one when the key is set) |
| `BKT_DECAY_TAU_DAYS` | app | Forgetting curve for mastery in days (default 30, `0` = off) |

## 4. Troubleshooting
- Banner says "model offline": the PC is off, asleep, or its models stopped. Run `start-models.ps1` again.
- 401 from the model: `LLM_BACKEND_TOKEN` differs from `MODEL_SERVER_TOKEN`.
- Slow first answer: the four agents make several model calls, so a full answer takes several seconds.

## 5. Deploy the web app on any free Docker host

The image reads `PORT` from the host, so the same `Dockerfile` works unchanged on Render, Koyeb, Fly.io, Google Cloud Run
and Railway (free tiers and limits change - check each). On every host you only set the variables in `.env.example`:
`LLM_BACKEND_URL`, `LLM_BACKEND_TOKEN`, `ADMIN_TOKEN` (16+ characters, required) and `SUPABASE_SECRET_KEY`
(plus `APP_ENV=production`, `LLM_ONLY_MODEL=1`).

- **Render:** New -> Blueprint -> pick this repo (uses `render.yaml`), then paste the two model values when asked.
- **Anywhere else:** create a web service from the GitHub repo using the `Dockerfile`, set the health check path to `/api/health`,
  add the variables above.
- **Your own computer:** `cp .env.example .env`, fill it in, then `docker compose up --build`.

If the PC's address changes, update `LLM_BACKEND_URL` / `HUMEX_MODEL_URL` on your host.

## 6. Run everything on your own computer (no deploy)

```bash
export LLM_BACKEND_URL=http://<your-pc-address>:8001   # the home GPU PC
export LLM_BACKEND_TOKEN=<its token>
./scripts/run_local.sh        # then open http://localhost:8000
```
The script creates a virtual environment, installs the requirements and starts the app on `127.0.0.1:8000` only.
The models still need a GPU. A MacBook cannot run the current Unsloth/bitsandbytes build, so on a Mac the
models stay on the home PC.
