"""Teach a model from its OWN answers that were proven right ("rejection sampling" / self-distillation).

    PYTHONPATH=.:src:LLM python LLM/train/build_verified_data.py --model-url http://<pc>:8002 --token-env HUMEX_MODEL_TOKEN \
        --out LLM/data/verified/humex.jsonl [--maths 400] [--code 300] [--samples 3]

For each training problem the model answers up to --samples times (temperature 0.7) in the app's own solver format.
An answer is kept only if an exact check passes:
  * maths: GSM8K train problems; the "Final answer:" number must equal the dataset's answer
  * code:  MBPP train problems; the code must pass the dataset's assert tests when actually run
The first passing answer per problem becomes one chat row (system + user exactly as the app's SolverAgent builds
them), so fine-tuning on these rows teaches the model the app's format with answers that are guaranteed correct,
in its own words. Problems it never gets right are written to <out>.misses.jsonl (useful for a harder curriculum).

Why this helps: the benchmark showed both models often *can* solve a problem but lose it to format slips or one bad
step. Training on their own verified successes reinforces the good path, and no label can be wrong.
Only TRAIN splits are used, never benchmark test questions, so the benchmark scores stay honest.
The run resumes: problems already in --out or the misses file are skipped.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "LLM"), str(ROOT)]

from tutor_agents import parsing, prompts  # noqa: E402

GSM8K = "https://huggingface.co/datasets/openai/gsm8k/resolve/main/main/train-00000-of-00001.parquet"
MBPP = "https://huggingface.co/datasets/google-research-datasets/mbpp/resolve/main/full/train-00000-of-00001.parquet"
_lock = threading.Lock()


def load_parquet(url: str):
    import pandas as pd

    res = requests.get(url, timeout=120)
    res.raise_for_status()
    return pd.read_parquet(io.BytesIO(res.content)).to_dict("records")


def maths_problems(n: int, rng: random.Random) -> list:
    rows = load_parquet(GSM8K)
    rng.shuffle(rows)
    out = []
    for i, r in enumerate(rows[:n]):
        gold = r["answer"].split("####")[-1].strip().replace(",", "")
        user = (
            "Task: solve this maths problem yourself and show the steps. Do not ask the learner anything. "
            "Start with 'Steps:' as a numbered list and work it out, then write 'Final answer:' on its own "
            "line, then 'Check:'.\n\n"
            f"Problem: {r['question']}\n"
        )
        out.append({"id": f"gsm8k-{i}", "kind": "maths", "system": prompts.SOLVER_MATH, "user": user, "gold": gold})
    return out


def code_problems(n: int, rng: random.Random) -> list:
    rows = load_parquet(MBPP)
    rng.shuffle(rows)
    out = []
    for r in rows[:n]:
        tests = list(r["test_list"])
        user = (
            "Task: write the corrected, complete Python program for the learner's problem below. "
            "Do not ask questions. Start your reply with 'Corrected code:'.\n\n"
            f"Learner's problem:\n{r['text']}\nYour code must pass this test:\n{tests[0]}\n"
        )
        out.append({"id": f"mbpp-{r['task_id']}", "kind": "code", "system": prompts.SOLVER_CODE, "user": user,
                    "tests": tests, "setup": r.get("test_setup_code") or ""})
    return out


def number(text: str):
    found = re.findall(r"-?\d[\d,]*(?:\.\d+)?", text or "")
    if not found:
        return None
    try:
        return float(found[-1].replace(",", ""))
    except ValueError:
        return None


def passes(problem: dict, reply: str) -> bool:
    if problem["kind"] == "maths":
        got = number(parsing.find_last_field(reply, ["final answer"]) or "")
        return got is not None and abs(got - float(problem["gold"])) < 1e-6
    code = parsing.first_python_block(reply) or parsing.unfenced_python(reply)
    if not code:
        return False
    program = "\n".join([problem["setup"], code, *problem["tests"]])
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "prog.py"
        path.write_text(program)
        try:  # isolated interpreter, empty working folder, time limit
            run = subprocess.run([sys.executable, "-I", str(path)], capture_output=True, timeout=10, cwd=d)
        except subprocess.TimeoutExpired:
            return False
    return run.returncode == 0


class ServerBusy(Exception):
    """The model server could not answer (busy or unreachable). Never counted as a wrong answer."""


def ask(url: str, token: str, problem: dict, temperature: float) -> str:
    import time

    body = {"messages": [{"role": "system", "content": problem["system"]}, {"role": "user", "content": problem["user"]}],
            "max_tokens": 700, "temperature": temperature}
    for attempt in range(12):
        try:
            res = requests.post(f"{url.rstrip('/')}/v1/chat/completions", json=body, timeout=600,
                                headers={"Authorization": f"Bearer {token}"})
            if res.status_code in (429, 502, 503):  # queue full: wait and try again
                time.sleep(min(20 * (attempt + 1), 120))
                continue
            res.raise_for_status()
            return json.loads(res.text.strip().splitlines()[-1])["choices"][0]["message"]["content"]
        except (requests.RequestException, ValueError, KeyError):
            time.sleep(min(20 * (attempt + 1), 120))
    raise ServerBusy(problem["id"])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-url", required=True)
    ap.add_argument("--token-env", required=True, help="name of the env var holding the server token")
    ap.add_argument("--out", required=True)
    ap.add_argument("--maths", type=int, default=400)
    ap.add_argument("--code", type=int, default=300)
    ap.add_argument("--samples", type=int, default=3)
    ap.add_argument("--workers", type=int, default=1, help="parallel requests; the server queues at most 3")
    ap.add_argument("--seed", type=int, default=11)
    args = ap.parse_args()
    token = os.environ[args.token_env]
    rng = random.Random(args.seed)
    problems = maths_problems(args.maths, rng) + code_problems(args.code, rng)
    out, misses = Path(args.out), Path(args.out).with_suffix(".misses.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    for f in (out, misses):
        if f.exists():
            done |= {json.loads(l)["id"] for l in f.read_text().splitlines() if l.strip()}
    todo = [p for p in problems if p["id"] not in done]
    print(f"{len(done)} done, {len(todo)} to go", flush=True)
    stats = {"kept": 0, "missed": 0}

    def one(p: dict) -> None:
        reply = ""
        for k in range(args.samples):
            try:
                reply = ask(args.model_url, token, p, 0.0 if k == 0 else 0.7)  # greedy first, then varied tries
            except ServerBusy:
                print(f"  {p['id']:14} skipped: server busy (will be retried on the next run)", flush=True)
                return
            if reply and passes(p, reply):
                row = {"id": p["id"], "kind": p["kind"], "attempt": k + 1,
                       "messages": [{"role": "system", "content": p["system"]}, {"role": "user", "content": p["user"]},
                                    {"role": "assistant", "content": reply.strip()}]}
                with _lock:
                    with out.open("a") as f:
                        f.write(json.dumps(row) + "\n")
                    stats["kept"] += 1
                    print(f"  {p['id']:14} kept (try {k + 1})  kept={stats['kept']} missed={stats['missed']}", flush=True)
                return
        with _lock:
            with misses.open("a") as f:
                f.write(json.dumps({"id": p["id"], "kind": p["kind"], "last_reply": reply[:1500]}) + "\n")
            stats["missed"] += 1
            print(f"  {p['id']:14} missed", flush=True)

    with ThreadPoolExecutor(args.workers) as pool:
        list(pool.map(one, todo))
    print(f"done: kept {stats['kept']}, missed {stats['missed']}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
