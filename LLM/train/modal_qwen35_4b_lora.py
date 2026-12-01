"""Fine-tune Qwen3.5-4B for reasoning & logic with LoRA, on a Modal cloud GPU.

Same data, training and before/after accuracy check as LLM/train/qwen35-4b-lora-kaggle.ipynb,
but you start it yourself from your terminal with one command and it runs on a faster GPU.

Run it (from the repo root):
    modal run LLM/train/modal_qwen35_4b_lora.py --smoke            # ~20 min check: 30 steps + tiny eval
    modal run --detach LLM/train/modal_qwen35_4b_lora.py           # full run; --detach keeps it going if you close the terminal
    modal run LLM/train/modal_qwen35_4b_lora.py --max-seq 4096 --lora-r 64 --lr 5e-5   # change any setting

Pick the GPU with an env var (default L40S, 48 GB):
    GPU=A10G modal run LLM/train/modal_qwen35_4b_lora.py           # cheaper, 24 GB (keep --batch 2)
    GPU=H100 modal run LLM/train/modal_qwen35_4b_lora.py --batch 8 --grad-accum 1

Get the trained adapter back to your Mac:
    modal volume get qwen35-4b-lora full/qwen35-4b-reasoning-lora.zip .   (smoke runs: smoke/...)

A run that stops (timeout, Ctrl-C without --detach, crash) resumes from its last checkpoint
when you start it again with the same settings. Use --fresh to throw old checkpoints away.
"""
import json
import os
import pathlib

import modal

GPU = os.environ.get("GPU", "L40S")
REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
TUTOR_PATH = "/data/continuous_training_dataset.jsonl"

app = modal.App("qwen35-4b-reasoning-lora")

# The container: Python + Unsloth (brings matching torch/transformers/TRL) + fast kernels for
# Qwen3.5's Gated DeltaNet layers. Built once, then cached by Modal until this list changes.
image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("git")
    .pip_install("unsloth", "unsloth_zoo", "flash-linear-attention", "datasets", "hf_transfer")
    .env({"HF_HUB_ENABLE_HF_TRANSFER": "1", "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True"})
    .add_local_file(REPO_ROOT / "LLM/data/continuous_training_dataset.jsonl", TUTOR_PATH)
)

# Volumes = persistent disks. One keeps checkpoints + the final adapter; one caches the ~9 GB
# model download so the second run doesn't fetch it again.
volume = modal.Volume.from_name("qwen35-4b-lora", create_if_missing=True)
hf_cache = modal.Volume.from_name("hf-cache", create_if_missing=True)

DEFAULTS = dict(
    SMOKE_TEST=False,
    MODEL_NAME="unsloth/Qwen3.5-4B",
    MAX_SEQ=2048,          # reasoning traces are long; 48 GB on an L40S also fits 4096
    LORA_R=32,             # adapter capacity; reasoning is a harder skill than a reply format
    LORA_ALPHA=32,
    EPOCHS=1,
    LEARNING_RATE=1e-4,
    BATCH=2,               # rows per GPU step ...
    GRAD_ACCUM=4,          # ... x this = effective batch of 8 (same as the Kaggle notebook)
    N_KK=800, N_FOLIO=1000, N_R1=500, N_GSM8K=600, TUTOR_REPEAT=2,
    RUN_ACCURACY_EVAL=True, N_EVAL_PER_TASK=16, EVAL_MAX_NEW=1536,
    SAVE_STEPS=50,
    SEED=42,
    REPO_RAW="https://raw.githubusercontent.com/kunalsinghparmar13/Misconception-Tutor/main",
    HUB_REPO="",           # e.g. "your-hf-user/qwen35-4b-reasoning-lora"; needs HF_TOKEN in your shell
)


@app.function(
    image=image,
    gpu=GPU,
    volumes={"/vol": volume, "/root/.cache/huggingface": hf_cache},
    timeout=12 * 60 * 60,  # hard stop after 12 h, so a stuck run can't bill forever
    secrets=[modal.Secret.from_dict({"HF_TOKEN": os.environ["HF_TOKEN"]})] if os.environ.get("HF_TOKEN") else [],
)
def train(cfg_json: str, fresh: bool = False) -> dict:
    import shutil

    import unsloth  # noqa: F401  (first: it patches transformers/TRL for speed + lower memory)
    import torch
    from transformers import TrainerCallback

    cfg = {**DEFAULTS, **json.loads(cfg_json)}
    SMOKE_TEST = cfg["SMOKE_TEST"]
    MODEL_NAME = cfg["MODEL_NAME"]
    MAX_SEQ = cfg["MAX_SEQ"]
    LORA_R, LORA_ALPHA = cfg["LORA_R"], cfg["LORA_ALPHA"]
    EPOCHS, LEARNING_RATE = cfg["EPOCHS"], cfg["LEARNING_RATE"]
    BATCH, GRAD_ACCUM = cfg["BATCH"], cfg["GRAD_ACCUM"]
    N_KK, N_FOLIO, N_R1, N_GSM8K = cfg["N_KK"], cfg["N_FOLIO"], cfg["N_R1"], cfg["N_GSM8K"]
    TUTOR_REPEAT = cfg["TUTOR_REPEAT"]
    RUN_ACCURACY_EVAL, N_EVAL_PER_TASK, EVAL_MAX_NEW = cfg["RUN_ACCURACY_EVAL"], cfg["N_EVAL_PER_TASK"], cfg["EVAL_MAX_NEW"]
    SAVE_STEPS, SEED, REPO_RAW, HUB_REPO = cfg["SAVE_STEPS"], cfg["SEED"], cfg["REPO_RAW"], cfg["HUB_REPO"]
    if SMOKE_TEST:
        N_EVAL_PER_TASK, EVAL_MAX_NEW = 4, 512
    # Smoke runs get their own folders so they never resume into (or overwrite) a real run.
    tag = "smoke" if SMOKE_TEST else "full"
    OUT_DIR = f"/vol/{tag}/qwen35-4b-reasoning-lora"
    CKPT_DIR = f"/vol/{tag}/ckpts"
    if fresh:
        shutil.rmtree(CKPT_DIR, ignore_errors=True)
    BF16 = torch.cuda.is_bf16_supported()
    print("GPU:", torch.cuda.get_device_name(0), "| bf16:", BF16, "| settings:", json.dumps(cfg))

    class CommitVolumeOnSave(TrainerCallback):
        # Modal Volumes sync on commit: commit after each checkpoint so a crash can resume from it.
        def on_save(self, args, state, control, **kwargs):
            volume.commit()

    # ---------------- 1. Build the reasoning dataset ----------------

    import glob, random, re, urllib.request, urllib.parse
    from collections import Counter
    rng = random.Random(SEED)

    def fetch(url, tries=6):
        # The datasets-server API sometimes returns 502/429 under load: retry with backoff instead of failing the run.
        import time
        for i in range(tries):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "reasoning-dataset-builder/1.0"})
                with urllib.request.urlopen(req, timeout=120) as r:
                    return r.read().decode("utf-8")
            except Exception as e:
                if i == tries - 1:
                    raise
                print(f"retry {i+1} after {type(e).__name__}: {e}")
                time.sleep(3 * 2 ** i)

    def hf_rows(dataset, config, split, n, offset=0):
        # Small datasets come straight from the Hugging Face datasets-server API: no loading scripts, no full download.
        out = []
        while len(out) < n:
            q = urllib.parse.urlencode({"dataset": dataset, "config": config, "split": split,
                                        "offset": offset + len(out), "length": min(100, n - len(out))})
            got = [r["row"] for r in json.loads(fetch(f"https://datasets-server.huggingface.co/rows?{q}"))["rows"]]
            if not got:
                break
            out += got
        return out

    def ex(user, think, answer, source, effort="low"):
        a = {"role": "assistant", "content": answer.strip()}
        if think is not None:
            a["reasoning_content"] = think.strip()
        return {"messages": [{"role": "user", "content": user.strip()}, a], "source": source, "effort": effort}

    # ---- Prompt formats. The accuracy check uses the SAME formats, so scoring is like-for-like. ----
    def kk_prompt(quiz):
        return (quiz.strip() + "\n\nWho is a knight and who is a knave? Reason carefully, then list every person as "
                "'(1) Name is a knight/knave'.")
    def folio_prompt(premises, conclusion):
        return (f"Premises:\n{premises.strip()}\n\nConclusion: {conclusion.strip()}\n\nBased only on the premises, is the "
                "conclusion True, False, or Uncertain? End with 'Answer: True', 'Answer: False' or 'Answer: Uncertain'.")
    def math_prompt(q):
        return q.strip() + "\n\nSolve step by step. End with 'Answer: <final answer>'."
    def logiqa_prompt(r):
        opts = r["options"] if isinstance(r["options"], list) else json.loads(r["options"])
        letters = "ABCD"
        body = "\n".join(f"{letters[i]}. {o}" for i, o in enumerate(opts))
        return f"{r['context'].strip()}\n\n{r['query'].strip()}\n\n{body}\n\nEnd with 'Answer: <letter>'."

    rows = []
    held_out = {}   # eval problems, never trained on

    # (a) Knights & Knaves: the trace is the dataset's own case-by-case contradiction search
    kk_per = max(1, N_KK // 4)
    for cfg in ["3ppl", "4ppl", "5ppl", "6ppl"]:
        for r in hf_rows("K-and-K/knights-and-knaves", "train", cfg, kk_per):
            steps = r["cot_repeat_steps"] if isinstance(r["cot_repeat_steps"], list) else json.loads(r["cot_repeat_steps"])
            think = "\n".join([r["cot_head"], *steps, r["cot_foot"]])
            rows.append(ex(kk_prompt(r["quiz"]), think, r["solution_text_format"], "knights_knaves"))
    held_out["knights_knaves"] = hf_rows("K-and-K/knights-and-knaves", "test", "5ppl", N_EVAL_PER_TASK)

    # (b) FOLIO: formalize the premises in first-order logic, then give the label
    for r in hf_rows("tasksource/folio", "default", "train", N_FOLIO):
        think = ("Formalize the premises in first-order logic:\n" + r["premises-FOL"].strip() +
                 "\n\nFormalize the conclusion:\n" + r["conclusion-FOL"].strip() +
                 "\n\nNow check whether the conclusion is entailed by the premises (True), contradicted by them (False), "
                 f"or neither (Uncertain). It is {r['label']}.")
        rows.append(ex(folio_prompt(r["premises"], r["conclusion"]), think, f"Answer: {r['label']}", "folio"))
    held_out["folio"] = hf_rows("tasksource/folio", "default", "validation", N_EVAL_PER_TASK)

    # (c) GSM8K: human step-by-step solutions (the <<calculator>> annotations are removed)
    for r in hf_rows("openai/gsm8k", "main", "train", N_GSM8K, offset=rng.randrange(0, 6000)):
        sol, final = r["answer"].split("####")
        think = re.sub(r"<<[^>]*>>", "", sol).strip()
        rows.append(ex(math_prompt(r["question"]), think, f"Answer: {final.strip()}", "gsm8k"))
    held_out["gsm8k"] = hf_rows("openai/gsm8k", "main", "test", N_EVAL_PER_TASK, offset=200)

    # (d) LogiQA: evaluation only. It checks whether gains carry over to new problem types.
    held_out["logiqa"] = hf_rows("lucasmccabe/logiqa", "default", "test", N_EVAL_PER_TASK)

    # (e) Tutor misconception data: no trace, thinking off, so the app's reply format stays the same
    # Your LOCAL tutor data is baked into the image (see `image` above), so unpushed edits are used too.
    path = TUTOR_PATH if os.path.exists(TUTOR_PATH) else None
    tutor = [json.loads(x) for x in (open(path).read() if path else fetch(f"{REPO_RAW}/LLM/data/continuous_training_dataset.jsonl")).splitlines() if x.strip()]
    for r in tutor:
        if r.get("feedback") == "unhelpful" or not str(r.get("output", "")).strip():
            continue
        user = str(r.get("instruction", "")).strip() + ("\n\n" + str(r["input"]).strip() if str(r.get("input", "")).strip() else "")
        for _ in range(TUTOR_REPEAT):
            rows.append(ex(user, None, r["output"], "tutor", effort=None))

    print(Counter(r["source"] for r in rows))

    # (f) OpenR1-Math: DeepSeek-R1 traces that math-verify marked correct and that fit MAX_SEQ (only ~10% of traces are short enough).
    #     Streamed, so only the parquet chunks that are needed get downloaded.
    from datasets import load_dataset
    from transformers import AutoTokenizer
    _tok = AutoTokenizer.from_pretrained("Qwen/Qwen3.5-4B")   # tokenizer only (a few MB), used to measure lengths
    budget = MAX_SEQ - 160                                    # leave room for the system line + prompt framing
    r1, scanned = [], 0
    for r in load_dataset("open-r1/OpenR1-Math-220k", "default", split="train", streaming=True):
        scanned += 1
        if len(r1) >= (16 if SMOKE_TEST else N_R1) or scanned > 60000:
            break
        for gen, ok in zip(r["generations"] or [], r["correctness_math_verify"] or []):
            if not ok or "</think>" not in gen:
                continue
            think, answer = gen.split("</think>", 1)
            think, answer = think.replace("<think>", "").strip(), answer.strip()
            if not think or not answer:
                continue
            if "Answer:" not in answer and r.get("answer"):
                answer += f"\n\nAnswer: {r['answer']}"           # R1 ends with \boxed{}; add the line the prompt asks for
            n = len(_tok(math_prompt(r["problem"]) + think + answer, add_special_tokens=False)["input_ids"])
            if n <= budget:
                r1.append(ex(math_prompt(r["problem"]), think, answer, "openr1_math", effort="medium"))
                break                                         # at most one trace per problem, for variety
    rows += r1
    print(f"OpenR1: kept {len(r1)} traces after scanning {scanned} problems")

    rng.shuffle(rows)
    if SMOKE_TEST:
        rows = rows[:64]
    n_val = max(8, int(len(rows) * 0.03))
    val_rows, train_rows = rows[:n_val], rows[n_val:]
    print("train:", len(train_rows), "val (loss):", len(val_rows), Counter(r["source"] for r in train_rows))

    # ---------------- 2. Load Qwen3.5-4B in 16-bit and add LoRA ----------------

    from unsloth import FastModel
    import torch

    model, tokenizer = FastModel.from_pretrained(
        model_name      = MODEL_NAME,
        max_seq_length  = MAX_SEQ,
        load_in_4bit    = False,                 # plain LoRA on full-precision weights (fits: ~9 GB)
        dtype           = None,                  # auto: bf16 on L40S/A10G/A100/H100, fp16 on older GPUs
        full_finetuning = False,
    )
    model = FastModel.get_peft_model(
        model,
        finetune_vision_layers     = False,      # text-only reasoning: the vision tower stays frozen
        finetune_language_layers   = True,
        finetune_attention_modules = True,
        finetune_mlp_modules       = True,
        r = LORA_R, lora_alpha = LORA_ALPHA, lora_dropout = 0, bias = "none",
        use_gradient_checkpointing = "unsloth",  # recompute activations so 2k-token traces fit on the T4s
        random_state = SEED,
    )
    text_tok = getattr(tokenizer, "tokenizer", tokenizer)   # VL model: Unsloth may return a processor
    model.print_trainable_parameters()
    for i in range(torch.cuda.device_count()):
        print(f"GPU{i}: {torch.cuda.memory_allocated(i)/1e9:.1f} GB used / {torch.cuda.get_device_properties(i).total_memory/1e9:.1f} GB")

    # ---------------- 3. Accuracy check (before training) ----------------

    import re, time

    def split_answer(text):
        # Return the part after the reasoning (</think>). If there is no </think>, the model ran out of tokens mid-thought.
        return text.split("</think>", 1)[1].strip() if "</think>" in text else ""

    def last_answer(text):
        m = re.findall(r"Answer:\s*(.+)", text)
        return m[-1].strip() if m else ""

    def num(s):
        m = re.findall(r"-?\d[\d,]*\.?\d*", s or "")
        return float(m[-1].replace(",", "")) if m else None

    def score(task, row, out):
        ans = split_answer(out)
        if task == "gsm8k":
            gold = float(row["answer"].split("####")[1].strip().replace(",", ""))
            got = num(last_answer(ans) or ans)
            return got is not None and abs(got - gold) < 1e-6
        if task == "folio":
            return last_answer(ans).lower().startswith(str(row["label"]).lower())
        if task == "logiqa":
            return last_answer(ans)[:1].upper() == "ABCD"[int(row["correct_option"])]
        if task == "knights_knaves":
            names = row["names"] if isinstance(row["names"], list) else json.loads(row["names"])
            sol = row["solution"] if isinstance(row["solution"], list) else json.loads(row["solution"])
            for name, is_knight in zip(names, sol):
                m = re.search(rf"{re.escape(name)}\s+is\s+an?\s+(knight|knave)", ans, re.I)
                if not m or (m.group(1).lower() == "knight") != bool(is_knight):
                    return False
            return True

    def build_prompt(task, r):
        return {"gsm8k": lambda: math_prompt(r["question"]),
                "folio": lambda: folio_prompt(r["premises"], r["conclusion"]),
                "logiqa": lambda: logiqa_prompt(r),
                "knights_knaves": lambda: kk_prompt(r["quiz"])}[task]()

    def accuracy(tag, batch_size=8):
        FastModel.for_inference(model)
        text_tok.padding_side = "left"                       # batched generation needs left padding
        results, t0 = {}, time.time()
        for task, items in held_out.items():
            prompts = [text_tok.apply_chat_template([{"role": "user", "content": build_prompt(task, r)}], tokenize=False,
                                                    add_generation_prompt=True, enable_thinking=True) for r in items]
            outs = []
            for i in range(0, len(prompts), batch_size):
                enc = text_tok(prompts[i:i + batch_size], return_tensors="pt", padding=True, add_special_tokens=False).to(model.device)
                gen = model.generate(**enc, max_new_tokens=EVAL_MAX_NEW, do_sample=False,
                                     pad_token_id=text_tok.pad_token_id or text_tok.eos_token_id)
                # Keep special tokens so </think> is still there to split on.
                outs += [text_tok.decode(g[enc["input_ids"].shape[1]:], skip_special_tokens=False).replace("<|im_end|>", "")
                         for g in gen]
            ok = [score(task, r, o) for r, o in zip(items, outs)]
            unfinished = sum("</think>" not in o for o in outs)
            results[task] = round(sum(ok) / len(ok), 3)
            print(f"[{tag}] {task:15s} {sum(ok)}/{len(ok)}  (ran out of tokens while thinking: {unfinished})")
        text_tok.padding_side = "right"
        FastModel.for_training(model)
        print(f"[{tag}] {results}  ({(time.time()-t0)/60:.1f} min)")
        return results

    # Score the BASE model by turning the (still untrained) LoRA off: no need to load a second copy.
    acc_before = None
    if RUN_ACCURACY_EVAL:
        with model.disable_adapter():
            acc_before = accuracy("base")

    # ---------------- 4. Format with the Qwen3.5 chat template ----------------

    from datasets import Dataset

    def to_text(row):
        if row["effort"]:   # reasoning example: trace goes inside <think>
            text = text_tok.apply_chat_template(row["messages"], tokenize=False, enable_thinking=True)
        else:               # tutor example: thinking off, same as the app sends it
            text = text_tok.apply_chat_template(row["messages"], tokenize=False, enable_thinking=False)
        return {"text": text}

    def to_ds(rs):
        # Store messages as JSON so rows with and without reasoning_content share one Arrow schema.
        d = Dataset.from_list([{"messages": json.dumps(r["messages"]), "effort": r["effort"] or ""} for r in rs])
        return d.map(lambda r: to_text({"messages": json.loads(r["messages"]), "effort": r["effort"]}),
                     remove_columns=["messages", "effort"])

    train_ds, val_ds = to_ds(train_rows), to_ds(val_rows)
    fits = lambda r: len(text_tok(r["text"], add_special_tokens=False)["input_ids"]) <= MAX_SEQ
    train_ds, val_ds = train_ds.filter(fits), val_ds.filter(fits)   # drop, never truncate: a cut-off trace teaches unfinished thinking
    print("after length filter -> train:", len(train_ds), "val:", len(val_ds))
    print(train_ds[0]["text"][:1500])

    # ---------------- 5. Train (resumable from the Volume) ----------------

    from trl import SFTConfig, SFTTrainer
    from unsloth.chat_templates import train_on_responses_only

    args = SFTConfig(
        output_dir = CKPT_DIR,
        dataset_text_field = "text",
        max_seq_length = MAX_SEQ,
        per_device_train_batch_size = BATCH,
        gradient_accumulation_steps = GRAD_ACCUM,
        num_train_epochs = EPOCHS,
        max_steps = 30 if SMOKE_TEST else -1,
        learning_rate = LEARNING_RATE,
        warmup_ratio = 0.05,
        lr_scheduler_type = "cosine",
        optim = "adamw_8bit",
        weight_decay = 0.01,
        max_grad_norm = 1.0,
        fp16 = not BF16, bf16 = BF16,
        logging_steps = 5,
        eval_strategy = "steps", eval_steps = SAVE_STEPS * 2, per_device_eval_batch_size = 1,
        save_strategy = "steps", save_steps = SAVE_STEPS, save_total_limit = 2,
        seed = SEED,
        report_to = "none",
        dataset_num_proc = 2,
    )
    trainer = SFTTrainer(model=model, processing_class=text_tok, train_dataset=train_ds, eval_dataset=val_ds, args=args)
    # Loss on everything after "<|im_start|>assistant\n": the <think> trace AND the final answer. System line and prompt are masked.
    trainer = train_on_responses_only(trainer,
                                      instruction_part = "<|im_start|>user\n",
                                      response_part    = "<|im_start|>assistant\n")
    trainer.add_callback(CommitVolumeOnSave())   # make every checkpoint durable on the Modal Volume
    lbl = trainer.train_dataset[0]["labels"]
    print("trained tokens look like:\n", text_tok.decode([t for t in lbl if t != -100])[:600])

    resume = bool(glob.glob(f"{CKPT_DIR}/checkpoint-*"))   # pick up after a timed-out session
    t0 = time.time()
    stats = trainer.train(resume_from_checkpoint=resume or None)
    print(f"train loss {stats.training_loss:.4f} | {(time.time()-t0)/3600:.2f} h")

    # ---------------- 6. Did reasoning improve? ----------------

    acc_after = accuracy("fine-tuned") if RUN_ACCURACY_EVAL else None
    if acc_before and acc_after:
        for t in acc_after:
            d = acc_after[t] - acc_before[t]
            print(f"{t:15s} {acc_before[t]:.2f} -> {acc_after[t]:.2f}  ({'+' if d >= 0 else ''}{d:.2f})")
        print("Small samples are noisy: treat changes under ~0.15 as 'no clear change'. "
              "If LogiQA (never trained on) drops, the adapter is overfitting to the training formats.")

    FastModel.for_inference(model)
    def ask(q, max_new_tokens=1500):
        p = text_tok.apply_chat_template([{"role": "user", "content": q}], tokenize=False, add_generation_prompt=True,
                                         enable_thinking=True)
        enc = text_tok(p, return_tensors="pt", add_special_tokens=False).to(model.device)
        out = model.generate(**enc, max_new_tokens=max_new_tokens, temperature=1.0, top_p=0.95, top_k=20, do_sample=True)
        return text_tok.decode(out[0][enc["input_ids"].shape[1]:], skip_special_tokens=False)

    print(ask("A says: 'B is a knave.' B says: 'A and C are the same type.' C says nothing. Who is a knight and who is a knave? "
              "List every person as '(1) Name is a knight/knave'."))

    # ---------------- 7. Save the adapter to the Volume ----------------

    import shutil
    from datetime import datetime, timezone
    model.save_pretrained(OUT_DIR)          # saves only the LoRA adapter, not the 4B base
    tokenizer.save_pretrained(OUT_DIR)
    info = {"base_model": MODEL_NAME, "purpose": "reasoning & logic (thinking mode)", "lora_r": LORA_R, "lora_alpha": LORA_ALPHA,
            "max_seq": MAX_SEQ, "epochs": EPOCHS, "learning_rate": LEARNING_RATE, "train_rows": len(train_ds),
            "mix": dict(Counter(r["source"] for r in train_rows)), "train_loss": round(stats.training_loss, 4),
            "accuracy_before": acc_before, "accuracy_after": acc_after,
            "serve_with": "enable_thinking=True for reasoning. Tutor replies: enable_thinking=False",
            "finished_utc": datetime.now(timezone.utc).isoformat()}
    json.dump(info, open(f"{OUT_DIR}/run_info.json", "w"), indent=2)
    print(shutil.make_archive(OUT_DIR, "zip", OUT_DIR))
    print(json.dumps(info, indent=2))

    if HUB_REPO:
        token = os.environ["HF_TOKEN"]   # passed in from your shell by the `secrets=` line on train()
        model.push_to_hub(HUB_REPO, token=token, private=True)
        tokenizer.push_to_hub(HUB_REPO, token=token, private=True)
        print("pushed to", HUB_REPO)
    volume.commit()   # make the adapter + zip visible to `modal volume get`
    return info


@app.local_entrypoint()
def main(
    smoke: bool = False,
    fresh: bool = False,
    max_seq: int = DEFAULTS["MAX_SEQ"],
    lora_r: int = DEFAULTS["LORA_R"],
    lr: float = DEFAULTS["LEARNING_RATE"],
    epochs: int = DEFAULTS["EPOCHS"],
    batch: int = DEFAULTS["BATCH"],
    grad_accum: int = DEFAULTS["GRAD_ACCUM"],
    no_eval: bool = False,
    hub_repo: str = "",
):
    # Every flag maps to one setting; anything not passed keeps its DEFAULTS value.
    cfg = dict(SMOKE_TEST=smoke, MAX_SEQ=max_seq, LORA_R=lora_r, LORA_ALPHA=lora_r, LEARNING_RATE=lr,
               EPOCHS=epochs, BATCH=batch, GRAD_ACCUM=grad_accum, RUN_ACCURACY_EVAL=not no_eval, HUB_REPO=hub_repo)
    if hub_repo and not os.environ.get("HF_TOKEN"):
        raise SystemExit("--hub-repo needs HF_TOKEN set in this shell (export HF_TOKEN=...)")
    print(f"Starting on a {GPU}. Watch it live at https://modal.com/apps")
    info = train.remote(json.dumps(cfg), fresh=fresh)
    print(json.dumps(info, indent=2))
    tag = "smoke" if smoke else "full"
    print(f"\nDownload the adapter:\n  modal volume get qwen35-4b-lora {tag}/qwen35-4b-reasoning-lora.zip .")
