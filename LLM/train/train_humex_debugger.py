"""Train Humex's "debugger" adapter: a NEW LoRA that starts from a copy of v4 (Kaggle, GPU, Internet on).

Why a separate adapter: retraining Humex twice (v6, v7) made it forget reasoning (75% -> 64%, 67.2% -> 59.4%).
v4 stays exactly as it is and keeps solving and reviewing. This adapter only takes the jobs v4 is weak at on the
benchmark: tracing Python, finding the bug line, and finding the first wrong step in maths working. The model
server loads it next to v4 (LLM_EXTRA_ADAPTERS="solver=...,debugger=...") and the app routes those jobs to it.

Recipe: start from v4's weights, low learning rate, 1 epoch, a held-out split with early stopping (best checkpoint
kept), and v4's own verified answers mixed in as replay so the copy does not lose what v4 knew.
Every label is computed (code run against tests, exact arithmetic): LLM/train/build_v3_data.py, build_skill_data.py.

Kaggle inputs (NEVER attach misconception-tutor-secrets):
  1. the v4 adapter (a folder with adapter_config.json + adapter_model.safetensors)
  2. the debugger data (code_tracing, debug_bugs, step_check, debug_mathdial .jsonl) + verified_humex.jsonl
Then:  !pip install -q unsloth  &&  !python train_humex_debugger.py
Output: /kaggle/working/humex-debugger-<date>/ (+ .zip) with run_info.json. Serve it only if it passes the gate.
Settings (env): EPOCHS (1), LEARNING_RATE (5e-5), MAX_SEQ (2048), REPLAY_SHARE (0.2), EVAL_FRACTION (0.05),
EVAL_STEPS (100), EARLY_STOP (3), MAX_PER_FILE (1500), SEED (42), SMOKE_TEST (0), SKILL_FILES, ADAPTER_NAME
(debugger), INIT_ADAPTER, NO_ZIP. On the home PC: deploy/home-pc/train-on-pc.ps1 runs this for debugger v2 and solver v5.
"""
from __future__ import annotations

import glob
import json
import os
import random
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

INPUT = Path(os.getenv("KAGGLE_INPUT", "/kaggle/input"))
WORK = Path(os.getenv("KAGGLE_WORKING", "/kaggle/working"))
BASE_MODEL = os.getenv("BASE_MODEL", "unsloth/Qwen3.5-4B")
EPOCHS = float(os.getenv("EPOCHS", "1"))
LEARNING_RATE = float(os.getenv("LEARNING_RATE", "5e-5"))
MAX_SEQ = int(os.getenv("MAX_SEQ", "2048"))
REPLAY_SHARE = float(os.getenv("REPLAY_SHARE", "0.2"))
EVAL_FRACTION = float(os.getenv("EVAL_FRACTION", "0.05"))
EVAL_STEPS = int(os.getenv("EVAL_STEPS", "100"))
EARLY_STOP = int(os.getenv("EARLY_STOP", "3"))
MAX_PER_FILE = int(os.getenv("MAX_PER_FILE", "1500"))
SEED = int(os.getenv("SEED", "42"))
SMOKE_TEST = os.getenv("SMOKE_TEST", "0") == "1"
# Which training files to use (comma-separated names or patterns) and what to call the new adapter. Defaults are the
# first debugger run; train-on-pc.ps1 sets them for "debugger" v2 and "solver" v5 (build_v4_data.py output).
SKILL_FILES = tuple(os.getenv("SKILL_FILES", "code_tracing.jsonl,debug_bugs.jsonl,step_check.jsonl,"
                              "debug_mathdial.jsonl").split(","))
ADAPTER_NAME = os.getenv("ADAPTER_NAME", "debugger")
INIT_ADAPTER = os.getenv("INIT_ADAPTER", "")  # folder of v4; if empty, the one adapter found under KAGGLE_INPUT


def find(name: str) -> list:
    return sorted(Path(p) for p in glob.glob(str(INPUT / "**" / name), recursive=True))


def load(path: Path) -> list:
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def valid(row: dict) -> bool:
    msgs = row.get("messages") or []
    return (len(msgs) >= 2 and msgs[-1].get("role") == "assistant"
            and all(str(m.get("content", "")).strip() for m in msgs))


def build(rng: random.Random):
    skills, counts = [], {}
    for pattern in SKILL_FILES:
        for p in find(pattern.strip()):
            rows = [{"messages": r["messages"]} for r in load(p) if valid(r)]
            rng.shuffle(rows)
            rows = rows[:MAX_PER_FILE]
            counts[p.name.removesuffix(".jsonl")] = len(rows)
            skills += rows
    if not skills:
        raise SystemExit(f"Attach the debugger data under {INPUT}.")
    replay = [{"messages": r["messages"]} for p in find("verified_humex*.jsonl") for r in load(p) if valid(r)]
    rng.shuffle(replay)
    replay = replay[:int(len(skills) * REPLAY_SHARE / (1 - REPLAY_SHARE))]
    counts["replay_v4_verified"] = len(replay)
    rows = skills + replay
    rng.shuffle(rows)
    n_eval = max(40, int(len(rows) * EVAL_FRACTION))
    counts["eval"] = n_eval
    print("Rows:", counts, flush=True)
    return rows[n_eval:], rows[:n_eval], counts


def init_adapter() -> Path:
    if INIT_ADAPTER:
        return Path(INIT_ADAPTER)
    found = [Path(p).parent for p in glob.glob(str(INPUT / "**" / "adapter_model.safetensors"), recursive=True)]
    if len(found) != 1:
        raise SystemExit(f"Attach exactly one adapter (v4); found {len(found)}: {found}")
    return found[0]


def main() -> None:
    import torch
    from datasets import Dataset
    from peft import set_peft_model_state_dict
    from safetensors.torch import load_file
    from transformers import EarlyStoppingCallback
    from trl import SFTConfig, SFTTrainer
    from unsloth import FastModel
    from unsloth.chat_templates import train_on_responses_only

    rng = random.Random(SEED)
    train_rows, eval_rows, counts = build(rng)
    if SMOKE_TEST:
        train_rows, eval_rows = train_rows[:200], eval_rows[:40]

    v4 = init_adapter()
    cfg = json.loads((v4 / "adapter_config.json").read_text())
    # bfloat16 where the GPU has it (the home PC's RTX PRO 4000): faster and no loss scaling. Kaggle's T4 has
    # no bfloat16, so there it stays float16.
    use_bf16 = torch.cuda.is_bf16_supported()
    print(f"precision: {'bf16' if use_bf16 else 'fp16'} (GPU: {torch.cuda.get_device_name(0)})", flush=True)
    model, tokenizer = FastModel.from_pretrained(model_name=BASE_MODEL, max_seq_length=MAX_SEQ, load_in_4bit=False,
                                                 dtype=torch.bfloat16 if use_bf16 else torch.float16,
                                                 full_finetuning=False)
    model = FastModel.get_peft_model(model, finetune_vision_layers=False, finetune_language_layers=True,
                                     finetune_attention_modules=True, finetune_mlp_modules=True,
                                     r=cfg["r"], lora_alpha=cfg["lora_alpha"], lora_dropout=0, bias="none",
                                     use_gradient_checkpointing="unsloth", random_state=SEED)
    res = set_peft_model_state_dict(model, load_file(str(v4 / "adapter_model.safetensors")))
    if res.unexpected_keys:
        raise SystemExit(f"The attached adapter does not match {BASE_MODEL}: {res.unexpected_keys[:3]}")
    print("Started from v4:", v4, flush=True)
    text_tok = getattr(tokenizer, "tokenizer", tokenizer)

    def fmt(row):  # plain answers, thinking off: this adapter answers short, checkable questions quickly
        return {"text": text_tok.apply_chat_template(row["messages"], tokenize=False, enable_thinking=False)}

    def to_ds(rows):
        d = Dataset.from_list([{"messages": json.dumps(r["messages"])} for r in rows])
        d = d.map(lambda r: fmt({"messages": json.loads(r["messages"])}), remove_columns=["messages"])
        return d.filter(lambda r: len(text_tok(r["text"], add_special_tokens=False)["input_ids"]) <= MAX_SEQ)

    train_ds, eval_ds = to_ds(train_rows), to_ds(eval_rows)
    print("after length filter:", len(train_ds), "train,", len(eval_ds), "eval", flush=True)

    steps_total = EPOCHS * len(train_ds) / 8
    args = SFTConfig(
        output_dir=str(WORK / f"{ADAPTER_NAME}_outputs"), dataset_text_field="text", max_length=MAX_SEQ,
        per_device_train_batch_size=1, gradient_accumulation_steps=8, num_train_epochs=EPOCHS,
        max_steps=30 if SMOKE_TEST else -1, learning_rate=LEARNING_RATE,
        warmup_steps=max(1, round(0.05 * steps_total)), lr_scheduler_type="cosine", optim="adamw_8bit",
        weight_decay=0.01, max_grad_norm=1.0, fp16=not use_bf16, bf16=use_bf16, logging_steps=10,
        eval_strategy="steps", eval_steps=EVAL_STEPS, per_device_eval_batch_size=1,
        save_strategy="steps", save_steps=EVAL_STEPS, save_total_limit=2,
        load_best_model_at_end=True, metric_for_best_model="eval_loss", greater_is_better=False,
        seed=SEED, report_to="none")
    trainer = SFTTrainer(model=model, processing_class=text_tok, train_dataset=train_ds, eval_dataset=eval_ds,
                         args=args, callbacks=[EarlyStoppingCallback(early_stopping_patience=EARLY_STOP)])
    trainer = train_on_responses_only(trainer, instruction_part="<|im_start|>user\n",
                                      response_part="<|im_start|>assistant\n")

    started = time.time()
    stats = trainer.train()
    best = trainer.evaluate()["eval_loss"]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    out = WORK / f"humex-{ADAPTER_NAME}-{stamp}"
    model.save_pretrained(str(out))
    tokenizer.save_pretrained(str(out))
    info = {"adapter": ADAPTER_NAME, "base_model": BASE_MODEL, "init_adapter": "humex v4 (solver)", "recipe": "copy of v4, low LR, 1 epoch, "
            "best eval checkpoint, early stopping, v4 verified replay", "thinking": "off",
            "epochs_max": EPOCHS, "epochs_done": round(trainer.state.epoch or 0, 2),
            "learning_rate": LEARNING_RATE, "lora_r": cfg["r"], "max_seq": MAX_SEQ, "rows": counts,
            "train_loss": round(stats.training_loss, 4), "best_eval_loss": round(best, 4),
            "minutes": round((time.time() - started) / 60, 1), "finished_utc": stamp}
    (out / "run_info.json").write_text(json.dumps(info, indent=2))
    print(json.dumps(info, indent=2))
    if os.getenv("NO_ZIP") != "1":  # the zip is only for downloading from Kaggle
        shutil.make_archive(str(out), "zip", str(out))
    print("New adapter:", out)


if __name__ == "__main__":
    main()
