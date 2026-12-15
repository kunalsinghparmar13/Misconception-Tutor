"""Fresh test set: questions neither the base nor the fine-tuned models have trained or been tested on.

    set -a; source .env; set +a
    python LLM/eval/fresh_eval/run_fresh.py run gemma_base    # Gemma with the LoRA off
    python LLM/eval/fresh_eval/run_fresh.py run gemma         # gemma-v2 (live)
    python LLM/eval/fresh_eval/run_fresh.py run qwen_base     # Qwen with the LoRA off, thinking on
    python LLM/eval/fresh_eval/run_fresh.py run solver        # Humex solver v5 (live), thinking on
    python LLM/eval/fresh_eval/run_fresh.py report
    python LLM/eval/fresh_eval/run_fresh.py compare gemma gemma_base

The 600 items (data/items.jsonl, built once with a fixed seed, not committed because both sources are CC BY-NC):

  malrule_cra  150  MalruleLib (ACL 2026), problems generated with a new seed (20261215), none in the published set.
                    Solve the problem correctly.
  malrule_mra  150  MalruleLib pairs from the same new seed: see one wrong student answer with its steps, predict
                    what that student answers on a new problem (misconception reasoning).
  pymeta       300  PyMETA (NeurIPS 2026 workshop) official test split, random sample: label a real student's
                    Python submission with one of 14 classes (no error, logic error, SyntaxError, NameError, ...).

Every item uses the dataset's own prompt. MalruleLib answers are compared to the generator's computed answer
(equal strings, equal numbers, or SymPy-equal expressions). PyMETA uses the official label parser and gold mapping.
The base arms send "adapter": "base", so the live adapters keep serving the app. Resumes: finished ids are skipped.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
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
DATA = HERE / "data" / "items.jsonl"
RESULTS = HERE / "results"
THINK = {"chat_template_kwargs": {"enable_thinking": True}}
MODELS = {  # name: (url env, token env, extra body, max_tokens). Same budget for base and tuned of one family.
    "gemma_base": ("LLM_BACKEND_URL", "LLM_BACKEND_TOKEN", {"adapter": "base"}, 1000),
    "gemma": ("LLM_BACKEND_URL", "LLM_BACKEND_TOKEN", {}, 1000),
    "qwen_base": ("HUMEX_MODEL_URL", "HUMEX_MODEL_TOKEN", {"adapter": "base", **THINK}, 2000),
    "solver": ("HUMEX_MODEL_URL", "HUMEX_MODEL_TOKEN", {"adapter": "solver"}, 2000),
    "gemma_think": ("LLM_BACKEND_URL", "LLM_BACKEND_TOKEN", dict(THINK), 1000),
}
TR = standard_transformations + (implicit_multiplication_application, convert_xor)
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
            return data["choices"][0]["message"]["content"] or "", time.time() - started
        except (requests.RequestException, ValueError, KeyError) as exc:
            print(f"  retry after {type(exc).__name__}: {str(exc)[:100]}", flush=True)
            time.sleep(20)
    raise RuntimeError("server kept failing")


# ------------------------------------------------------------------ MalruleLib grading

def response_of(reply: str) -> str:
    """The value of the last {"Response": "..."}; else the last 'Response:' line; else the last line."""
    hits = re.findall(r'"Response"\s*:\s*"((?:[^"\\]|\\.)*)"', reply)
    if hits:
        return hits[-1].replace('\\"', '"')
    hits = re.findall(r'Response\W{0,3}\s*(.+)', reply)
    if hits:
        return hits[-1].strip().strip("`*\"'{} ")
    lines = [ln for ln in reply.strip().splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def _norm(s: str) -> str:
    s = str(s).lower().replace("²", "^2").replace("³", "^3").replace("×", "x").replace("−", "-").replace("·", "*")
    s = re.sub(r"\\[()\[\]]|\$|\\boxed|\\text|\\,|\*\*", lambda m: "^" if m.group() == "**" else "", s)
    s = re.sub(r"\s+|\*", "", s).rstrip(".")
    return s


_NUM = re.compile(r"-?\d+(?:\.\d+)?(?:\s*/\s*-?\d+(?:\.\d+)?)?(?:\s*(?:x|×|\*|e)\s*10\s*\^\s*\(?-?\d+\)?)?")


def _value(tok: str):
    tok = tok.replace(" ", "").replace("×", "x").replace("*", "x")
    m = re.fullmatch(r"(-?[\d.]+)(?:x|e)10\^\(?(-?\d+)\)?", tok)
    if m:
        return float(m.group(1)) * 10 ** int(m.group(2))
    if "/" in tok:
        a, b = tok.split("/")
        return float(a) / float(b) if float(b) else math.nan
    return float(tok)


def _numbers(s: str) -> list:
    return [_value(t) for t in _NUM.findall(str(s).replace(",", ""))]


def _close(a: float, b: float, gold_tok: str) -> bool:
    if math.isnan(a) or math.isnan(b):
        return False
    return abs(a - b) <= 1e-6 + 1e-4 * abs(b)  # no rounding to the gold's places: rounding is a malrule itself


def _has_variable(s: str) -> bool:
    return bool(re.search(r"(?<![a-z])[a-z](?![a-z])", str(s).lower().replace("x 10", "").replace("x10", "")))


def _same(x, y, shape: bool) -> bool:
    # shape=True: SymPy's evaluated tree must match, so order does not matter but factored vs expanded does.
    return x == y if shape else sp.simplify(x - y) == 0


def _sympy_equal(a: str, b: str) -> bool:
    try:
        sa, sb = (x.replace("^", "**") for x in (_norm(a), _norm(b)))
        shape = "(" in sa or "(" in sb
        if sa.count("=") != sb.count("=") or sa.count("=") > 1:
            return False
        if "=" in sa:
            (la, ra), (lb, rb) = sa.split("="), sb.split("=")
            return _same(parse_expr(la, transformations=TR), parse_expr(lb, transformations=TR), shape) and \
                _same(parse_expr(ra, transformations=TR), parse_expr(rb, transformations=TR), shape)
        return _same(parse_expr(sa, transformations=TR), parse_expr(sb, transformations=TR), shape)
    except Exception:  # noqa: BLE001 - any parse failure means "not shown equal"
        return False


_NOTE = re.compile(r"\((?=[^)]*[a-z]{3,})[^)]*\)", re.I)  # "(cannot be factored)", "(Note: ...)"


def _plus_minus(s: str) -> str:
    return re.sub(r"±\s*(\d+(?:\.\d+)?)", r"\1, -\1", s)


def math_equal(pred: str, gold: str) -> bool:
    if not str(pred).strip():
        return False
    pred, gold = _plus_minus(_NOTE.sub("", str(pred))).strip(), _plus_minus(_NOTE.sub("", str(gold))).strip()
    p, g = _norm(pred), _norm(gold)
    if p == g:
        return True
    if not re.search(r"\d", g):  # a text answer such as "No real solution": the whole words must appear
        return bool(re.search(r"(?<![a-z])" + re.escape(gold.lower().strip()) + r"(?![a-z])", pred.lower()))
    if not _has_variable(gold):  # numbers, units or lists of numbers: compare every number in order
        gn, pn = _numbers(gold), _numbers(pred)
        gtoks = _NUM.findall(str(gold).replace(",", ""))
        return len(gn) == len(pn) and all(_close(a, b, t) for a, b, t in zip(pn, gn, gtoks))
    # With brackets the form must match: "3(x+1)^2" is not accepted for "3(x^2+2x+1)" (factoring is the point).
    return _sympy_equal(pred, gold)


# ------------------------------------------------------------------ PyMETA grading (official mapping and parser)

ERROR_IDS = {"No error": 0, "LogicError": 1, "SyntaxError": 2, "NameError": 3, "TypeError": 4, "IndentationError": 5,
             "UnboundLocalError": 6, "KeyError": 7, "IndexError": 8, "EOFError": 9, "RecursionError": 10,
             "ValueError": 11, "TabError": 12, "Other errors": 13}
ID_NAMES = {v: k for k, v in ERROR_IDS.items()}
LOOKUP = {k.lower().replace(" ", ""): v for k, v in ERROR_IDS.items()}
_MD = re.compile(r"[*_`~#]+")
_PREFIX = re.compile(r"^\s*(?:predicted\s*label|final\s*answer|label|answer|output|classification)\s*[:\-]\s*", re.I)


def gold_label(name: str) -> int:
    name = str(name).strip()
    if name in ERROR_IDS:
        return ERROR_IDS[name]
    key = name.lower().replace(" ", "")
    if key in LOOKUP:
        return LOOKUP[key]
    return 13 if key.endswith(("error", "errors", "warning", "exception")) else -1


def _label_line(text: str):
    text = _PREFIX.sub("", _MD.sub("", text).strip()).strip()
    if not text:
        return None
    m = re.search(r"([A-Za-z][A-Za-z ]*?errors?)\s*\(\s*#?\s*(\d{1,2})\s*\)", text, re.I)
    if m and 0 <= int(m.group(2)) <= 13:
        return int(m.group(2))
    m = re.match(r"^(\d{1,2})\b[\s:.\-]*(.*)$", text)
    if m and 0 <= int(m.group(1)) <= 13:
        return int(m.group(1))
    key = text.lower().replace(" ", "").rstrip(".")
    return LOOKUP.get(key)


def predicted_label(reply: str) -> int:
    lines = [ln for ln in (reply or "").splitlines() if ln.strip()]
    for cands in ([ln for ln in lines if _PREFIX.search(_MD.sub("", ln).strip())], lines):
        for ln in reversed(cands):
            hit = _label_line(ln)
            if hit is not None:
                return hit
    return -1


def coarse(label: int) -> str:
    return "no_error" if label == 0 else "logic" if label == 1 else "explicit" if label > 1 else "none"


# ------------------------------------------------------------------ run / report

def grade(item: dict, reply: str) -> dict:
    if item["set"] == "pymeta":
        g, p = gold_label(item["gold"]), predicted_label(reply)
        return {"correct": p == g, "pred": p, "gold_id": g, "binary_ok": (p == 0) == (g == 0) and p != -1,
                "three_ok": coarse(p) == coarse(g)}
    pred = response_of(reply)
    return {"correct": math_equal(pred, item["gold"]), "pred": pred[:200],
            "said_other": math_equal(pred, item["wrong"])}


def run(name: str) -> None:
    items = [json.loads(line) for line in DATA.open(encoding="utf-8")]
    out = RESULTS / f"{name}.jsonl"
    RESULTS.mkdir(exist_ok=True)
    done = {json.loads(line)["id"] for line in out.open()} if out.exists() else set()
    todo = [it for it in items if it["id"] not in done]
    print(f"{name}: {len(done)} done, {len(todo)} to go", flush=True)

    def one(it):
        reply, secs = ask(name, it["messages"])
        g = grade(it, reply)
        rec = {"id": it["id"], "set": it["set"], "area": it["area"], "category": it["category"],
               "seconds": round(secs, 1), **g, "reply": reply}
        with _lock, out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"{it['id']:22} {it['set']:12} {'OK ' if g['correct'] else 'BAD'} {secs:5.1f}s", flush=True)

    with ThreadPoolExecutor(2) as ex:
        list(ex.map(one, todo))


def load(name: str) -> dict:
    f = RESULTS / f"{name}.jsonl"
    return {json.loads(line)["id"]: json.loads(line) for line in f.open()} if f.exists() else {}


def pct(rows) -> str:
    rows = list(rows)
    return f"{100 * sum(r['correct'] for r in rows) / len(rows):5.1f}% ({len(rows)})" if rows else "   -"


def report() -> None:
    for name in MODELS:
        r = list(load(name).values())
        if not r:
            continue
        py = [x for x in r if x["set"] == "pymeta"]
        print(f"== {name}  ({len(r)}/600, median {sorted(x['seconds'] for x in r)[len(r) // 2]}s)")
        print(f"   maths (MalruleLib)  {pct(x for x in r if x['area'] == 'maths')}   "
              f"solve {pct(x for x in r if x['set'] == 'malrule_cra')}   "
              f"predict-student {pct(x for x in r if x['set'] == 'malrule_mra')}")
        if py:
            print(f"   python (PyMETA)     {pct(py)}   binary {100 * sum(x['binary_ok'] for x in py) / len(py):.1f}%"
                  f"   3-class {100 * sum(x['three_ok'] for x in py) / len(py):.1f}%"
                  f"   unparsed {sum(x['pred'] == -1 for x in py)}")
        print(f"   OVERALL             {pct(r)}   empty replies {sum(not x['reply'].strip() for x in r)}")


def compare(a: str, b: str) -> None:
    ra, rb = load(a), load(b)
    ids = sorted(set(ra) & set(rb))
    print(f"{a} vs {b} on {len(ids)} shared items")
    groups = defaultdict(list)
    for i in ids:
        for key in ("all", ra[i]["area"], ra[i]["set"]):
            groups[key].append((ra[i]["correct"], rb[i]["correct"]))
    for key in ("maths", "malrule_cra", "malrule_mra", "python", "all"):
        g = groups.get(key)
        if not g:
            continue
        n = len(g)
        d = [int(x) - int(y) for x, y in g]
        mean = sum(d) / n
        se = math.sqrt(sum((v - mean) ** 2 for v in d) / max(n - 1, 1) / n)
        print(f"  {key:12} {a} {100 * sum(x for x, _ in g) / n:5.1f}%  {b} {100 * sum(y for _, y in g) / n:5.1f}%"
              f"  diff {100 * mean:+5.1f} (SE {100 * se:.1f})  n={n}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "report"
    if cmd == "run":
        run(sys.argv[2])
    elif cmd == "compare":
        compare(sys.argv[2], sys.argv[3])
    else:
        report()
