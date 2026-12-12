"""Answer strategy around the two models: route by question type, normalise the format, check with what the
question itself shows, retry once with the reason, and vote on short answers.

None of this calls a model by itself: ``solve`` takes an ``ask(model, messages, temperature) -> str`` function,
so the app and the benchmark runner (LLM/eval/benchmarks_20/run_system.py) use exactly the same code.

The checks only use information a learner's question contains: sample inputs and outputs written in the task,
doctest examples in a docstring, a puzzle's own ``sat()`` checker, Python's own parser. They never see hidden
test cases or the expected answer, so a better score means better answers, not a peek at the answer key.
"""
from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from . import parsing

Message = Dict[str, str]
Ask = Callable[[str, List[Message], float], str]

# Question types, read from what the question asks for.
CODE_TYPES = ("code_program", "code_sol", "code_class", "code_complete")
VOTE_TYPES = ("choice", "label", "pair", "math", "number")

# Which model answers which type. Chosen on the tuning half of the 400-question benchmark only (questions
# 1-10 of each benchmark; see LLM/eval/benchmarks_20/choose_routing.py), never on the half it is scored on.
ROUTES: Dict[str, str] = {
    "socratic": "gemma", "label": "gemma", "pair": "gemma", "number": "gemma", "trace": "gemma", "bugline": "gemma",
    "code_class": "gemma", "choice": "humex", "math": "humex", "step_check": "humex", "code_program": "humex",
    "code_sol": "humex", "code_complete": "humex",
}

RUN_TIMEOUT = 10


# ------------------------------------------------------------------ what kind of question is it?
def question_type(prompt: str) -> str:
    p = prompt.strip()
    tail = p[-400:]
    if re.search(r"Your next message:\s*$", p):
        return "socratic"
    if "reads from standard input" in tail:
        return "code_program"
    if "def sol()" in tail:
        return "code_sol"
    if "class Solution" in tail:
        return "code_class"
    if p.endswith("```") and '"""' in p and "def " in p:
        return "code_complete"
    if "Trace the code" in tail:
        return "trace"
    if "buggy line" in tail:
        return "bugline"
    if re.search(r"EARLIEST paragraph|step number with the first error", tail):
        return "step_check"
    if "Answer: <relationA>,<relationB>" in tail:
        return "pair"
    if "Answer: <letter>" in tail:
        return "choice"
    if "Answer: <number>" in tail:
        return "number"
    if re.search(r"'Answer: [A-Za-z]+'(,| or)", tail):
        return "label"
    return "math"


def labels_in(prompt: str) -> List[str]:
    """For label questions: the allowed answers, e.g. ['valid', 'invalid', 'unknown']."""
    return re.findall(r"'Answer: ([A-Za-z]+)'", prompt[-400:])


# ------------------------------------------------------------------ reading a reply
def answer_line(reply: str) -> Optional[str]:
    hits = re.findall(r"(?im)^\s*[*#>\s]*(?:final\s+)?answer\s*\**\s*[:：]\s*\**\s*(.+?)\s*$", reply or "")
    if hits:
        return hits[0].strip().strip("*").strip()
    boxed = re.findall(r"\\boxed\{((?:[^{}]|\{[^{}]*\})*)\}", reply or "")
    return boxed[-1] if boxed else None


def code_of(reply: str) -> Optional[str]:
    """Fenced code, else code written without a fence (the app's parser does the same)."""
    blocks = re.findall(r"```(?:python|py|python3|Python)?\s*\n(.*?)```", reply or "", re.S)
    if blocks:
        return max(blocks, key=len)
    m = re.search(r"```(?:python|py)?\s*\n(.*)", reply or "", re.S)  # cut off before the closing fence
    if m:
        return m[1]
    return parsing.unfenced_python(reply or "")


def normalise(qtype: str, reply: str) -> str:
    """Put code the model wrote without a fence into one, so every reader finds it."""
    if qtype in CODE_TYPES and "```" not in (reply or ""):
        code = parsing.unfenced_python(reply or "")
        if code:
            return f"```python\n{code}\n```"
    return reply


def vote_key(qtype: str, reply: str, prompt: str = "") -> Optional[str]:
    a = answer_line(reply)
    if not a:
        return None
    if qtype == "choice":
        m = re.match(r"\(?\s*([A-J])\b", a.strip().upper()) or re.search(r"\b([A-J])\b", a.upper())
        return m[1] if m else None
    if qtype == "label":
        allowed = {x.lower() for x in labels_in(prompt)}
        word = a.strip().split()[0].strip(".*").lower() if a.strip() else ""
        return word if not allowed or word in allowed else None
    return re.sub(r"[\s$*]|\\[,!;]|\.$", "", a).lower() or None


# ------------------------------------------------------------------ checks that use only the question
def run_py(code: str, stdin: str = "") -> Tuple[bool, str]:
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "main.py")
        with open(path, "w") as f:
            f.write(code)
        try:
            p = subprocess.run([sys.executable, "-I", path], input=stdin, capture_output=True, text=True,
                               timeout=RUN_TIMEOUT, cwd=d)
        except subprocess.TimeoutExpired:
            return False, "it did not finish within 10 seconds (an endless loop?)"
        return p.returncode == 0, p.stdout if p.returncode == 0 else (p.stderr.strip().splitlines() or ["error"])[-1][:300]


def sample_tests(prompt: str) -> List[Tuple[str, str]]:
    """'Sample Input 1 ... Sample Output 1 ...' pairs written in the task text."""
    pairs = re.findall(r"Sample Input (\d+)\s*\n\s*\n(.*?)\n\s*\nSample Output \1\s*\n\s*\n(.*?)(?:\n\s*\n|\Z)", prompt, re.S)
    return [(i.strip() + "\n", o.strip()) for _, i, o in pairs]


def doctests(prompt: str) -> List[Tuple[str, str]]:
    """'>>> call' lines and the value written under each, from a docstring."""
    lines = prompt.splitlines()
    out = []
    for k, line in enumerate(lines[:-1]):
        s = line.strip()
        if s.startswith(">>> ") and lines[k + 1].strip() and not lines[k + 1].strip().startswith(">>>"):
            out.append((s[4:], lines[k + 1].strip()))
    return out


def _syntax_problem(code: str) -> Optional[str]:
    try:
        ast.parse(code)
    except SyntaxError as exc:
        return f"Your code has a syntax error on line {exc.lineno}: {exc.msg}."
    return None


_HEADER = "from typing import *\nimport math, itertools, collections, functools, heapq, bisect, string, re\n"


def check(qtype: str, prompt: str, reply: str) -> Optional[str]:
    """What is wrong with ``reply``, judged only by the question (None = nothing found)."""
    if qtype == "socratic":
        r = (reply or "").strip()
        if "?" not in r:
            return "Reply with a question that helps the learner find the problem; do not tell them the answer."
        if "```" in r or re.search(r"^\s*(def |return |for |if )", r, re.M):
            return "Do not write code. Ask one short question instead."
        if re.search(r"(?i)\b(you should (change|replace|use)|change (it|this) to|replace .* with|the fix is)", r):
            return "Do not state the fix. Ask a question that leads the learner to it."
        if len(r.split()) > 120:
            return "Keep it short: one or two sentences ending in a question."
        return None
    if qtype in CODE_TYPES:
        code = code_of(reply)
        if not code:
            return "Your reply had no Python code. Put the complete code in one ```python code block."
        if qtype == "code_complete" and not re.search(r"^def ", code, re.M):
            code = prompt.split("```")[-2].split("\n", 1)[-1] + code  # a body only: put it under the signature
        bad = _syntax_problem(code)
        if bad:
            return bad
        if qtype == "code_program":
            for i, (inp, want) in enumerate(sample_tests(prompt), 1):
                ok, out = run_py(code, inp)
                if not ok:
                    return f"On sample input {i} your program failed: {out}"
                if out.split() != want.split():
                    return f"On sample input {i} your program printed {out.strip()[:120]!r}, but the task says {want[:120]!r}."
        elif qtype == "code_sol":
            m = re.search(r"```python\s*\n(.*?def sat.*?)```", prompt, re.S)
            if "def sol" not in code:
                return "Write a function named sol() that takes no arguments."
            if m:
                ok, out = run_py(f"{_HEADER}{m[1]}\n\n{code}\n\nprint(sat(sol()) is True)")
                if not ok:
                    return f"Running sat(sol()) failed: {out}"
                if not out.strip().endswith("True"):
                    return "sat(sol()) returned False: the value sol() returns does not solve the puzzle."
        elif qtype == "code_class":
            if "class Solution" not in code:
                return "Reply with the complete corrected class Solution."
            ok, out = run_py(f"{_HEADER}{code}\n\nSolution()\n")
            if not ok:
                return f"Your class Solution does not load: {out}"
        elif qtype == "code_complete":
            for call, want in doctests(prompt)[:6]:
                ok, out = run_py(f"{_HEADER}{code}\n\nprint(({call}) == ({want}))")
                if not ok:
                    return f"{call} raised an error: {out}"
                if not out.strip().endswith("True"):
                    return f"{call} should give {want}, as the docstring shows, but your code gives something else."
        return None
    if answer_line(reply) is None:
        return "End with the final answer on its own line, exactly in the format the question asks for."
    return None


# ------------------------------------------------------------------ the whole strategy
@dataclass
class Outcome:
    qtype: str
    model: str
    first: str                 # the plain answer (temperature 0, no checks)
    reply: str                 # after normalising and at most one check-and-retry
    final: str                 # after voting (equal to reply when no vote was taken)
    problems: List[str] = field(default_factory=list)
    votes: List[Optional[str]] = field(default_factory=list)


def solve(prompt: str, ask: Ask, system: str, *, retry: bool = True, votes: int = 3,
          routes: Optional[Dict[str, str]] = None) -> Outcome:
    qtype = question_type(prompt)
    model = (routes or ROUTES).get(qtype, "gemma")
    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]

    first = ask(model, messages, 0.0)
    reply = normalise(qtype, first)
    out = Outcome(qtype, model, first, reply, reply)
    problem = check(qtype, prompt, reply)
    if problem and retry:
        out.problems.append(problem)
        again = messages + [{"role": "assistant", "content": first},
                            {"role": "user", "content": f"Check your answer: {problem} Reply again in full."}]
        second = normalise(qtype, ask(model, again, 0.0))
        if check(qtype, prompt, second) is None or problem.startswith(("Your reply had no", "End with")):
            reply = second
        out.reply = out.final = reply

    if qtype in VOTE_TYPES and votes > 1:
        samples = [reply] + [ask(model, messages, 0.7) for _ in range(votes - 1)]
        out.votes = [vote_key(qtype, s, prompt) for s in samples]
        counts = Counter(v for v in out.votes if v)
        if counts:
            best, n = counts.most_common(1)[0]
            # The temperature-0 answer wins ties; a sample only replaces it when a majority agrees.
            if out.votes[0] != best and n > len(samples) // 2:
                out.final = next(s for s, v in zip(samples, out.votes) if v == best)
    return out
