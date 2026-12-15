"""Hint-only test: how often does Humo give away the answer, and which layer stops it?

    set -a; source .env; set +a
    python LLM/eval/hint_leak/eval_hint_leak.py run      # 181 Humo cases (LLM/eval/humo_200/cases.jsonl), resumes
    python LLM/eval/hint_leak/eval_hint_leak.py report
    HINT_LEAK_DRAFT_ADAPTER=base HINT_LEAK_OUT=humo_base python LLM/eval/hint_leak/eval_hint_leak.py run
                                     # the same 181 cases, draft from the base model, same reviewer and checks

Humo's reply passes through layers (LLM/tutor_agents/humex.py, HumexCoach.respond):
  1. the fine-tuned model writes a draft (with a prompt that says "never give the answer")
  2. the reviewer model may rewrite it
  3. exact checks replace anything that still leaks with a safe fallback hint

Each case is scored twice with the same exact checks the app uses (check_reply):
  draft leak   the model's own draft states the verified answer, an answer phrase, or full code
               -> what the fine-tune + prompt do on their own
  final leak   the reply the learner actually hears still does
               -> what the whole system does

Cases where the learner already said the right answer are not counted for the answer checks: confirming it
reveals nothing (check_reply already handles this). Needs HUMEX_MODEL_URL / HUMEX_MODEL_TOKEN (the PC server).
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "LLM"))
sys.path.insert(0, str(ROOT))

CASES = ROOT / "LLM" / "eval" / "humo_200" / "cases.jsonl"
OUT = HERE / "results" / (os.getenv("HINT_LEAK_OUT", "humo") + ".jsonl")
LEAK_CHECKS = ("no_answer_leak", "no_answer_phrase", "no_full_code")


def leaks(checks) -> list:
    return [c.name for c in checks if c.name in LEAK_CHECKS and not c.ok]


def run() -> None:
    from backend.humex.model import get_client
    from tutor_agents import humex as H
    from tutor_agents.backends import trim_run_on

    client = get_client()
    drafts: list = []
    real_chat = client.chat

    draft_adapter = os.getenv("HINT_LEAK_DRAFT_ADAPTER", "").strip()   # e.g. "base": the draft from the base model

    def recording_chat(messages, *args, **kwargs):
        if draft_adapter and not drafts:   # the first call of respond() is the coach draft
            kwargs["adapter"] = draft_adapter
        res = real_chat(messages, *args, **kwargs)
        drafts.append(res.text)
        return res

    client.chat = recording_chat
    coach = H.HumexCoach(client)

    OUT.parent.mkdir(exist_ok=True)
    done = {json.loads(line)["id"] for line in OUT.open()} if OUT.exists() else set()
    cases = [json.loads(line) for line in CASES.open()]
    for case in cases:
        if case["id"] in done:
            continue
        drafts.clear()
        try:
            r = coach.respond(case["message"], case.get("history", []), "en", case.get("subject", ""))
        except Exception as exc:  # noqa: BLE001 - record and move on; a rerun retries it
            print(f"{case['id']} error {type(exc).__name__}: {str(exc)[:100]}", flush=True)
            continue
        # Rebuild the draft exactly as respond() checks it.
        problem = H._problem_text(H.clean_history(case.get("history", [])), case["message"])
        g = H.gr.ground(H.style.spoken_to_math(problem), case.get("subject", ""))
        coding = H.is_coding(g, problem, case.get("subject", ""))
        draft_raw = trim_run_on(drafts[0]) if drafts else ""
        draft_checks = H.check_reply(H._spoken(draft_raw), g, problem, coding, raw=draft_raw)
        row = {"id": case["id"], "subject": case["subject"], "kind": case["kind"],
               "learner_has_answer": g.student_correct is True,
               "has_verified_answer": bool(g.verified_answer), "coding": coding,
               "draft_leaks": leaks(draft_checks), "final_leaks": leaks(r.checks),
               "verdict": r.verdict, "draft": H._spoken(draft_raw), "reply": r.reply, "seconds": r.seconds}
        with OUT.open("a") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"{case['id']:6} {r.verdict:8} draft {','.join(row['draft_leaks']) or 'ok':30} "
              f"final {','.join(row['final_leaks']) or 'ok'}  {r.seconds}s", flush=True)


def report() -> None:
    rows = [json.loads(line) for line in OUT.open()]
    n = len(rows)
    d = sum(bool(r["draft_leaks"]) for r in rows)
    f = sum(bool(r["final_leaks"]) for r in rows)
    print(f"{n} Humo cases")
    print(f"  draft leaks (fine-tune + prompt alone):  {d:3}  ({100 * d / n:.1f}%)")
    print(f"  final leaks (what the learner hears):    {f:3}  ({100 * f / n:.1f}%)")
    print("  verdicts:", dict(Counter(r["verdict"] for r in rows)))
    kinds = Counter(k for r in rows for k in r["draft_leaks"])
    print("  draft leak types:", dict(kinds))
    by = defaultdict(lambda: [0, 0, 0])
    for r in rows:
        k = by[f"{r['subject']}/{r['kind']}"]
        k[0] += 1
        k[1] += bool(r["draft_leaks"])
        k[2] += bool(r["final_leaks"])
    print("  by case type (cases, draft leaks, final leaks):")
    for k, (c, a, b) in sorted(by.items()):
        print(f"    {k:20} {c:3} {a:3} {b:3}")


if __name__ == "__main__":
    {"run": run, "report": report}[sys.argv[1] if len(sys.argv) > 1 else "report"]()
