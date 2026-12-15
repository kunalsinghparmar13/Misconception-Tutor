---
title: Misconception Tutor
emoji: 🎓
colorFrom: indigo
colorTo: purple
sdk: docker
app_port: 8000
pinned: false
---

# Misconception Tutor — AI That Teaches

**A Socratic tutor that finds the real cognitive reason you're stuck. Reviewed student interactions are saved as training data for the next fine-tune, which is run by hand on Kaggle and must pass a benchmark gate before it is used.**

*Built for Theme 5: AI That Teaches, Problem 8 at the IIT Bombay Techfest (Perceptron Hackathon).*

**Live app:** https://misconception-tutor-woul.onrender.com (sign up to use the tutor, Humo and the progress check at `/study`).
The web app runs on Render's free plan, so the first visit after about 15 idle minutes takes 30–60 seconds to wake.
The two fine-tuned models run on our own GPU PC; while it is off, the tutor and Humo answer "model offline".

---

## 🎯 Targeted Practice Loop

After each diagnosis, the tutor creates **six targeted practice questions** for the same
subject: math mistakes produce exact-fraction questions, while Python mistakes produce
repairable code snippets. Each submitted practice answer is stored by learner and
misconception so the profile can show whether that error type is improving across sessions.

The loop is available through `/api/llm/answer` (`practice_set`), `/api/practice/submit`,
and `/api/practice/progress`.

## 🌟 Overview: Integrating All Three Pillars

This application seamlessly integrates all three core pillars into a single, cohesive web application:

1. **The Math & Cognitive Engine (`backend/`)**:
   - Exact rational fraction parser supporting fractions (`5/12`), mixed numbers (`1 1/2`), decimals (`0.5`), and integers.
   - Formalization of the 5 canonical cognitive buggy rules from Brown & Burton (1978):
     - **M1**: Add Across (adds tops and bottoms directly)
     - **M2**: Tops Add, Bottoms Multiply
     - **M3**: Common denominator found, numerators not scaled
     - **M4**: Multiply straight across when dividing (forgets reciprocal)
     - **M5**: Inverts the dividend (1st fraction) instead of divisor (2nd fraction)
   - 30 hand-verified benchmark problems (20 addition, 10 division).
   - Collision-free targeted problem generator enforcing the **3 Strict Mathematical Checks** (target bug $\neq$ correct, target bug $\neq$ other bugs, zero collision).
   - SQLite tracking database with Write-Ahead Logging (`WAL` mode) and incremental **Bayesian Knowledge Tracing (Corbett & Anderson 1995)**.

2. **The Sikora AI interface (`UI and UX/`)**:
   - `index.html`: the Sikora AI learning space (DM Sans / Manrope / DM Mono, interactive water background, subject cards for Mathematics and Python, starter prompts, and a bottom composer).
   - `app.js`: connects the composer to the four-agent tutor (`/api/tutor/stream`) and renders each agent's result (explanation, correct answer, practice rounds, review) as it arrives; the header pill shows whether the model is online.
   - `tutor.css`: styles for the tutor's result cards, built on the page's own colour tokens.

3. **The LLM and training-data pipeline (`LLM/`)**:
   - Loaded and managed by `backend/llm_engine.py`.
   - Serves fine-tuned LoRA adapters: Gemma 4 E4B (`LLM/`, and the retrained `LLM/gemma-v2/`) and Qwen3.5-4B for Humo (`LLM/humex/`, `LLM/humex-v6/`). See [LLM/MODELS.md](LLM/MODELS.md).
   - Automatically logs every student attempt, diagnostic explanation, and feedback rating into `LLM/data/continuous_training_dataset.jsonl` formatted for instruction fine-tuning.
   - Collects reviewer-approved interactions as a dataset for a future fine-tune. Training runs offline (`LLM/train/`); the app itself never trains the model.

---

## 🚀 Quick Start & Deployment Guide (For Team Members)

### Option A: Direct Local Setup (Fastest for Development)

```bash
# 1. Clone the repository
git clone https://github.com/kunalsinghparmar13/Misconception-Tutor.git
cd Misconception-Tutor

# 2. Create and activate a virtual environment
python3 -m venv .venv
source .venv/bin/activate          # On Windows: .venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Launch the web application
PYTHONPATH=src:.:LLM python3 -m backend.api
```
Open **`http://localhost:8000`** in your browser and create an account on the sign-in page.

On macOS/Linux, steps 2-4 are one command: `./scripts/run_local.sh`.

**To get tutor answers**, the app needs the model server address. Ask the project owner for the two values and save
them in a file named `.env.kaggle` in the project folder (it is git-ignored, so it is never committed):
```
LLM_BACKEND_URL=https://...
LLM_BACKEND_TOKEN=...
```
Without it, the app still runs (sign-in, library, practice, progress) and the header shows the tutor as offline.

### The four-agent tutor

Every answer comes from **the fine-tuned Gemma adapter** (first trained in `LLM/tutor-project.ipynb`, retrained with `LLM/train/retrain_gemma.py`; see [LLM/MODELS.md](LLM/MODELS.md)), split into four agents in
[`LLM/tutor_agents/`](LLM/tutor_agents):

1. **Explainer** - why the answer is wrong and why the mistake happens.
2. **Solver** - the correct maths answer or corrected code, checked with exact arithmetic or by running the code in a sandbox
   (one automatic revision if the check fails).
3. **Practice generator** - new problems targeting the same misconception; items proven wrong are dropped, and the server
   keeps the answers so grading never trusts the browser.
4. **Reviewer** - deterministic checks decide pass/fail; the model's critique is advisory. Only reviewer-approved
   answers are logged as future training data.

The agents are wired together as a [LangGraph](https://github.com/langchain-ai/langgraph) graph in
[`LLM/tutor_agents/graph.py`](LLM/tutor_agents/graph.py):

```
ground -> explainer -> solver --(exact check fails, revisions left)--> revise --+
                                  \                                    ^        |
                                   \                                   +--------+
                                    +--(passes / no revisions left)--> solved -> practice -> reviewer -> finish
```

Each node streams the progress events the page shows; a model failure in the explainer or solver ends the graph early with an
`error` event. `TUTOR_FAST=0` allows one revision (fast mode allows none); set `max_revisions` on `TutorPipeline` to allow more.

### Learning from learners' questions

The model keeps improving on real questions, without forgetting its original training (continued fine-tuning):

1. **Collect** - each reviewer-approved answer is saved, with the learner's question, to the Supabase table
   `training_examples` (server-side only; set `SUPABASE_SECRET_KEY` in `.env`). The page's 👍/👎 rating is attached.
2. **Export** - `python scripts/export_user_training_data.py --mark-exported` keeps only approved, exactly-verified,
   not-👎 examples that don't contradict a correct learner, drops user ids, and writes `LLM/data/user_training.jsonl`
   (git-ignored) in the training notebook's format.
3. **Continue training on Kaggle** - attach your current adapter, `user_training.jsonl` and (optional) the original
   `llm_train.jsonl`, then run `LLM/train/continue_training.py`. It starts from your adapter, mixes in 3 original examples
   per learner example so old skills stay, trains at `2e-5`, and reports held-out loss before/after.
4. **Serve** the new adapter: copy it to the PC's `LLM\\` folder, add it in `deploy/home-pc/start-models.ps1`, and restart the models.

Endpoints: `POST /api/tutor` (JSON), `POST /api/tutor/stream` (NDJSON, one event per agent), `POST /api/practice/submit`,
`GET /api/health`. If the model is unreachable the app returns 503, never canned text.

The model runs as a separate server (`LLM/serve/model_server.py`, OpenAI-compatible). **See [`docs/DEPLOY_FREE.md`](docs/DEPLOY_FREE.md)
for how to host it for free and deploy the app.**

```bash
# Run the app locally against a model server
export LLM_BACKEND_URL=http://127.0.0.1:8001 LLM_BACKEND_TOKEN=dev
MODEL_SERVER_TOKEN=dev LLM_ADAPTER_PATH=LLM python -m serve.model_server   # GPU machine, run inside LLM/
PYTHONPATH=src:.:LLM python3 -m backend.api
```

For UI/dev work without a GPU: `MODEL_BACKEND=stub` starts the model server with canned replies (not for real use).

---

### Docker

```bash
docker compose up --build
```
Binds to `http://localhost:8000`. Set `LLM_BACKEND_URL` / `LLM_BACKEND_TOKEN` in your environment first.

---

## 🧪 Automated Test Suite

```bash
PYTHONPATH=src:.:LLM pytest -q --ignore=tests/e2e      # unit, API, security and database-policy tests
PYTHONPATH=src:.:LLM pytest -q tests/e2e               # browser tests (needs: pip install playwright && python -m playwright install chromium)
```
Covers the maths engine, buggy rules, BKT, the sandbox (including escape attempts), sign-in and ownership on every
API route, server-side grading, XP idempotency, the four agents (with a fake model), translation that keeps maths
intact, the model server and the API. `tests/test_rls_migrations.py` applies every Supabase migration to a
throwaway PostgreSQL and checks the Row Level Security policies as real learners; it needs PostgreSQL's server
binaries and is skipped without them (as root, set `PG_TEST_USER` to an unprivileged account).
Real-GPU inference with the adapter and the Modal deployment are **not** covered by the tests.

For offline development, `AUTH_REQUIRED=0` gives each browser an anonymous learner id in a signed cookie
(set `SECRET_KEY` to keep it across restarts). The server refuses `AUTH_REQUIRED=0` when `APP_ENV=production`.

---

## 🧭 System Architecture & Data Flow

```
   ┌─────────────────────────────────────────────────────────────┐
   │                    Approved UI & UX                         │
   │  (Diagnostic Practice · Socratic Tutor · Training Hub · BKT)│
   └──────────────┬───────────────────────────────▲──────────────┘
                  │                               │
                  │ HTTP REST API                 │ Real-time Feedback
                  ▼                               │
   ┌──────────────────────────────────────────────┴──────────────┐
   │                  Flask Backend Engine                       │
   │  - /api/diagnose            - /api/llm/answer               │
   │  - /api/problems/next       - /api/llm/train/status         │
   │  - /api/learner/profile     - /api/llm/dataset/export       │
   └──────┬───────────────────────────────┬──────────────────────┘
          │                               │
          ▼                               ▼
   ┌─────────────────────────┐    ┌──────────────────────────────┐
   │   Math & BKT Engine     │    │   LLM Engine & Dataset       │
   │ - Rational Parser       │    │ - Socratic Gemma LoRA Engine │
   │ - Brown & Burton Rules  │    │ - Continuous Dataset Logger  │
   │ - 3 Strict Checks       │    │ - Verified-answer filter     │
   │ - SQLite WAL & BKT      │    │ - (training runs offline)    │
   └─────────────────────────┘    └──────────────────────────────┘
```

---

## 🎯 How It Works: Misconceptions as "Buggy Rules"

A math misconception behaves like an algorithmic bug in a student's mental model. When evaluated, it generates a predictable wrong answer:

| ID | Misconception | Example Problem | Student Buggy Answer | Correct Answer | Cognitive Replay |
|---|---|---|---|---|---|
| **M1** | Add Across | $1/4 + 1/6$ | $2/10 = 1/5$ | $5/12$ | $(1+1)/(4+6) = 2/10 = 1/5$ |
| **M2** | Tops Add, Bottoms Mult | $1/4 + 1/6$ | $2/24 = 1/12$ | $5/12$ | $(1+1)/(4 \times 6) = 2/24 = 1/12$ |
| **M3** | Denom found, tops unscaled | $1/4 + 1/6$ | $2/12 = 1/6$ | $5/12$ | $(1+1)/\text{lcm}(4,6) = 2/12 = 1/6$ |
| **M4** | Mult across on division | $1/2 \div 1/4$ | $1/8$ | $2$ | $(1 \times 1)/(2 \times 4) = 1/8$ |
| **M5** | Invert dividend instead of divisor | $1/2 \div 1/4$ | $1/2$ | $2$ | $(2/1) \times (1/4) = 2/4 = 1/2$ |

### 🔒 The 3 Strict Checks (Core Mathematical Invariants)
Whenever a problem is generated, it enforces:
1. $\text{target\_bug\_answer} \neq \text{correct}$ (Bug genuinely causes an error).
2. $\text{target\_bug\_answer} \notin \text{other\_bugs}$ (No two bugs produce colliding answers).
3. Exact fraction arithmetic verification (Zero hallucination).

### 🎲 When one answer fits two rules: posterior and probing (`backend/diagnosis.py`)
Generated practice problems avoid collisions, but a learner's own question may not: $1/2 + 1/3 = 2/6$ fits both
M2 and M3. So the tutor does not name one rule from one answer. It keeps a **posterior** (a probability for every
rule, plus "correct" and "other") and updates it with Bayes' rule after each answer. To choose the next question it
scores candidate problems by **expected information gain**, the drop in uncertainty the answer should bring, and
asks the one that best separates the likely rules (after "2/6" it asks something like $1/2 + 2/4$, where M2 gives
$3/8$ and M3 gives $3/4$).
- `GET /api/diagnosis/posterior` gives the learner's posterior; `/api/diagnose` replies include it and every
  candidate rule; `GET /api/problems/next?strategy=probe` picks the most informative question.
- The answer model's numbers (an 80% rule-follow rate, 10% slips) are stated assumptions, not fitted values.

**Confusion-matrix evaluation** (`LLM/eval/confusion/run_confusion.py`, results in `results.json`): 150 simulated
learners per rule, each following their rule 85% of the time.

| Classifier | Addition | Division |
|---|---|---|
| Old: first rule matching the first answer | 79.6% | 85.7% |
| Posterior after 3 random questions | 96.2% | 97.3% |
| Posterior after 3 information-gain questions | **97.4%** | 97.2% |

The old method's main confusion was M3 learners labelled M2 (35 of 150), the overlap above. These are simulated
learners, so they show the classifier can separate the rules, not how real students behave.

### 🐍 Python: diagnosis from the run, and practice templates
- `backend/python_diagnosis.py` names the Python misconception from what running the code actually did (the
  exception, its line, the output against the expected output) plus the code's shape: a `RecursionError` with no
  `if ... return` before the self-call is a missing base case, wrong output with a list default is a shared mutable
  default, and so on. Practice grading and the tutor's verified facts both use it.
- Python practice now comes mostly from **templates** (`practice_lab.python_from_template`): names, numbers and
  shapes change each time. The expected output is computed by running the reference solution in the sandbox, so it
  is never typed by hand; tests check that the solution passes and the starter code shows the target mistake.

### 📋 Pre/post study with transfer items (`backend/study.py`)
`POST /api/study/test {"phase": "pre"|"post"}` gives 6 fresh items: 4 like the practice, plus 2 **transfer** items
(a word problem, and a subtraction with unlike denominators). Answers are graded on the server with no feedback
during the test, and each wrong answer is labelled with its buggy rule. `GET /api/study/me` shows a learner's pre
and post scores; `GET /api/study/report` (admin) gives the mean change with a 95% interval and Hake's normalised
gain. No study has been run yet, so there are **no results to report**; the report states that it has no control
group and that small groups give wide intervals.

---

## 🧠 Training Data Loop

When users interact with the Misconception Tutor:
1. **Capture**: Every problem attempted, misconception diagnosed, or freeform question asked is converted into a structured instruction-tuning pair.
2. **Quality Tagging**: Samples are annotated with verified math labels, misconception IDs, and user feedback ratings (`👍 Helpful` / `👎 Needs work`).
3. **Offline fine-tuning**: the app does not train. Real retraining runs on Kaggle or the home PC (`LLM/train/retrain_gemma.py`,
   `deploy/home-pc/train-on-pc.ps1`) with a held-out split, early stopping and general-data replay. A new adapter
   replaces the live one only if it passes the 400-question benchmark gate. Results: [LLM/MODELS.md](LLM/MODELS.md).
   `GET /api/llm/train/status` reports that training is offline.
4. **Export**: Hackathon judges can export the entire collected dataset with one click in `.jsonl` or `.csv` format.

---

## 📊 Bayesian Knowledge Tracing (BKT) Math

The backend continuously tracks student latent mastery $P(L_t)$ for each concept using Corbett & Anderson (1995):

- **When Correct:**
  $$P(L_t \mid \text{Correct}) = \frac{P(L_{t-1}) \cdot (1 - P(S))}{P(L_{t-1}) \cdot (1 - P(S)) + (1 - P(L_{t-1})) \cdot P(G)}$$
- **When Incorrect:**
  $$P(L_t \mid \text{Incorrect}) = \frac{P(L_{t-1}) \cdot P(S)}{P(L_{t-1}) \cdot P(S) + (1 - P(L_{t-1})) \cdot (1 - P(G))}$$
- **Mastery Transition:**
  $$P(L_{t+1}) = P(L_t \mid \text{obs}) + (1 - P(L_t \mid \text{obs})) \cdot P(T)$$

---

## 📁 Repository Structure

```
Misconception-Tutor/
├── backend/
│   ├── api.py               # Unified Flask API serving UI, math, and LLM routes
│   ├── backend_code.py      # Rational arithmetic, M1-M5 bugs, generator, SQLite BKT
│   ├── python_debugger.py   # Python AST compiler, error locator & Socratic fixer
│   ├── general_solver.py    # Arbitrary linear/quadratic equations & word problem solver
│   ├── llm_engine.py        # Socratic dual-mode engine & continuous dataset logger
│   ├── tools.py             # Agentic math and code execution tools
│   ├── security/            # ECC OWASP Prompt Injection Guard & Input Sanitizers
│   │   ├── guard.py         # 8 OWASP injection signatures & jailbreak detector
│   │   ├── sanitizer.py     # Path traversal, null byte & bounded payload sanitizer
│   │   └── middleware.py    # Security HTTP headers & IP rate limiting (120 req/min)
│   └── memory/
│       └── lifecycle.py     # Student session memory & cognitive intent tracking
├── src/llm/                 # ECC Multi-Provider LLM Harness (Ollama, Claude, OpenAI)
├── UI and UX/
│   ├── index.html           # Sikora AI interface
│   ├── app.js               # Connects the composer to the four-agent tutor
│   └── tutor.css            # Styles for the tutor's result cards
├── LLM/
│   ├── adapter_config.json  # PEFT LoRA configuration
│   ├── checkpoint-1083/     # Latest fine-tuned checkpoint (Loss: 0.1710)
│   ├── checkpoint-1043/     # Fine-tuning checkpoint 1043
│   ├── checkpoint-1003/     # Fine-tuning checkpoint 1003
│   ├── checkpoint-*/        # Small config stubs of old runs; checkpoint-500 and -923 were archived (see LLM/MODELS.md)
│   └── data/
│       └── continuous_training_dataset.jsonl # Auto-collected training dataset
├── tests/
│   ├── test_misconception_tutor.py # Math engine & BKT tests
│   ├── test_ecc_enterprise.py      # OWASP security, rate limiter, headers
│   ├── test_python_and_solver.py   # Python debugger & equation solver tests
│   ├── test_builder.py             # ECC PromptBuilder unit tests
│   ├── test_executor.py            # ECC tool execution unit tests
│   └── test_types.py               # Core typing & provider unit tests
├── Dockerfile               # Production container with zero-credit-card HF Spaces support
├── docker-compose.yml       # Local single-command container runtime
├── render.yaml              # 1-click cloud deployment blueprint
├── requirements.txt         # Production Python dependencies
└── SECURITY.md              # OWASP for Agents & LLMs Security Policy
```

---

## 📈 Model Results: Base vs Fine-Tuned (15 Dec 2026)

Every model was tested on the same questions, with the base model run by switching the LoRA off for that one
request. Gaps under about 2 standard errors count as a tie. Full tables and method: [LLM/MODELS.md](LLM/MODELS.md).

| Test | Gemma base | **gemma-v2** (live) | gemma-v2 + thinking | Qwen base + thinking | **solver v5** (live) | **humex-v6** (Humo, live) |
|---|---|---|---|---|---|---|
| 400-question benchmark (20 public sets) | 60.4% | 50.5% | — | 63.7% | 57.9% | — |
| Hard holdout (600 unseen rows) | 73.7% | 73.3% | — | 76.2% | 72.8% | — |
| Fresh test: MalruleLib maths (300, new seed) | 69.3% | 43.0% | 64.3% | 64.7% | 66.7% | — |
| Fresh test: PyMETA Python errors (300) | 54.0% | 44.3% | 53.7% | 54.0% | 45.3% | — |
| Coaching like Humo (130) | 36.2% | 52.3% | — | 63.8% | 40.8% | **89.2%** |
| Answer leaks, coaching rows (of 130) | 8 | **0** | — | 5 | 4 | 3 |
| Answer leaks, hint-leak test (181 drafts) | — | — | — | 9 | — | **0** |
| Median seconds per answer | 41 | **2** | 57 | 36 | 16 | — |

**Takeaway.** Fine-tuning did not make the models better at exact answers: the base models score the same or
higher. It did make them better tutors: Humo v6 coaches far better than base Qwen and leaks less (0 vs 9 in the
hint-leak test), gemma-v2 leaked no answers against 8 for base Gemma, and both live adapters answer 2–20× faster. The app keeps the fine-tuned
adapters live; using a base model with thinking for exact solving is an open option.

**gemma-v2 with thinking (16 Dec 2026).** Asking gemma-v2 to think first lifts it from 43.7% to **59.0%** on the
full fresh test (+15.3, SE 2.0): MalruleLib predict-student goes from 28.7% to 61.3%, PyMETA from 44.3% to 53.7%.
That is level with base Gemma on PyMETA and predict-student, but still behind it overall (61.7%, a tie at
+2.7, SE 1.9) and on solving (75.3% vs 67.3%), and it is slow (median 57 s, 90th percentile 112 s). So the
fine-tune kept its reasoning; it only stopped showing it. Thinking stays off for live chat.

---

## 🏆 Presentation Highlights for Hackathon Evaluators

1. **Live Cognitive Replay**: Type `1/5` for $1/4 + 1/6$ and watch the tutor explain your exact thought process before you even ask!
2. **Targeted Follow-Up Generation**: Shows how the system traps the specific bug with zero collision.
3. **Adaptive BKT Progression**: Watch mastery probabilities update in real time as answers are submitted.
4. **Training data from real use**: reviewer-approved interactions are logged as training rows. The app does not train itself; retraining runs offline (Kaggle or the home PC) and is gated by the 400-question benchmark.
