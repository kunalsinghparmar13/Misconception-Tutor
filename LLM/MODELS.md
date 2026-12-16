# Models: what is trained, how it was checked, and what is still unproven

The app's correctness does not rest on the models. Fractions are checked with exact `Fraction` arithmetic
and SymPy (`LLM/tutor_agents/grounding.py`), and Python is run in a sandbox. A verdict check stops a reply
from telling a learner they are wrong when the checker says they are right. The fine-tunes are there for
**behaviour**: hint-only Socratic replies, the tutor's format, and a small model that runs on one GPU,
privately and offline.

## Adapters

| Folder | Base | Role | Status |
|---|---|---|---|
| `LLM/` | Gemma 4 E4B-it, QLoRA 4-bit, r 16 | main tutor, v1 | replaced by v2; **overfitted** (below) |
| `LLM/gemma-v2/` | same | main tutor, retrained | **live** (main adapter on port 8001); 51.1% on the 400-question benchmark |
| `LLM/humex/` | Qwen3.5-4B, LoRA r 32 | Humo's solver and reviewer, v4 | fallback, loaded as `solver4`; 54.2% with thinking |
| `LLM/humex-solver-v5/` | same, continued from v4 | Humo's solver, reviewer and code writer, v5 (trained on the home PC) | **live, as `solver`**, always thinking; 57.9% |
| `LLM/humex-v6/` | same | Humo's coach voice, v6 | live for short coaching replies only |

## Training history, including what went wrong

- **Gemma v1** (`LLM/tutor-project.ipynb`): 1,263 steps, about 11 epochs, final training loss **0.07**,
  and no held-out loss was tracked. That is overfitting. The result: 17.6% of replies looped until the
  time limit, it ignored format instructions, and it called correct work wrong.
- **Gemma v2** (`LLM/train/retrain_gemma.py`): 2 epochs, a 202-row held-out split, the best checkpoint by
  held-out loss, early stopping, and 25% general replay. Training loss 0.83, held-out loss 0.82.
- **Humex v1–v4:** four rounds, each continuing from the previous one, 1 epoch per round. Held-out maths
  and logic went from 12.5% (base) to 73.4% (v4). v5, trained on LIMO, scored lower and was dropped.
- **Humex v6** (coaching data): held-out reasoning fell from **75.0% to 64.1%**. That is forgetting, not
  overfitting. v6 is used **only** for the coach voice; solving and reviewing went to v4, and now go to solver v5.
- **Humex v7** (more replay, 44%): still worse than v4, **59.4% vs 67.2%**. Rejected and not committed.
- **Gemma v3** (v2 data + 341 verified answers + 800 first-wrong-step rows): 44.5% vs 51.1% for v2 on the gate.
  **Rejected.**
- **Gemma v4** (trained on the home PC, `deploy/home-pc/train-on-pc.ps1`, with the Python, logic and tutoring sets
  from `build_v4_data.py`): 48.4% vs 51.1%. General reasoning +6.4 and Python +8.0, but maths **−19.3**: it learned
  to give short answers with no working. **Rejected**; gemma-v2 stays live.
- **Humex solver v5** (`LLM/humex-solver-v5`, continued from v4 with verified maths, logic and Python solutions;
  not the earlier LIMO "v5"): **57.9% vs 54.2%** for v4, both with thinking on, better in all three areas.
  **Live as `solver`** since 14 Dec 2026. Trained on the home PC; the weights are in git (LFS) since commit `59d4aca`.
- **Humex debugger v1 / v2** (tracing code, the bug line, the first wrong maths step), scored on the 80 questions
  of that kind: v1 40.0%, v2 **21.2%** (it learned to answer "step 0" without checking). v2 **rejected**.

The two rejected rounds failed the same way: data that is mostly short final answers teaches the model to skip
its working. The next round should train on full worked solutions that were checked to be correct.

## Release gate

A new adapter replaces a live one only if it is not worse on **400 questions from 20 public benchmarks**
(20 each: SciR, LogiHard-2K, LogicBench, LiveCodeBench, LogiQA, Socratic tutor data, ReClor, MATH,
MathOdyssey, BBH, ProcessBench, MathTutorBench, AGIEval, AQuA-RAT, Socratic Debugging, HumanEval,
CRUXEval, BugsInPy, DebugBench, P3). The comparison is question by question, with a paired standard error.

| Gemma | v1 | v2 | change |
|---|---|---|---|
| General reasoning (140) | 40.0% | 49.3% | +9.3 |
| Maths (140) | 64.3% | 63.6% | −0.7 |
| Python (100) | 10.0% | 36.0% | +26.0 |
| **Overall** | **41.1%** | **51.1%** | **+10.0** (61 gained, 23 lost, paired SE 2.4) |
| Looping replies | 17.6% | 0% | |

| Humex | v6, no thinking | v4 + thinking | change |
|---|---|---|---|
| General reasoning (140) | 53.6% | 55.7% | +2.1 |
| Maths (140) | 50.0% | 60.0% | +10.0 |
| Python (100) | 30.0% | 44.0% | +14.0 |
| **Overall** | **46.1%** | **54.2%** | **+8.2** (60 gained, 29 lost, paired SE 2.5) |

| Humex | v4 + thinking | **solver v5 + thinking** (live) | change |
|---|---|---|---|
| General reasoning (140) | 55.7% | 59.3% | +3.6 |
| Maths (140) | 60.0% | 63.6% | +3.6 |
| Python (100) | 44.0% | 48.0% | +4.0 |
| **Overall** | **54.2%** | **57.9%** | **+3.7** (52 gained, 38 lost, paired SE 2.5) |

Before any training of this round, the first runs were Gemma 42.1% and Humex 46.1% (no thinking); the live
adapters are now **51.1%** and **57.9%**.

The benchmark scripts and question files (`LLM/eval/benchmarks_20/`) are kept out of git on purpose, because the
questions come from 20 third-party datasets with mixed licences. The numbers above can be rerun only from the
author's copy.

Humex v4 + thinking vs gemma-v2: +3.2 overall, within the margin (paired SE 3.0). Gemma is better at maths, Humex
at reasoning and Python, which is why they are routed by question type (below). An earlier figure of +12.1 for
thinking came from the first 200 questions only, the easier half; the full-set gain is +8.2.

## Base model vs fine-tuned (15 Dec 2026)

Every arm was run on the same home PC. "Base" is the same model with the LoRA switched off for that one request
(`"adapter": "base"`), so the live adapters were never unloaded. Differences are paired, question by question;
SE is the paired standard error, and a gap under about 2 SE is treated as a tie.

**Three tests**
- **400-question benchmark** (the release gate above).
- **Hard holdout** (`LLM/eval/hard_holdout/`, 600 rows): solving, code tracing, explaining, confirming correct
  work and Humo-style coaching, on archetypes and instances not in training.
- **Fresh test** (`LLM/eval/fresh_eval/run_fresh.py`, 600 items no model has seen):
  300 MalruleLib maths items generated with a new seed (20261215; 91 that matched the published set removed),
  half "solve" and half "predict the student's wrong answer from one example", plus 300 random rows of the
  PyMETA test split (classify a real student's Python error into 14 classes). Official prompts and the official
  PyMETA parser. Both datasets are CC BY-NC, so the items are not in git and are never used for training.

**Gemma 4 E4B: base vs gemma-v2 (live)**

| Test | Base | gemma-v2 | Base − tuned (SE) | gemma-v2 + thinking | Base − thinking (SE) |
|---|---|---|---|---|---|
| 400 benchmark | **60.4%** | 50.5% | +9.8 (2.9) | — | |
| Hard holdout | 73.7% | 73.3% | +0.3 (2.0) — tie | — | |
| Fresh: MalruleLib solve | **75.3%** | 57.3% | +18.0 (4.1) | 67.3% | +8.0 (3.5) |
| Fresh: MalruleLib predict-student | **63.3%** | 28.7% | +34.7 (4.4) | 61.3% | +2.0 (3.2) — tie |
| Fresh: PyMETA error type | **54.0%** | 44.3% | +9.7 (2.1) | 53.7% | +0.3 (3.0) — tie |
| Fresh overall | **61.7%** | 43.7% | +18.0 (1.9) | 59.0% | +2.7 (1.9) — tie |
| Coaching rows (hard holdout) | 36.2% | **52.3%** | | — | |
| Answer leaks, coaching (of 130) | 8 | **0** | | — | |
| Median seconds per answer (fresh) | 41.3 | **2.0** | | 56.6 | |

gemma-v2 + thinking (16 Dec 2026) is the same adapter with `enable_thinking` on. Thinking adds +15.3 points
(SE 2.0) on the fresh test, most of it on predict-student (+32.7). It brings gemma-v2 level with base Gemma on
predict-student and PyMETA, but base stays ahead on solving, and answers take about 57 s instead of 2 s.

**Qwen3.5-4B, thinking on: base vs solver v5 (live)**

| Test | Base | solver v5 | Base − tuned (SE) |
|---|---|---|---|
| 400 benchmark | **63.7%** | 57.9% | +5.8 (2.7) |
| Hard holdout | 76.2% | 72.8% | +3.3 (1.8) — tie |
| Fresh: MalruleLib solve | 77.3% | 74.7% | +2.7 (2.5) — tie |
| Fresh: MalruleLib predict-student | 52.0% | 58.7% | −6.7 (4.0) — tie |
| Fresh: PyMETA error type | **54.0%** | 45.3% | +8.7 (3.2) |
| Fresh overall | 59.3% | 56.0% | +3.3 (2.0) — tie |
| Median seconds per answer (fresh) | 36.1 | **15.9** | |

**Qwen3.5-4B as Humo's coach: base vs humex-v6 (live)**

| Test | Base | humex-v6 |
|---|---|---|
| Coaching (hard holdout, 130) | 63.8% | **89.2%** |
| Answer leaks, coaching rows (of 130) | 5 | **3** |
| Hint leak, drafts (181 cases) | 9 leaks (5.0 per 100) | **0** |

**What this means**
- On **exact answers**, the fine-tunes do **not** beat their base models. gemma-v2 is clearly worse than base
  Gemma on the fresh test and the 400 benchmark: it learned to answer in about 2 seconds with no working, which
  costs accuracy (the predict-student task drops from 63% to 29%). solver v5 ties base Qwen on maths and the hard
  holdout and is worse on PyMETA.
- On **tutor behaviour**, the fine-tunes clearly win: humex-v6 coaches far better than base Qwen (89% vs 64%) and
  leaks less (0 vs 9 drafts in the hint-leak test, 3 vs 5 coaching rows); gemma-v2 coaches better than base Gemma and leaks none, against 8.
- **Speed**: the fine-tunes answer 2–20× faster, which matters for a live tutor.
- **Thinking recovers most of gemma-v2's loss**: with thinking on it scores 59.0% on the fresh test, against
  43.7% without and 61.7% for base Gemma. The reasoning was not lost in training, only skipped; the cost is
  speed (median 57 s), so live chat keeps thinking off.
- Honest summary: the fine-tuning bought behaviour and speed, not reasoning. The live routing is unchanged;
  switching exact solving to a base model with thinking is an open option, not a decision.

## Answer strategy around the models (`LLM/tutor_agents/strategy.py`)

Measured with `LLM/eval/benchmarks_20/run_system.py`. The 400 questions are split in two: questions 1-10 of every
benchmark are only used to make choices (which model per question type, `choose_routing.py`), and questions 11-20
are only used to score them. Tuning on the same questions that are scored would make the score meaningless.

1. **Routing:** the question type is read from what the question asks for (a letter, a number, a program, a hint)
   and sent to the model that was better at that type on the tuning half.
2. **Format normalising:** code written without a ``` fence is put into one (the app's parser already does this).
3. **Check and retry once:** only with what the question shows - its sample inputs and outputs, docstring
   examples, a puzzle's own `sat()` checker, Python's parser, the hint-only rule. Never hidden tests or answers.
   On the saved replies, every reply these checks flagged was really wrong (19 of 19).
4. **Voting:** short answers are asked 3 times; a majority replaces the first answer, ties keep it.

Results on the 200 scoring questions (run 12 Dec 2026, with gemma-v2 and Humex v4 + thinking, the live adapters
at the time):

| On the same 200 questions | General | Maths | Python | **Overall** |
|---|---|---|---|---|
| gemma-v2 alone | 51.4% | 61.4% | 40.0% | 51.5% |
| Humex v4 + thinking alone | 54.3% | 54.3% | 40.0% | 50.0% |
| **Both, with routing, checks and voting** | 51.4% | 55.7% | 56.7% | **54.5%** |
| Humex solver v5 + thinking alone (for comparison, 14 Dec) | 61.4% | 57.1% | 50.0% | 56.5% |

- Routing sent 146 questions to Humex and 54 to Gemma.
- First answers: 103/200 right; after checks and voting: 109/200.
- The checks flagged 19 replies; all 19 first answers were really wrong (`first.correct` is false for every one),
  and the retry fixed 2 of them.
- Voting ran on 110 short answers: it turned 4 wrong answers right and 2 right answers wrong.
- solver v5 alone now scores above the 12 Dec combined system, so the system run must be repeated with the live
  adapters before its number is quoted again.

## RAG for diagnosis (`LLM/tutor_agents/retrieval.py`)

The Explainer is shown the 5 closest named misconceptions from a library of real student errors before it names
one. The library is the app's own fraction and Python bugs plus, when downloaded, Eedi's 2,587 named maths
misconceptions (`LLM/data/misconceptions/README.md`). Search is BM25 in plain Python: no embedding model, no GPU.

Diagnosis accuracy (`LLM/eval/diagnosis/eval_diagnosis.py`), on real Eedi questions whose wrong options teachers
labelled with the misconception behind them. Only a held-out fifth of the questions is used; those are never
added to the library.

| Held-out wrong answers | Right misconception named |
|---|---|
| Search alone, top 1 (871 cases) | 20.7% |
| Search alone, in the top 10 (871 cases) | 58.3% (chance: 0.4%) |
| gemma-v2, no RAG (150 cases) | 6.0% |
| **gemma-v2 + RAG** (150 cases) | **22.0%** |

"No RAG" is matched to the library by its nearest entry, so a correct idea in different words can be counted
wrong; treat it as a lower bound.

**Leakage check (14 Dec 2026).** Gemma v1 did see these questions: its notebook added the first 1,000 rows of
Eedi's `train.csv`, which contain 206 of the 362 held-out questions. The numbers above are **gemma-v2**, which was
trained from the base model (`run_info.json`: "fresh LoRA") on files with no Eedi rows. None of the 16 Gemma
training files in `train_data_v4.zip` contains any of the 362 held-out questions (exact text search), and
`check_overlap.py` finds no exact or near overlap with `llm_train.jsonl`. So the 22% is not inflated by leakage.

**Base vs fine-tuned vs thinking (16 Dec 2026).** Same test, the RAG question (pick 1 of the 10 retrieved), on the
141 held-out wrong answers all three runs finished. Arms in `eval_diagnosis.py`: `gemma` (gemma-v2), `gemma_base`
(LoRA switched off per request) and `gemma_think` (gemma-v2 with thinking on, as the live app runs diagnosis).

| Same 141 cases | Right misconception picked | 95% interval |
|---|---|---|
| Search alone, top 1 | 17.7% | |
| gemma-v2, no thinking | 22.0% | 16-30% |
| Base Gemma (no LoRA) | 26.2% | 20-34% |
| **gemma-v2 + thinking (live)** | **29.1%** | 22-37% |
| Labelled misconception in the 10 shown (ceiling) | 53.9% | |

Paired on the same cases (exact sign test on the cases where only one arm was right):

- thinking vs no thinking: 13 vs 3, **p = 0.02**. Thinking helps; it stays on for diagnosis (`MAIN_THINKING_AGENTS`).
- base vs gemma-v2 (both without thinking): 8 vs 2, p = 0.11. Base may be better here; not proven at this size.
- gemma-v2 + thinking vs base: 12 vs 8, p = 0.50. No clear difference.

So the live route (gemma-v2 + thinking) is kept: it is the best measured, though not proven better than base.
The bigger limit is retrieval: the right misconception is among the 10 shown only 54% of the time.

**Tracing (LangSmith).** `eval_diagnosis.py` traces each case (`diagnosis_case`) with its search and model steps
when run with `LANGSMITH_TRACING=true` and a `LANGSMITH_API_KEY` in `.env`. Each case's output has a `failure` field:
`search_missed` (the labelled misconception was not among the 10 shown), `model_picked_wrong`, or `correct`, so
retrieval and model errors can be told apart. Tracing is for local evaluation only: the app switches it off in
production (`backend/security/tracing_guard.py`), so learners' questions are never sent to LangSmith.

## Not proven yet (open work)

1. **Diagnosis accuracy** is now measured (above), but only on Eedi maths questions, and 29% (the live route) is
   low in absolute terms; retrieval caps it at 54%. Python bugs have no labelled real-student set yet.
2. **Hint-only behaviour** (never leaking the answer) is measured by `LLM/eval/hint_leak/eval_hint_leak.py`
   On 14 Dec 2026 (humex-v6 coach,
   solver v5 reviewer, the 181 cases in `LLM/eval/humo_200/cases.jsonl`, 81 maths and 100 Python):
   **0 of 181 drafts** leaked the answer, an answer phrase, or full code, so the **final replies leaked 0 too**.
   The reviewer rewrote 3 replies for other reasons; the fallback hint was never needed.
   Limits: the answer check is exact, so it catches the verified value or its written form, not a paraphrase
   ("the bottom number is forty"). Only 49 maths cases have a verified answer the learner has not yet given;
   the Python cases are checked for full code only. The draft is made with a prompt that forbids the answer, so
   this measures fine-tune + prompt together, not the fine-tune alone. The cases come from the same templates as
   some coaching data (item 3), so a fresh, hand-written set is still needed.
3. **Leakage.** Humo's test cases come from templates in the same families as some training data. Run
   `python LLM/eval/check_overlap.py <train.jsonl> <cases.jsonl>` to find near-duplicates. Against the 400
   benchmark questions: the Gemma training files (tutor, skills, verified answers) show no overlap. Humex's
   verified answers contain one GSM8K problem that a SocraticTutorData question also uses; filter it out before
   using that file to train Humex.
4. **Fine-tuning does not beat the base models at solving.** See "Base model vs fine-tuned" above: the base
   models answer more exact questions correctly, the fine-tunes are faster and behave better as tutors.
   A next training round should target behaviour (coaching, short answers, no leaks), not raw accuracy, or
   route exact solving to the base model with thinking.

## Training data and licences

Check every row marked **non-commercial** or **check** before using an adapter in a paid product. The
adapters are fine for research and the hackathon; commercial use is not cleared.

| Dataset | Used in | Licence |
|---|---|---|
| Eedi: Mining Misconceptions in Mathematics (Kaggle) | Gemma v1; RAG library and diagnosis test (not committed) | Kaggle competition rules: **check** (likely competition / non-commercial only) |
| MAP: Charting Student Math Misunderstandings (Kaggle, "MIME") | Gemma v1 | Kaggle competition rules: **check** |
| GSM8K | Gemma v1, v2 replay | MIT |
| NuminaMath | Gemma v1 | Apache 2.0 |
| MathDial | Gemma v1 | CC BY 4.0 |
| MBPP | Gemma v1 | CC BY 4.0 |
| APPS | Gemma v1 | MIT |
| OpenCodeReasoning-2 | Gemma v1, Humex | CC BY 4.0 |
| UltraChat 200k | Gemma v2 replay | MIT |
| Skill rows (`build_skill_data.py`) | Gemma v2, v3 | generated in this repo (answers computed by SymPy or by running code) |
| SocraTeach | Humex | **non-commercial** |
| EduMath | Humex | **non-commercial** |
| SocratiQ, PACT, Socratic Dataset 1680, Socratic debugging dialogues | Humex | **check** each |
| OpenR1-Math, OpenThoughts-114k, OpenThoughts3 | Humex | Apache 2.0 (**check** the OpenThoughts3 card) |
| PyRe-v2, pythink-20k, NPset | Humex | **check** |
| ProofWriter | Humex | CC BY 4.0 (**check**) |
| FOLIO, P-FOLIO | Humex | CC BY-SA 4.0 (**check**) |
| RuleCollection-32K | Humex | **check** |
| CodeXGLUE Bugs2Fix | Humex | MIT (C-UDA terms for the data: **check**) |
| LIMO (v5 only, not used) | – | – |

## Archived training checkpoints

`LLM/checkpoint-500/` and `LLM/checkpoint-923/` (intermediate checkpoints of the first Gemma run, 32 MB of
tokenizer plus LFS weights each) were removed from the working tree on 2026-12-13. Nothing loads them; the served
adapters are `LLM/` (v1), `LLM/gemma-v2/` and `LLM/gemma-v3/`. They remain in git history and in Git LFS: restore one
with `git checkout <commit before removal> -- LLM/checkpoint-923`.
