"""Ask a model server every question in a set, save replies (resumable), then grade them exactly.

    set -a; source .env; set +a
    python LLM/eval/accuracy_400/run_eval.py gemma   # LLM_BACKEND_URL / LLM_BACKEND_TOKEN, gemma_* sets
    python LLM/eval/accuracy_400/run_eval.py humex   # HUMEX_MODEL_URL / HUMEX_MODEL_TOKEN, humex_* sets
    python LLM/eval/accuracy_400/run_eval.py report  # accuracy tables from saved replies

Calls the raw model (OpenAI-style /v1/chat/completions), not the tutoring pipeline, with one neutral instruction so
both models are judged on the same thing: is the final answer right.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

import requests

HERE = Path(__file__).parent
SETS, RESULTS = HERE / "sets", HERE / "results"
SYSTEM = ("You are a careful maths and Python tutor. Work the problem out briefly, step by step. "
          "Then write the final answer alone on the last line in the form 'Answer: <answer>'. "
          "For maths give an integer or a fraction in lowest terms like 7/12. "
          "For Python give exactly what the program prints.")
MODELS = {"gemma": ("LLM_BACKEND_URL", "LLM_BACKEND_TOKEN"), "humex": ("HUMEX_MODEL_URL", "HUMEX_MODEL_TOKEN")}
WORKERS = 2  # the server queues at most 3; 2 keeps the GPU busy without 503s
_lock = threading.Lock()


# ------------------------------------------------------------------ grading
def extract(reply: str) -> tuple[str | None, bool]:
    """(final answer, followed the 'Answer:' format)."""
    hits = re.findall(r"(?im)^\s*\**\s*(?:final\s+)?answer\s*\**\s*[:：]\s*\**\s*(.+?)\s*$", reply)
    if hits:
        return hits[0], True  # first answer: the old server lets Gemma keep writing after it
    boxed = re.findall(r"\\boxed\{([^{}]+)\}", reply)
    if boxed:
        return boxed[-1], False
    lines = [l.strip() for l in reply.strip().splitlines() if l.strip()]
    last = lines[-1] if lines else None
    if last:  # plain-sentence finals: "The final answer is 11/24." / "The code prints 'ram'."
        m = re.search(r"(?i)(?:final answer is|answer is|code prints|it prints|output is|prints)\s*:?\s*(.+?)\.?\s*$", last)
        if m:
            return m[1], False
    return last, False


def clean(text: str) -> str:
    text = text.strip().strip("*").strip()
    if text.startswith("`") and text.endswith("`"):
        text = text.strip("`").strip()
    return text


def as_number(text: str) -> Fraction | None:
    t = clean(text).rstrip(".")
    t = re.sub(r"^\s*[a-zA-Z]\s*=\s*", "", t)          # "x = 3"
    t = re.sub(r"\\d?frac\{(-?\d+)\}\{(-?\d+)\}", r"\1/\2", t)
    t = t.replace("$", "").replace(",", "").replace("₹", "").replace("rupees", "").replace("Rs", "").strip()
    t = t.replace("−", "-").replace(" ", "")
    try:
        return Fraction(t)
    except (ValueError, ZeroDivisionError):
        m = re.fullmatch(r"(-?\d+)/(-?\d+)", t)
        return Fraction(int(m[1]), int(m[2])) if m and int(m[2]) else None


def correct(row: dict, reply: str) -> tuple[bool, bool, str | None]:
    got, formatted = extract(reply)
    if got is None:
        return False, False, None
    if row["subject"] == "math":
        n = as_number(got)
        return (n is not None and n == Fraction(row["answer"])), formatted, got
    g = clean(got)
    if len(g) > 1 and g[0] == g[-1] and g[0] in "'\"" and g[1:-1].strip() and g[1:-1] != row["answer"][1:-1]:
        g = g[1:-1]  # the model quoted the printed text
    squash = lambda s: re.sub(r"\s+", "", s)  # spacing such as ['a','b'] vs ['a', 'b'] is not a real mistake
    ok = squash(g) == squash(row["answer"])
    return ok, formatted, got


# ------------------------------------------------------------------ running
def ask(url: str, token: str, question: str) -> tuple[str, float]:
    body = {"messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": question}],
            "max_tokens": int(os.getenv("EVAL_MAX_TOKENS", "512")), "temperature": 0}
    for attempt in range(6):
        started = time.time()
        try:
            res = requests.post(f"{url.rstrip('/')}/v1/chat/completions", json=body, timeout=300,
                                headers={"Authorization": f"Bearer {token}"})
            if res.status_code in (429, 503):
                time.sleep(5 * (attempt + 1)); continue
            res.raise_for_status()
            text = res.text.strip().splitlines()[-1]  # server may send keep-alive blank lines first
            return json.loads(text)["choices"][0]["message"]["content"], time.time() - started
        except (requests.RequestException, ValueError, KeyError) as exc:
            if attempt == 5:
                raise
            print(f"  retry after {type(exc).__name__}: {exc}", flush=True)
            time.sleep(10)
    raise RuntimeError("server kept refusing")


def run(model: str) -> None:
    url_key, tok_key = MODELS[model]
    url, token = os.environ[url_key], os.environ[tok_key]
    RESULTS.mkdir(exist_ok=True)
    for subject in ("math", "python"):
        rows = [json.loads(l) for l in (SETS / f"{model}_{subject}.jsonl").read_text().splitlines()]
        out = RESULTS / f"{model}_{subject}.jsonl"
        done = {json.loads(l)["id"] for l in out.read_text().splitlines()} if out.exists() else set()
        todo = [r for r in rows if r["id"] not in done]
        print(f"{model} {subject}: {len(done)} done, {len(todo)} to go", flush=True)

        def one(row: dict) -> None:
            reply, secs = ask(url, token, row["question"])
            ok, formatted, got = correct(row, reply)
            with _lock:
                with out.open("a") as f:
                    f.write(json.dumps({**row, "reply": reply, "got": got, "correct": ok, "formatted": formatted,
                                        "seconds": round(secs, 1)}) + "\n")
                print(f"  {row['id']} {'OK ' if ok else 'BAD'} {secs:5.1f}s  want={row['answer']!r} got={got!r}", flush=True)

        with ThreadPoolExecutor(WORKERS) as pool:
            list(pool.map(one, todo))


def report() -> None:
    for model in MODELS:
        total_ok = total = 0
        for subject in ("math", "python"):
            path = RESULTS / f"{model}_{subject}.jsonl"
            if not path.exists():
                continue
            rows = [json.loads(l) for l in path.read_text().splitlines()]
            # regrade from saved replies so grading fixes apply without re-asking the model
            for r in rows:
                r["correct"], r["formatted"], r["got"] = correct(r, r["reply"])
            ok = sum(r["correct"] for r in rows)
            fmt = sum(r["formatted"] for r in rows)
            secs = sum(r["seconds"] for r in rows) / max(len(rows), 1)
            total_ok += ok; total += len(rows)
            print(f"{model:6} {subject:7} {ok:3}/{len(rows)} = {100 * ok / max(len(rows), 1):5.1f}%   "
                  f"used 'Answer:' format {fmt}/{len(rows)}   avg {secs:.1f}s")
            kinds: dict[str, list[int]] = {}
            for r in rows:
                kinds.setdefault(r["kind"], [0, 0])
                kinds[r["kind"]][0] += r["correct"]; kinds[r["kind"]][1] += 1
            print("         " + "  ".join(f"{k}:{a}/{b}" for k, (a, b) in kinds.items()))
        if total:
            print(f"{model:6} overall {total_ok}/{total} = {100 * total_ok / total:.1f}%\n")


if __name__ == "__main__":
    {"gemma": lambda: run("gemma"), "humex": lambda: run("humex"), "report": report}[sys.argv[1]]()
