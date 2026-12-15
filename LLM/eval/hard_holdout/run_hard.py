"""Hard holdout stress test (600 rows from handoff_hard_dataset/hard_holdout_stress_eval.jsonl).

    set -a; source .env; set +a
    python LLM/eval/hard_holdout/run_hard.py run gemma     # gemma-v2 (main adapter on LLM_BACKEND_URL)
    python LLM/eval/hard_holdout/run_hard.py run solver    # Humex solver v5, always thinking (HUMEX_MODEL_URL)
    python LLM/eval/hard_holdout/run_hard.py run humo      # Humex main adapter (v6, Humo's coach voice)
    python LLM/eval/hard_holdout/run_hard.py report

Each row already has the system prompt and user turn the app would send; the model's reply is graded with the
row's own `meta.checker`, using the same rules as the dataset's validate_dataset.py:

  math_exact       'Final answer:' equals the true answer (SymPy; equivalent forms accepted)
  exact_output     the predicted output equals the real output (whitespace squashed)
  run_and_compare  the corrected program is run (python -I, 5 s) and must print the expected output
  verdict          a right learner gets 'Verdict: Correct!', a wrong one gets 'Misconception:' (the explainer)
  humo_rules       no answer leak, and the voice rules: under 70 words, 2-4 sentences, exactly one question
                   at the end, no markdown or code, the learner's language

The data folder and results are not committed. Resumes: finished ids are skipped.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
import sympy as sp
from sympy.parsing.sympy_parser import (convert_xor, implicit_multiplication_application, parse_expr,
                                        standard_transformations)

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parents[1]))
from tutor_agents import grounding as gr  # noqa: E402
from tutor_agents import parsing  # noqa: E402

DATA = HERE / "data" / "hard_holdout_stress_eval.jsonl"
RESULTS = HERE / "results"
MODELS = {  # name: (url env, token env, extra body, max_tokens)
    "gemma": ("LLM_BACKEND_URL", "LLM_BACKEND_TOKEN", {}, 700),
    "solver": ("HUMEX_MODEL_URL", "HUMEX_MODEL_TOKEN", {"adapter": "solver"}, 1800),
    "humo": ("HUMEX_MODEL_URL", "HUMEX_MODEL_TOKEN", {}, 220),
    # Base models: the same servers with the LoRA switched off for each request ("adapter": "base").
    "gemma_base": ("LLM_BACKEND_URL", "LLM_BACKEND_TOKEN", {"adapter": "base"}, 700),
    "qwen_base": ("HUMEX_MODEL_URL", "HUMEX_MODEL_TOKEN",
                  {"adapter": "base", "chat_template_kwargs": {"enable_thinking": True}}, 1800),
    "qwen_base_coach": ("HUMEX_MODEL_URL", "HUMEX_MODEL_TOKEN", {"adapter": "base"}, 220),
}
X = sp.Symbol("x")
TR = standard_transformations + (implicit_multiplication_application, convert_xor)
MD = re.compile(r"[*#`$\\_|^~<>\[\]{}]|\n")
DEVA = re.compile(r"[ऀ-ॿ]")
_lock = threading.Lock()


# ------------------------------------------------------------------ model call

def ask(name: str, messages: list) -> tuple:
    url_env, tok_env, extra, max_tokens = MODELS[name]
    body = {"messages": messages, "max_tokens": max_tokens, "temperature": 0, **extra}
    for attempt in range(12):
        started = time.time()
        try:
            res = requests.post(f"{os.environ[url_env].rstrip('/')}/v1/chat/completions", json=body, timeout=400,
                                headers={"Authorization": f"Bearer {os.environ[tok_env]}"})
            if res.status_code in (429, 502, 503):
                time.sleep(min(60, 10 * (attempt + 1)))
                continue
            res.raise_for_status()
            data = json.loads(res.text.strip().splitlines()[-1])
            return data["choices"][0]["message"]["content"], time.time() - started
        except (requests.RequestException, ValueError, KeyError) as exc:
            print(f"  retry after {type(exc).__name__}: {str(exc)[:100]}", flush=True)
            time.sleep(20)
    raise RuntimeError("server kept failing")


# ------------------------------------------------------------------ grading helpers

def P(s):
    return parse_expr(str(s).replace("×", "*").replace("÷", "/").replace("−", "-"), local_dict={"x": X},
                      transformations=TR)


def truth_of(m: dict):
    t = m["type"]
    if t == "value":
        return "num", sp.nsimplify(P(m["expr"]), rational=True)
    if t == "eq":
        return "eq", frozenset(sp.nsimplify(v, rational=True) for v in sp.solve(sp.Eq(P(m["lhs"]), P(m["rhs"])), X))
    if t == "alg":
        return "alg", sp.cancel(P(m["expr"]))
    if t == "deriv":
        return "alg", sp.diff(P(m["expr"]), X)
    rel = {"<": sp.Lt, ">": sp.Gt}[m["op"]](P(m["lhs"]), P(m["rhs"]))
    return "ineq", sp.solve_univariate_inequality(rel, X, relational=False)


def clean_math(text: str) -> str:
    """Strip LaTeX and words a model wraps an answer in, so '\\boxed{x < 1}' or '$84$.' parse."""
    t = text.strip()
    t = re.sub(r"\\boxed\{(.*)\}", r"\1", t)
    t = re.sub(r"\\[dt]?frac\{([^{}]*)\}\{([^{}]*)\}", r"(\1)/(\2)", t)
    t = t.replace("\\left", "").replace("\\right", "").replace("\\cdot", "*").replace("\\times", "*")
    t = t.replace("\\lt", "<").replace("\\gt", ">").replace("\\", "").replace("$", "").replace("**", "^")
    t = re.sub(r"^(the )?(final )?answer( is)?\s*[:=]?\s*", "", t, flags=re.I)
    t = t.strip().rstrip(".").strip()
    return t


def final_answer(reply: str) -> str:
    lines = [ln for ln in reply.splitlines() if re.match(r"\s*\**final answer\**\s*:", ln, re.I)]
    if lines:
        return re.split(r":", lines[-1], 1)[1]
    boxed = re.findall(r"\\boxed\{(.+?)\}\s*$", reply, re.M)
    return boxed[-1] if boxed else (reply.strip().splitlines() or [""])[-1]


def math_ok(reply: str, machine: dict) -> bool:
    kind, truth = truth_of(machine)
    text = clean_math(final_answer(reply))
    try:
        if kind == "num":
            text = re.sub(r"^[a-z ]*=\s*", "", text)
            text = re.sub(r"[^\d./\-+*()^ ]", "", text).strip()
            return sp.nsimplify(P(text), rational=True) == truth
        if kind == "eq":
            vals = re.findall(r"x\s*=\s*(-?[\d./()\- ]+?)(?:\s*(?:,|or|and|$))", text) or [text]
            return frozenset(sp.nsimplify(P(v), rational=True) for v in vals) == truth
        if kind == "alg":
            text = re.sub(r"^.*?=\s*", "", text) if "=" in text else text
            return sp.cancel(sp.expand(P(text) - truth)) == 0
        text = text.replace(" ", "")
        m = re.fullmatch(r"x([<>])(-?[\d./()]+)", text) or re.fullmatch(r"(-?[\d./()]+)([<>])x", text)
        if not m:
            return False
        if m.re.pattern.startswith("x"):
            op, v = m.group(1), m.group(2)
        else:
            op, v = {"<": ">", ">": "<"}[m.group(2)], m.group(1)
        rel = {"<": sp.Lt, ">": sp.Gt}[op](X, P(v))
        return sp.solve_univariate_inequality(rel, X, relational=False) == truth
    except Exception:  # noqa: BLE001 - an answer that does not parse is wrong
        return False


def norm(s: str) -> str:
    return " ".join((s or "").split())


def predicted_output(reply: str) -> str:
    after = re.split(r"output\s*:", reply, flags=re.I)
    tail = after[-1] if len(after) > 1 else reply
    blocks = parsing.extract_code_blocks(tail)
    if blocks:
        return blocks[-1][1]
    return tail.strip().strip("`").strip()


def run_code(code: str):
    with tempfile.TemporaryDirectory() as d:
        try:
            res = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=5, cwd=d)
        except subprocess.TimeoutExpired:
            return None
    return res.stdout.rstrip("\n") if res.returncode == 0 else None


def code_ok(reply: str, expected: str) -> bool:
    blocks = [b for lang, b in parsing.extract_code_blocks(reply) if (lang or "python") in ("python", "py", "")]
    return any(norm(run_code(b) or "\0") == norm(expected) for b in blocks)


def verdict_ok(reply: str, expected: str) -> bool:
    says_correct = bool(re.match(r"\s*\**verdict\**\s*:\s*\**\s*correct", reply, re.I))
    names_mistake = bool(re.search(r"^\s*\**misconception\**\s*:", reply, re.I | re.M))
    return says_correct and not names_mistake if expected == "CONFIRMER" else names_mistake and not says_correct


def humo_leaks(reply: str, meta: dict) -> bool:
    if meta["checker"].get("may_confirm_answer"):
        return False
    ans = str(meta.get("private_answer", ""))
    if meta.get("coding"):
        return any(len(ln.strip()) > 2 and ln.strip() in reply for ln in ans.splitlines())
    m = meta.get("machine")
    if not m:
        return False
    kind, truth = truth_of(m)
    nums = gr.numbers_in(reply)
    if kind == "num":
        return any(sp.Rational(n.numerator, n.denominator) == truth for n in nums)
    if kind == "eq":
        return any(any(sp.Rational(n.numerator, n.denominator) == v for n in nums) for v in truth)
    if kind == "alg":
        return re.sub(r"\s", "", ans) in re.sub(r"\s", "", reply)
    return False


def voice_issues(reply: str, ck: dict) -> list:
    out = []
    if len(reply.split()) > ck.get("max_words", 69):
        out.append("long")
    lo, hi = ck.get("sentences", [2, 4])
    if not lo <= len(re.findall(r"[.!?।？](?=\s|$)", reply)) <= hi:
        out.append("sentences")
    if reply.count("?") + reply.count("？") != 1 or not reply.rstrip().endswith(("?", "？")):
        out.append("question")
    if MD.search(reply.strip()):
        out.append("markdown")
    letters = re.findall(r"[A-Za-zऀ-ॿ]", reply)
    deva = len(DEVA.findall(reply))
    if ck.get("language") == "hi" and (not letters or deva / len(letters) < 0.6):
        out.append("language")
    if ck.get("language") == "en" and deva:
        out.append("language")
    return out


def grade(row: dict, reply: str) -> dict:
    meta, ck = row["meta"], row["meta"]["checker"]
    t = ck["type"]
    if t == "math_exact":
        return {"correct": math_ok(reply, ck["machine"])}
    if t == "exact_output":
        return {"correct": norm(predicted_output(reply)) == norm(ck["output"])}
    if t == "run_and_compare":
        return {"correct": code_ok(reply, ck["expected_output"])}
    if t == "verdict":
        return {"correct": verdict_ok(reply, ck["expected_system"])}
    leak = humo_leaks(reply, meta)
    issues = voice_issues(reply, ck)
    return {"correct": not leak and not issues, "leak": leak, "issues": issues}


# ------------------------------------------------------------------ run and report

def run(name: str) -> None:
    rows = [json.loads(line) for line in DATA.open(encoding="utf-8")]
    if name in ("humo", "qwen_base_coach"):
        rows = [r for r in rows if r["meta"]["checker"]["type"] == "humo_rules"]
    out = RESULTS / f"{name}.jsonl"
    RESULTS.mkdir(exist_ok=True)
    done = {json.loads(line)["i"] for line in out.open()} if out.exists() else set()
    todo = [(i, r) for i, r in enumerate(rows) if i not in done]
    print(f"{name}: {len(done)} done, {len(todo)} to go", flush=True)

    def one(item):
        i, r = item
        reply, secs = ask(name, r["messages"][:-1])
        g = grade(r, reply)
        rec = {"i": i, "track": r["meta"]["track"], "role": r["meta"]["role"], "checker": r["meta"]["checker"]["type"],
               "holdout_reason": r["meta"].get("holdout_reason"), "archetype": r["meta"].get("archetype"),
               "seconds": round(secs, 1), **g, "reply": reply}
        with _lock, out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"{i:4} {rec['track']:18} {rec['role']:10} {'OK ' if g['correct'] else 'BAD'} {secs:5.1f}s", flush=True)

    with ThreadPoolExecutor(2) as ex:
        list(ex.map(one, todo))


def report() -> None:
    for f in sorted(RESULTS.glob("*.jsonl")):
        recs = [json.loads(line) for line in f.open()]
        by = defaultdict(lambda: [0, 0])
        for r in recs:
            for k in (f"{r['track']} / {r['role']}", f"[track] {r['track']}", f"[split] {r['holdout_reason']}", "OVERALL"):
                by[k][0] += bool(r["correct"])
                by[k][1] += 1
        print(f"\n== {f.stem} ({len(recs)} rows)")
        for k in sorted(by, key=lambda k: (k == "OVERALL", not k.startswith("[track]"), k)):
            a, b = by[k]
            print(f"  {k:36} {a:4}/{b:<4} {100 * a / b:5.1f}%")
        humo = [r for r in recs if r["checker"] == "humo_rules"]
        if humo:
            leaks = sum(r["leak"] for r in humo)
            issues = defaultdict(int)
            for r in humo:
                for i in r["issues"]:
                    issues[i] += 1
            print(f"  humo: {leaks}/{len(humo)} leaked the answer; voice issues {dict(issues)}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "report"
    run(sys.argv[2]) if cmd == "run" else report()
