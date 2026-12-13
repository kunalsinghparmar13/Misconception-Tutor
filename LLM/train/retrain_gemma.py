"""Retrain the Gemma tutor adapter FROM THE BASE MODEL, briefly, keeping the best checkpoint (Kaggle, GPU, Internet on).

Why: the current adapter (LLM/run_info.json) was trained ~11 epochs in total down to a loss of 0.07 by repeated
continue-training runs. The 20-benchmark test found the result: it repeats itself until the time limit (82 of 400
replies), ignores format instructions, and calls correct work wrong. This recipe fixes the causes:

  * fresh LoRA on unsloth/gemma-4-E4B-it, 2 epochs (EPOCHS), never continued from the over-trained adapter
  * a held-out split; evaluation every EVAL_STEPS; the checkpoint with the lowest eval loss is kept, and training
    stops early when eval loss stops improving (EARLY_STOP evaluations in a row)
  * every example must end with Gemma 4's end-of-turn token <turn|>, so the model learns to stop
  * 25% general data (GENERAL_SHARE): UltraChat conversations and GSM8K in the solver's "Final answer:" format,
    so the tutor style does not erase general skills and format following
  * the exact-label skill data from build_skill_data.py (correct-is-correct, code tracing, first wrong step)

Kaggle inputs (attach as datasets; NEVER attach misconception-tutor-secrets):
  1. a dataset with llm_train.jsonl              (the original tutor training data)
  2. a dataset with the skill data folder        (correct_is_correct.jsonl, code_tracing.jsonl, step_check.jsonl)
  3. optional: verified_gemma.jsonl              (build_verified_data.py: Gemma's own answers that passed exact checks)
  3b. optional: python_*.jsonl                   (build_v3_data.py: MBPP solutions and IntroProg/CS1QA checks, run-tested)
  4. optional: user_training.jsonl               (scripts/export_user_training_data.py)
  5. optional: extra_*.jsonl                     (build_v4_data.py: logic puzzles, Bridge, Eedi)
On the home PC instead of Kaggle: deploy/home-pc/train-on-pc.ps1 sets KAGGLE_INPUT / KAGGLE_WORKING to local folders.
Then:
  !git clone --depth 1 https://github.com/kunalsinghparmar13/Misconception-Tutor.git /kaggle/working/app
  !pip install -q unsloth
  !python /kaggle/working/app/LLM/train/retrain_gemma.py

Output: /kaggle/working/gemma-tutor-<VERSION, default v3>-<date>/ (+ .zip) with run_info.json. Before serving it, pass the release gate
(LLM/eval/benchmarks_20/gate.py) against the current adapter's results.
Settings (env): EPOCHS (2), LEARNING_RATE (1e-4), LORA_R (16), MAX_SEQ (1536), GENERAL_SHARE (0.25),
EVAL_FRACTION (0.05), EVAL_STEPS (100), EARLY_STOP (3), MAX_TUTOR_ROWS (0 = all), SKILL_RATIO (0.6), MAX_PER_FILE (0 = all),
SEED (42), SMOKE_TEST (0), VERSION (output name, default v3).
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import random
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

INPUT = Path(os.getenv("KAGGLE_INPUT", "/kaggle/input"))
WORK = Path(os.getenv("KAGGLE_WORKING", "/kaggle/working"))
BASE_MODEL = os.getenv("BASE_MODEL", "unsloth/gemma-4-E4B-it")
EPOCHS = float(os.getenv("EPOCHS", "2"))
LEARNING_RATE = float(os.getenv("LEARNING_RATE", "1e-4"))
LORA_R = int(os.getenv("LORA_R", "16"))
MAX_SEQ = int(os.getenv("MAX_SEQ", "1536"))
GENERAL_SHARE = float(os.getenv("GENERAL_SHARE", "0.25"))
EVAL_FRACTION = float(os.getenv("EVAL_FRACTION", "0.05"))
EVAL_STEPS = int(os.getenv("EVAL_STEPS", "100"))
EARLY_STOP = int(os.getenv("EARLY_STOP", "3"))
MAX_TUTOR_ROWS = int(os.getenv("MAX_TUTOR_ROWS", "0"))
SKILL_RATIO = float(os.getenv("SKILL_RATIO", "0.6"))  # skill rows at most 60% of the tutor rows
MAX_PER_FILE = int(os.getenv("MAX_PER_FILE", "0"))  # cap rows taken from each python_/extra_ file (0 = all)
SEED = int(os.getenv("SEED", "42"))
SMOKE_TEST = os.getenv("SMOKE_TEST", "0") == "1"
END_OF_TURN = "<turn|>"
SOLVER_SYSTEM = ("You are part of Misconception Tutor. YOUR JOB: give the correct answer to the maths problem, with "
                 "the steps. Write 'Steps:' as a numbered list first, then 'Final answer:' on its own line.")


def find_all(pattern: str) -> list:
    return sorted(Path(p) for p in glob.glob(str(INPUT / "**" / pattern), recursive=True))


def load_jsonl(path: Path) -> list:
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def valid(row: dict) -> bool:
    msgs = row.get("messages") or []
    roles = [m.get("role") for m in msgs]
    return (len(msgs) >= 2 and roles[-1] == "assistant" and "user" in roles
            and all(str(m.get("content", "")).strip() for m in msgs))


def general_rows(n: int, rng: random.Random) -> list:
    """UltraChat (general conversation) + GSM8K (maths in the solver format). Half each."""
    from datasets import load_dataset

    rows = []
    chat = load_dataset("HuggingFaceH4/ultrachat_200k", split="train_sft").shuffle(seed=SEED).select(range(n * 3))
    for r in chat:
        msgs = [m for m in r["messages"] if m["role"] in {"user", "assistant"}][:4]
        if valid({"messages": msgs}) and sum(len(m["content"]) for m in msgs) < MAX_SEQ * 3:
            rows.append({"messages": msgs})
        if len(rows) >= n // 2:
            break
    # GSM8K problems that also appear in the 400-question benchmark are skipped (gsm8k_exclude.json holds only
    # their sha1 fingerprints), so the release gate measures skill, not memory.
    skip = set()
    for p in find_all("gsm8k_exclude.json") + [Path(__file__).with_name("gsm8k_exclude.json")]:
        if p.exists():
            skip |= set(json.loads(p.read_text())["sha1"])
    print(f"GSM8K replay: skipping {len(skip)} benchmark problems", flush=True)
    gsm = load_dataset("openai/gsm8k", "main", split="train").shuffle(seed=SEED)
    gsm = [r for r in gsm if hashlib.sha1(re.sub(r"[^a-z0-9]+", " ", r["question"].lower()).strip().encode())
           .hexdigest() not in skip][:n - len(rows)]
    for r in gsm:
        steps, final = r["answer"].split("####")
        lines = [re.sub(r"<<.*?>>", "", s).strip() for s in steps.strip().splitlines() if s.strip()]
        reply = "Steps:\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(lines, 1)) + f"\nFinal answer: {final.strip()}"
        rows.append({"messages": [{"role": "system", "content": SOLVER_SYSTEM},
                                  {"role": "user", "content": f"Problem: {r['question']}"},
                                  {"role": "assistant", "content": reply}]})
    rng.shuffle(rows)
    return rows


def build(rng: random.Random):
    tutor_files = find_all("llm_train.jsonl")
    if not tutor_files:
        raise SystemExit(f"Attach the dataset with llm_train.jsonl under {INPUT}.")
    tutor = [r for r in load_jsonl(tutor_files[0]) if valid(r)]
    rng.shuffle(tutor)
    if MAX_TUTOR_ROWS:
        tutor = tutor[:MAX_TUTOR_ROWS]
    skills = [r for p in find_all("correct_is_correct.jsonl") + find_all("code_tracing.jsonl")
              + find_all("step_check.jsonl") for r in load_jsonl(p) if valid(r)]
    rng.shuffle(skills)
    skills = skills[:int(len(tutor) * SKILL_RATIO)]  # so the exact-label drills never outweigh the tutor style
    # The model's own answers that passed an exact check (build_verified_data.py): right answers in its own words.
    verified = [{"messages": r["messages"]} for p in find_all("verified_gemma*.jsonl") for r in load_jsonl(p)
                if valid({"messages": r["messages"]})]
    learners = [r for p in find_all("user_training*.jsonl") for r in load_jsonl(p) if valid(r)]
    # Python rows whose labels come from running the code (build_v3_data.py): fixes Gemma's weakest part.
    python, extra = [], []
    for target, pattern in ((python, "python_*.jsonl"), (extra, "extra_*.jsonl")):
        for p in find_all(pattern):
            rows = [{"messages": r["messages"]} for r in load_jsonl(p) if valid({"messages": r["messages"]})]
            rng.shuffle(rows)
            target += rows[:MAX_PER_FILE] if MAX_PER_FILE else rows  # no single source may dominate
    # extra_*.jsonl (build_v4_data.py): logic puzzles so logic is not forgotten (v3 lost it), and real tutoring
    # replies (Bridge, Eedi misconceptions).
    own = tutor + skills + verified + learners + python + extra
    general = general_rows(int(len(own) * GENERAL_SHARE / (1 - GENERAL_SHARE)), rng)
    rows = own + general
    rng.shuffle(rows)
    n_eval = max(20, int(len(rows) * EVAL_FRACTION))
    counts = {"tutor": len(tutor), "skills": len(skills), "verified": len(verified), "learners": len(learners), "python": len(python), "extra": len(extra),
              "general": len(general),
              "eval": n_eval}
    print("Rows:", counts, flush=True)
    return rows[n_eval:], rows[:n_eval], counts


def main() -> None:
    import torch
    from datasets import Dataset
    from transformers import EarlyStoppingCallback
    from trl import SFTConfig, SFTTrainer
    from unsloth import FastModel
    from unsloth.chat_templates import get_chat_template, train_on_responses_only

    rng = random.Random(SEED)
    train_rows, eval_rows, counts = build(rng)
    if SMOKE_TEST:
        train_rows, eval_rows = train_rows[:200], eval_rows[:40]

    # Number format. Gemma 4 cannot train in float16 (Unsloth switches it to float32 and keeps some layers in
    # bfloat16), and Kaggle's T4 has no bfloat16 hardware. Float16 loss scaling (fp16=True) then crashes on the first
    # step: "_amp_foreach_non_finite_check_and_unscale_cuda not implemented for 'BFloat16'". So on a GPU without
    # bfloat16, mixed precision is OFF (no loss scaler) and Unsloth handles the bfloat16 layers itself.
    use_bf16 = torch.cuda.is_bf16_supported()
    print(f"precision: {'bf16 mixed' if use_bf16 else 'no mixed precision (GPU has no bfloat16)'} "
          f"(GPU: {torch.cuda.get_device_name(0)})", flush=True)
    model, tokenizer = FastModel.from_pretrained(model_name=BASE_MODEL, max_seq_length=MAX_SEQ, load_in_4bit=True,
                                                 full_finetuning=False)
    model = FastModel.get_peft_model(model, finetune_vision_layers=False, finetune_language_layers=True,
                                     finetune_attention_modules=True, finetune_mlp_modules=True,
                                     r=LORA_R, lora_alpha=LORA_R, lora_dropout=0.05, bias="none", random_state=SEED)
    tokenizer = get_chat_template(tokenizer, chat_template="gemma-4")

    missing_eot = 0

    def fmt(row):
        nonlocal missing_eot
        merged = []
        for m in row["messages"]:
            content = str(m.get("content", "")).strip()
            if merged and merged[-1]["role"] == m["role"]:
                merged[-1]["content"] += "\n\n" + content
            else:
                merged.append({"role": m["role"], "content": content})
        text = tokenizer.apply_chat_template(merged, tokenize=False, add_generation_prompt=False)
        if not text.rstrip().endswith(END_OF_TURN):   # the model must see itself stop after every reply
            missing_eot += 1
            text = text.rstrip() + END_OF_TURN + "\n"
        return {"text": text}

    train_ds = Dataset.from_list(train_rows).map(fmt, remove_columns=list(train_rows[0].keys()))
    eval_ds = Dataset.from_list(eval_rows).map(fmt, remove_columns=list(eval_rows[0].keys()))
    print(f"Examples that needed {END_OF_TURN} added: {missing_eot}", flush=True)

    # 3% of the optimizer steps as warmup, as a whole number: newer TRL/transformers dropped warmup_ratio.
    warmup = max(1, round(0.03 * EPOCHS * len(train_ds) / (2 * 4)))
    args = SFTConfig(
        output_dir=str(WORK / "retrain_outputs"),
        dataset_text_field="text",
        max_length=MAX_SEQ,  # TRL renamed max_seq_length -> max_length (late 2026)
        per_device_train_batch_size=2,
        gradient_accumulation_steps=4,
        num_train_epochs=EPOCHS,
        max_steps=30 if SMOKE_TEST else -1,
        learning_rate=LEARNING_RATE,
        warmup_steps=warmup,
        lr_scheduler_type="cosine",
        weight_decay=0.01,
        logging_steps=10,
        eval_strategy="steps",
        eval_steps=10 if SMOKE_TEST else EVAL_STEPS,  # the smoke test must reach eval, save and best-model load too
        save_strategy="steps",
        save_steps=10 if SMOKE_TEST else EVAL_STEPS,
        save_total_limit=2,
        load_best_model_at_end=True,       # keep the checkpoint with the lowest held-out loss, not the last one
        metric_for_best_model="eval_loss",
        greater_is_better=False,
        seed=SEED,
        report_to="none",
        fp16=False,                        # never: Gemma 4 + float16 loss scaling crashes (see the load above)
        bf16=use_bf16,
    )
    callbacks = [EarlyStoppingCallback(early_stopping_patience=EARLY_STOP)]
    try:
        trainer = SFTTrainer(model=model, processing_class=tokenizer, train_dataset=train_ds, eval_dataset=eval_ds,
                             args=args, callbacks=callbacks)
    except TypeError:  # older TRL
        trainer = SFTTrainer(model=model, tokenizer=tokenizer, train_dataset=train_ds, eval_dataset=eval_ds,
                             args=args, callbacks=callbacks)
    trainer = train_on_responses_only(trainer, instruction_part="<|turn>user\n", response_part="<|turn>model\n")

    started = time.time()
    stats = trainer.train()
    final = trainer.evaluate()["eval_loss"]

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    out = WORK / f"gemma-tutor-{os.getenv('VERSION', 'v3')}-{stamp}"
    model.save_pretrained(str(out))
    tokenizer.save_pretrained(str(out))
    info = {
        "base_model": BASE_MODEL, "recipe": "fresh LoRA, best eval checkpoint, early stopping, general replay",
        "epochs_max": EPOCHS, "epochs_done": round(trainer.state.epoch or 0, 2), "best_checkpoint": trainer.state.best_model_checkpoint,
        "learning_rate": LEARNING_RATE, "lora_r": LORA_R, "max_seq": MAX_SEQ, "rows": counts,
        "train_loss": round(stats.training_loss, 4), "best_eval_loss": round(final, 4),
        "minutes": round((time.time() - started) / 60, 1), "finished_utc": stamp,
    }
    (out / "run_info.json").write_text(json.dumps(info, indent=2))
    print(json.dumps(info, indent=2))
    if info["train_loss"] < 0.2:
        print("WARNING: training loss is very low; check the release gate carefully for repetition (over-fitting).")
    if os.getenv("NO_ZIP") != "1":  # the zip is only for downloading from Kaggle
        shutil.make_archive(str(out), "zip", str(out))
    print("New adapter:", out)


if __name__ == "__main__":
    main()
