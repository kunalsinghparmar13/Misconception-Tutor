# Humex backend

The server side of **Humo**, the 3D voice tutor on the Humex page (`UI and UX/code.html`).
It takes what the learner said or typed from the app, gets a hint-only reply from the Humex LLM,
has a reviewer check that reply, and sends it back for the 3D avatar to speak.

## How a message travels

```
 Learner speaks or types
        │  (browser speech recognition turns voice into text)
        ▼
 Humex page  ── POST /api/humex/chat ─────────────────────────►  Humex backend (this folder)
 UI and UX/code.js   {message, history, language, subject}        routes.py
                                                                    1. clean the text, check sign-in,
                                                                       block prompt injection
                                                                    2. ask the Humex LLM ───────────────►  model server (GPU)
                                                                       coach: one hint or question         LLM/serve/model_server.py
                                                                       reviewer: is it correct? does it    + LLM/humex adapter
                                                                       give away the answer? rewrite if    (Qwen3.5-4B)
                                                                       needed  ◄──────────────────────────
                                                                    3. safety net: never the answer
 Humex page  ◄────────────── {reply, review} ──────────────────────
        │
        ▼
 The 3D avatar speaks the reply (studio voice from /api/humex/tts when set up, otherwise the browser's own voice)
```

## Files

| File | What it does |
|---|---|
| `routes.py` | The HTTP routes: `POST /api/humex/chat` and `GET /api/humex/health` |
| `tts.py` | Humo's studio voice: `POST /api/humex/tts` and `GET /api/humex/voice-health` (ElevenLabs, key stays on the server) |
| `model.py` | The link to the Humex LLM: Humo's own model server, or the app's shared one |
| `config.py` | Settings read from environment variables |
| `server.py` | Runs only the Humex backend, if you want to host it separately |
| `../../LLM/tutor_agents/humex.py` | The coach and reviewer that write and check each reply |
| `../../LLM/humex/` | The fine-tuned Qwen3.5-4B adapter |

## API

**`POST /api/humex/chat`** (needs a signed-in user unless `AUTH_REQUIRED=0`)

```json
{
  "message": "What is 1/4 + 1/6? I got 2/10",
  "history": [{"role": "user", "content": "..."}, {"role": "assistant", "content": "..."}],
  "language": "en",
  "subject": ""
}
```

Reply:

```json
{
  "status": "ok",
  "reply": "Nice try! Adding tops and bottoms only works when the pieces are the same size. What number could both 4 and 6 divide into evenly?",
  "review": {"verdict": "REVISED", "revised": true, "issues": ["says the answer 5/12"], "checks": [...]},
  "hint_level": 1
}
```

`review.verdict` is `PASS` (the coach's reply was fine), `REVISED` (the reviewer rewrote it) or `FALLBACK`
(every model reply gave the answer away, so a safe built-in hint was used). Other statuses:
`refused_injection` (200, with a polite reply), `model_unavailable` (503), busy (429).

**`GET /api/humex/health`** (public): `{"ready": true, "configured": true, "reachable": true, "model": "humex-qwen35-4b", "dedicated_model": true}`.
It never reveals the model server's address.

## Running it

**1. Start the model server on a GPU** (a Kaggle notebook with a T4, Modal, or your own GPU PC):

```bash
python LLM/serve/model_server.py          # loads LLM/humex by default, serves on :8001
```

Expose it with a tunnel (for example Cloudflare) and set `MODEL_SERVER_TOKEN` so only your app can call it.

**2. Point the app at it.** Either give Humo its own model server:

```bash
export HUMEX_MODEL_URL=https://<your-tunnel>
export HUMEX_MODEL_TOKEN=<the MODEL_SERVER_TOKEN you set>
```

or leave those unset and Humo shares the app's model (`LLM_BACKEND_URL` / `LLM_BACKEND_TOKEN`).

**3. Start the app**, which already includes the Humex backend:

```bash
./scripts/run_local.sh                    # http://localhost:8000, Humex page at /code.html
```

To host only the Humex API somewhere else: `PYTHONPATH=src:. .venv/bin/python -m backend.humex.server` (port 8002).

| Variable | Default | Meaning |
|---|---|---|
| `HUMEX_MODEL_URL` | unset | Humo's own model server; unset means share `LLM_BACKEND_URL` |
| `HUMEX_MODEL_TOKEN` | unset | bearer token for that server |
| `HUMEX_MODEL_NAME` | from the adapter | label sent as the OpenAI `model` field |
| `HUMEX_MAX_CONCURRENT` | `2` | replies generated at once (one GPU: keep it small) |
| `AUTH_REQUIRED` | `1` | `0` lets anyone chat without signing in (local testing only) |

Without any model, the page still works in a small guided demo mode and shows "Humo's model is offline".

## Studio voice (ElevenLabs)

Humo speaks with a designed male voice (warm, medium-deep, Hindi, Indian English and Hinglish in one voice identity).
The audio is made on **your server**, so the ElevenLabs key never reaches the browser.

```
 Humex page ── GET  /api/humex/voice-health ──►  {"ready": true|false}   (checks the environment only, no ElevenLabs call)
 ex/voice.js ── POST /api/humex/tts ──────────►  tts.py ── ElevenLabs text-to-speech stream ──► audio/mpeg
                {text, language, tier, previous_text?, next_text?}
```

Turn it on:

```bash
pip install -r requirements.txt           # includes the elevenlabs SDK
export ELEVENLABS_API_KEY=<your key>      # server side only; never put it in a page or a .env that is served
./scripts/run_local.sh
```

Open `GET /api/humex/voice-health`: `"ready": true` means a key is set and Humo will try the studio voice. If it is
`false` (no key), the page quietly uses the browser's own voice and says so on the voice deck. Health only looks at the
environment, so playing one reply is the real test: a refused key, a missing `elevenlabs` package or an ElevenLabs limit
shows a short notice on the page ("Studio voice is unavailable right now. Using the browser voice.") and the reply is
spoken by the browser instead. The server log has the reason.

| Variable | Default | Meaning |
|---|---|---|
| `ELEVENLABS_API_KEY` | unset | required; without it `/api/humex/tts` answers 503 and the page uses the browser voice |
| `ELEVENLABS_VOICE_ID` | "Humo" (`9EoH9ooaSSC2JP4JQdwi`), a young, friendly Indian tutor voice made with ElevenLabs Voice Design. It works on a free key, but only a key from the same ElevenLabs account; with another account's key use a built-in voice such as "Brian" (`nPczCjzI2devNBz1zQrb`) | the ElevenLabs voice to speak with. Library voices such as "Mayur - Clear Indian English Narrator" (`9IAi5SvX5bAamiDIdLdI`) need a paid ElevenLabs plan: a free key gets "paid_plan_required" and Humo falls back to the browser voice |
| `ELEVENLABS_MODEL_FAST` | `eleven_flash_v2_5` | short replies (300 characters or fewer): quickest start |
| `ELEVENLABS_MODEL_QUALITY` | `eleven_multilingual_v2` | longer replies, and anything where steadiness matters more than speed |
| `ELEVENLABS_STABILITY` / `_SIMILARITY` / `_STYLE` / `_SPEED` | `0.5` / `0.8` / `0.15` / `1.0` | voice settings |
| `HUMEX_TTS_MAX_CONCURRENT` | `3` | speech requests at once; more get `429 voice_busy` |

Behaviour worth knowing:

- Each request is one chunk of at most 1000 characters. The page sends the first sentence alone (fast start), then groups
  of about 220 characters, with the neighbouring text so the voice stays steady across chunks. Replaying a reply uses the
  audio already in the browser, so it makes no new requests (and spends no credits).
- `/api/humex/tts` needs a signed-in user (unless `AUTH_REQUIRED=0`) and counts toward the heavy-endpoint rate limit
  (40 a minute per IP, shared with chat). `/api/humex/voice-health` is public and reveals nothing but `ready`.
- The `language` field is `hi`, `en` or `auto`. `auto` (Hinglish and mixed replies) sends no language code, so
  ElevenLabs reads the text as written. The page decides the language once per reply, never mid-reply.
- Credits: ElevenLabs bills roughly one credit per character on both models on the free plan (10,000 a month there).
  Voice off on the deck makes no requests at all.
- Errors map to clear statuses: `503 voice_unavailable` (not set up, or upstream trouble), `502 voice_unauthorized`
  (the key was refused), `429 voice_rate_limited` (ElevenLabs limit) and `429 voice_busy` (too many at once). On any of
  them the page tells the learner and carries on in the browser voice.
- The route is covered by `tests/test_humex_tts.py` using a fake ElevenLabs client, which checks our code (validation,
  models, language codes, error mapping, sign-in, key never leaving the server) but not how the real voice sounds.
  Listen to a few replies in Hindi, English and Hinglish with your own key before relying on it.
