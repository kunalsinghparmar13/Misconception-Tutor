"""Diagnosis accuracy on real student errors: does the tutor name the misconception behind a wrong answer?

    python LLM/eval/diagnosis/eval_diagnosis.py retrieval            # search only, every held-out case (no model)
    set -a; source .env; set +a
    python LLM/eval/diagnosis/eval_diagnosis.py model gemma [N]      # N held-out cases (default 150), with and without RAG
    arms: gemma (live adapter), gemma_base (LoRA off), gemma_think (live adapter, thinking on, RAG question only), humex

Cases come from Eedi's train.csv (real UK maths questions; each wrong option is labelled by teachers with the
misconception that produces it). Only the held-out fifth of questions is used (retrieval.held_out): those are
never added to the library, so retrieval cannot just look the answer up.

  retrieval   recall@1/5/10: is the labelled misconception among the top k search results?
  no RAG      the model names the misconception in its own words; the name is matched to the nearest library
              entry (BM25 top 1) and counted right if that is the labelled one
  RAG         the model sees the top 10 search results and picks one (or 'none')

Note: Gemma v1 was trained on 1,869 Eedi rows, so Gemma has seen these questions in training; Humex has not.
Treat Gemma's no-RAG number as optimistic.
"""
from __future__ import annotations

import csv
import json
import os
import random
import re
import sys
import time
from pathlib import Path

import requests
from langsmith import traceable

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parents[1]))
from tutor_agents import retrieval as R  # noqa: E402

RESULTS = HERE / "results"
SERVERS = {"gemma": ("LLM_BACKEND_URL", "LLM_BACKEND_TOKEN", {"adapter": "v2"}),
           "gemma_base": ("LLM_BACKEND_URL", "LLM_BACKEND_TOKEN", {"adapter": "base"}),
           "gemma_think": ("LLM_BACKEND_URL", "LLM_BACKEND_TOKEN",
                           {"chat_template_kwargs": {"enable_thinking": True}, "max_tokens": 2000}),
           "humex": ("HUMEX_MODEL_URL", "HUMEX_MODEL_TOKEN", {"adapter": "solver"})}
RAG_ONLY = {"gemma_think"}   # thinking takes ~35 s a call, so only the question the live app asks (pick from 10)


def cases() -> list:
    out = []
    with (R.LIBRARY_DIR / "train.csv").open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if not R.held_out(row["QuestionId"]):
                continue
            for c in "ABCD":
                mid = (row.get(f"Misconception{c}Id") or "").strip()
                if mid and c != row["CorrectAnswer"]:
                    out.append({"qid": row["QuestionId"], "question": row["QuestionText"].strip(),
                                "topic": f"{row['SubjectName']}: {row['ConstructName']}",
                                "wrong": row[f"Answer{c}Text"].strip(),
                                "right": row[f"Answer{row['CorrectAnswer']}Text"].strip(),
                                "gold": f"EEDI_{int(float(mid))}"})
    return out


def query(case: dict) -> str:
    return f"{case['topic']} {case['question']} learner answered {case['wrong']} correct answer {case['right']}"


def learner_message(case: dict) -> str:
    return (f"Topic: {case['topic']}\nQuestion: {case['question']}\nThe learner answered: {case['wrong']}\n"
            f"The correct answer is: {case['right']}")


def retrieval_report() -> None:
    lib, cs = R.library(), cases()
    hits = {1: 0, 5: 0, 10: 0}
    for c in cs:
        ids = [m.id for m in lib.search(query(c), 10)]
        for k in hits:
            hits[k] += c["gold"] in ids[:k]
    print(f"library: {len(lib)} misconceptions; {len(cs)} held-out wrong answers from "
          f"{len({c['qid'] for c in cs})} questions")
    for k, n in hits.items():
        print(f"  recall@{k:<2} {100 * n / len(cs):5.1f}%  ({n})")
    print(f"  chance@10 {100 * 10 / len(lib):5.1f}%")


@traceable(run_type="llm", name="ask_model")
def ask(model: str, prompt: str) -> str:
    url_k, tok_k, extra = SERVERS[model]
    body = {"messages": [{"role": "user", "content": prompt}], "max_tokens": 200, "temperature": 0, **extra}
    timeout = 900 if "chat_template_kwargs" in extra else 300
    for _ in range(6):
        try:
            res = requests.post(f"{os.environ[url_k].rstrip('/')}/v1/chat/completions", json=body, timeout=timeout,
                                headers={"Authorization": f"Bearer {os.environ[tok_k]}"})
            res.raise_for_status()
            return json.loads(res.text.strip().splitlines()[-1])["choices"][0]["message"]["content"]
        except (requests.RequestException, ValueError, KeyError) as exc:
            print(f"  retry after {type(exc).__name__}", flush=True)
            time.sleep(20)
    raise RuntimeError("server kept refusing")


def model_report(model: str, n: int) -> None:
    lib = R.library()
    cs = cases()
    random.Random(7).shuffle(cs)
    cs = cs[:n]
    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / f"{model}.jsonl"
    done = {json.loads(line)["key"] for line in out.read_text().splitlines()} if out.exists() else set()
    for c in cs:
        key = f"{c['qid']}:{c['gold']}"
        if key in done:
            continue
        rec = diagnose_case(model, c, lib, key)
        with out.open("a") as f:
            f.write(json.dumps(rec) + "\n")
        print(f"  {key:16} no-RAG {'+' if rec['no_rag'] == c['gold'] else '.'}  RAG {'+' if rec['rag'] == c['gold'] else '.'}",
              flush=True)
    recs = [json.loads(line) for line in out.read_text().splitlines()]
    k = len(recs)
    acc = lambda f: f"{100 * sum(f(r) for r in recs) / k:5.1f}%"  # noqa: E731
    print(f"\n{model}, {k} held-out wrong answers")
    print(f"  search alone (top 1)       {acc(lambda r: r['retrieved'][:1] == [r['gold']])}")
    if model not in RAG_ONLY:
        print(f"  model, no RAG              {acc(lambda r: r['no_rag'] == r['gold'])}")
    print(f"  model + RAG (picks of 10)  {acc(lambda r: r['rag'] == r['gold'])}")
    print(f"  labelled one was in the 10 {acc(lambda r: r['gold'] in r['retrieved'])}")


@traceable(run_type="retriever", name="search_misconceptions")
def search(lib, text: str, k: int) -> list:
    return lib.search(text, k)


def _case_outcome(outputs: dict) -> dict:
    """What the LangSmith trace shows for one case: where it failed, not only whether it did."""
    rec = outputs.get("output", outputs)
    in_top = rec["gold"] in rec["retrieved"]
    right = rec["rag"] == rec["gold"]
    miss = "correct" if right else ("model_picked_wrong" if in_top else "search_missed")
    return {**rec, "correct": right, "gold_in_top10": in_top, "failure": miss}


@traceable(run_type="chain", name="diagnosis_case", process_outputs=_case_outcome)
def diagnose_case(model: str, c: dict, lib, key: str) -> dict:
    """One held-out wrong answer. Traced (when LANGSMITH_TRACING=true) with its search and model steps."""
    base = None if model in RAG_ONLY else ask(
        model, learner_message(c) + "\n\nIn at most 15 words, name the misconception that most likely "
        "caused this wrong answer. Reply with the name only.")
    named = search(lib, base, 1) if base else []
    top = search(lib, query(c), 10)
    options = "\n".join(f"{i + 1}. {m.name}" for i, m in enumerate(top))
    rag = ask(model, learner_message(c) + "\n\nWhich of these known misconceptions most likely caused this wrong "
              f"answer?\n{options}\n\nReply with the number only, or 0 if none fits.")
    m = re.search(r"\d+", rag or "")
    pick = top[int(m[0]) - 1].id if m and 0 < int(m[0]) <= len(top) else None
    return {"key": key, "gold": c["gold"], "no_rag_text": base, "no_rag": named[0].id if named else None,
            "rag_text": rag, "rag": pick, "retrieved": [x.id for x in top]}


if __name__ == "__main__":
    if sys.argv[1] == "retrieval":
        retrieval_report()
    else:
        model_report(sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 150)
