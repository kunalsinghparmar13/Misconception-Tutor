# Models: what is trained, how it was checked, and what is still unproven

The app's correctness does not rest on the models. Fractions are checked with exact `Fraction` arithmetic
and SymPy (`LLM/tutor_agents/grounding.py`), and Python is run in a sandbox. A verdict check stops a reply
from telling a learner they are wrong when the checker says they are right. The fine-tunes are there for
**behaviour**: hint-only Socratic replies, the tutor's format, and a small model that runs on one GPU,
privately and offline.

## Adapters

| Folder | Base | Role | Status |
|---|---|---|---|
| `LLM/` | Gemma 4 E4B-it, QLoRA 4-bit, r 16 | main tutor, v1 | live; **overfitted** (below) |
| `LLM/gemma-v2/` | same | main tutor, retrained | passed the gate; loaded as `v2` |
| `LLM/humex/` | Qwen3.5-4B, LoRA r 32 | Humo's solver and reviewer, v4 | live, as `solver` |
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
  overfitting. v6 is used **only** for the coach voice, and all solving and reviewing goes to v4.
- **Humex v7** (more replay, 44%): still worse than v4, **59.4% vs 67.2%**. Rejected and not committed.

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

Humex v4 + thinking vs gemma-v2: +3.2 overall, within the margin (paired SE 3.0). Gemma is better at maths, Humex
at reasoning and Python, which is why they are routed by question type (below). An earlier figure of +12.1 for
thinking came from the first 200 questions only, the easier half; the full-set gain is +8.2.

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

SYSTEM_RESULTS_PLACEHOLDER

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
wrong; treat it as a lower bound. Gemma v1 trained on Eedi rows, so the Gemma numbers may be optimistic.

## Not proven yet (open work)

1. **Diagnosis accuracy** is now measured (above), but only on Eedi maths questions, and 22% is low in absolute
   terms. Python bugs have no labelled real-student set yet.
2. **Hint-only behaviour** (never leaking the answer) is enforced partly at runtime (`humex_style.py`,
   reviewer prompt). How much comes from the fine-tune itself has not been measured.
3. **Leakage.** Humo's test cases come from templates in the same families as some training data. Run
   `python LLM/eval/check_overlap.py <train.jsonl> <cases.jsonl>` to find near-duplicates. Against the 400
   benchmark questions: the Gemma training files (tutor, skills, verified answers) show no overlap. Humex's
   verified answers contain one GSM8K problem that a SocraticTutorData question also uses; filter it out before
   using that file to train Humex.
4. **Second Gemma round** (gemma-v3: + 341 verified answers + 800 first-wrong-step rows) is training on Kaggle.
   It replaces gemma-v2 only if it passes the gate.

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
