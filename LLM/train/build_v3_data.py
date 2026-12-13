"""Training rows for gemma-v3 (Python) and the new Humex "debugger" adapter, with labels made by running code.

Every label here is decided by a computer, not by a model or a person: code is run against its tests, and
maths working is checked with exact arithmetic. A row whose check fails, times out or is unclear is dropped.

    python build_v3_data.py mbpp      SRC/mbpp/*.parquet         -> LLM/data/python/python_mbpp.jsonl   (Gemma)
    python build_v3_data.py introprog SRC/intro_prog/*.parquet   -> LLM/data/python/python_introprog.jsonl (Gemma)
    python build_v3_data.py cs1qa     SRC/cs1qa                  -> LLM/data/python/python_cs1qa.jsonl  (Gemma)
    python build_v3_data.py bugs      SRC/mbpp/*.parquet         -> LLM/data/debugger/debug_bugs.jsonl  (Humex)
    python build_v3_data.py mathdial  SRC/mathdial/*.parquet     -> LLM/data/debugger/debug_mathdial.jsonl (Humex)

Code tracing and first-wrong-step rows come from build_skill_data.py (--out LLM/data/debugger). Before training,
run LLM/eval/check_overlap.py on every output against the benchmark questions.
Downloaded data is untrusted: student code only ever runs in a separate `python -I` process with a time limit.
"""
from __future__ import annotations

import argparse
import ast
import glob
import json
import random
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "LLM"))
from tutor_agents import prompts  # noqa: E402

PY_OUT = ROOT / "LLM" / "data" / "python"
DBG_OUT = ROOT / "LLM" / "data" / "debugger"
TIMEOUT = 5

CHECK_CODE = prompts.COMMON + """

YOUR JOB: check the learner's Python function against its task. Say whether it is correct. If it is not, show one
input where it goes wrong, what it returns and what it should return, and name the idea to look at again."""

FIND_BUG = ("You find bugs. Read the code and the task, find the ONE line that is wrong, say what it does wrong on a "
            "concrete input, and give the fixed line. End with 'Answer: line <number>'.")

FIND_MATH_MISTAKE = ("You check a learner's maths working. If it does not reach the right answer, show a correct way "
                     "step by step so they can compare it with their own lines. End with 'Answer: <the correct final "
                     "answer>'.")


# ------------------------------------------------------------------------------------------------- running code

def run(code: str) -> tuple[bool, str]:
    """(finished without error, stdout). Student code: isolated interpreter, time limit, no input."""
    try:
        res = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=TIMEOUT,
                             stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return False, ""
    return res.returncode == 0, res.stdout.strip()


def split_assert(test: str):
    """'assert f(x) == y' -> ('f(x)', 'y'), or None for any other shape (first check only)."""
    pairs = assert_pairs(test)
    return pairs[0] if pairs else None


def assert_pairs(test: str) -> list:
    """Every 'call == expected' check in one assert, including 'assert a == b and c == d'. [] if any part has
    another shape, because then the failing check cannot be named exactly."""
    try:
        node = ast.parse(test.strip()).body[0]
    except (SyntaxError, IndexError):
        return []
    if not isinstance(node, ast.Assert):
        return []
    parts = node.test.values if isinstance(node.test, ast.BoolOp) and isinstance(node.test.op, ast.And) else [node.test]
    out = []
    for part in parts:
        if not (isinstance(part, ast.Compare) and len(part.ops) == 1 and isinstance(part.ops[0], ast.Eq)):
            return []
        out.append((ast.unparse(part.left), ast.unparse(part.comparators[0])))
    return out


def evaluate(code: str, call: str, want: str = "None", setup: str = ""):
    """(repr of call, repr of want, 'True'/'False' for call == want), or None. The student's own print() output is
    swallowed, and the values are read from marked lines, so extra prints can never shift the labels."""
    probe = (f"{setup}\n{code}\nimport contextlib as _c, io as _io\nwith _c.redirect_stdout(_io.StringIO()):\n"
             f"    _g = ({call})\n    _w = ({want})\n    _e = _g == _w\n"
             "print('@@G', repr(_g))\nprint('@@W', repr(_w))\nprint('@@E', bool(_e))")
    ok, out = run(probe)
    if not ok:
        return None
    marks = {ln[:3]: ln[4:] for ln in out.splitlines() if ln[:3] in ("@@G", "@@W", "@@E")}
    return (marks["@@G"], marks["@@W"], marks["@@E"]) if len(marks) == 3 else None


def first_failure(code: str, tests: list[str], setup: str = ""):
    """None if every test passes; else (call, got, expected) for the first failing 'assert f(x) == y' test.
    Returns 'skip' when the outcome cannot be stated exactly (error, timeout, unsupported test shape)."""
    ok, _ = run(f"{setup}\n{code}\n" + "\n".join(tests))
    if ok:
        return None
    for t in tests:
        pairs = assert_pairs(t)
        if not pairs:
            return "skip"
        for call, want in pairs:
            values = evaluate(code, call, want, setup)
            if values is None:
                return "skip"
            got, expected, equal = values
            if equal == "False":
                return call, got, expected
    return "skip"


def rows_out(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"{path.relative_to(ROOT)}: {len(rows)} rows")


def parquet_rows(pattern: str) -> list[dict]:
    import pyarrow.parquet as pq

    rows = []
    for p in sorted(glob.glob(pattern)):
        rows += pq.read_table(p).to_pylist()
    if not rows:
        raise SystemExit(f"No parquet files match {pattern}")
    return rows


BENCH = ROOT / "LLM" / "eval" / "benchmarks_20" / "sets" / "bench.jsonl"


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def bench_texts() -> list[str]:
    """The benchmark questions, normalised. Training rows whose problem appears in one are dropped (leakage)."""
    if not BENCH.exists():
        print("warning: benchmark set not found, leakage filter is OFF")
        return []
    return [_norm(json.loads(line).get("prompt") or "") for line in BENCH.open() if line.strip()]


def leaks(problem: str, bench: list[str]) -> bool:
    key = _norm(problem)[:120]
    return len(key) > 60 and any(key in b for b in bench)


def fence(code: str) -> str:
    return f"```python\n{code.replace(chr(13), '').rstrip()}\n```"


# ------------------------------------------------------------------------------------------------- Gemma rows

def mbpp(src: str, rng) -> None:
    """MBPP reference solutions that pass ALL their tests, in the app's code-solver format."""
    rows = []
    for r in parquet_rows(src):
        code, tests = r["code"].replace("\r", ""), list(r["test_list"])
        setup = r.get("test_setup_code") or ""
        if first_failure(code, tests, setup) is not None:
            continue
        parts = split_assert(tests[0])
        if parts is None:
            continue
        ok, out = run(f"{setup}\n{code}\nprint({parts[0]})")
        if not ok or not out or len(out) > 200:
            continue
        shown = f"{code.rstrip()}\n\nprint({parts[0]})"
        rows.append({"messages": [
            {"role": "system", "content": prompts.SOLVER_CODE},
            {"role": "user", "content": f"{r['text']}\nIt should pass this test:\n{tests[0]}"},
            {"role": "assistant", "content": f"Corrected code:\n{fence(shown)}\nWhat changed: Written from scratch "
                                             f"so that every test passes.\nExpected output: {out}"}],
            "source": f"mbpp-{r['task_id']}"})
    rows_out(PY_OUT / "python_mbpp.jsonl", rows)


def introprog(src: str, rng, limit: int = 2400) -> None:
    """Real student functions. The tests decide: passing -> confirm; failing -> the exact input, result, expected."""
    data = [r for r in parquet_rows(src) if r.get("func_code") and r.get("test")]
    rng.shuffle(data)
    rows, right, wrong, seen = [], 0, 0, set()
    for r in data:
        if len(rows) >= limit:
            break
        code = r["func_code"].replace("\r", "")
        key = re.sub(r"\s+", "", code)
        if key in seen or len(code) > 1500:
            continue
        seen.add(key)
        tests = [t for t in re.split(r"\n(?=assert )", r["test"].strip()) if t.strip()]
        result = first_failure(code, tests)
        if result == "skip":
            continue
        task = (r.get("description") or r.get("assignment_id") or "").strip()
        user = f"Task: {task}\nMy code:\n{fence(code)}\nIs my code correct?"
        if result is None:
            if right > limit * 0.45:
                continue
            right += 1
            parts = split_assert(tests[0])
            example = ""
            if parts:
                values = evaluate(code, parts[0], parts[1])
                example = f" For example, `{parts[0]}` returns {values[0]}, exactly as it should." if values else ""
            reply = (f"Verdict: Correct! Your function passes every test for this task.{example}\n"
                     "Why it works: it handles each case the task asks for, including the edge cases in the tests.\n"
                     "Check yourself: What would your function do with an empty input, and is that what the task wants?")
            system = prompts.CONFIRMER
        else:
            wrong += 1
            call, got, expected = result
            reply = (f"Not yet. `{call}` returns {got}, but it should return {expected}.\n"
                     "Look again at how your code handles this input: trace it line by line with these exact values "
                     "and find the first line where the result goes off track.\n"
                     "Check yourself: What should your function return for this input, and why?")
            system = CHECK_CODE
        rows.append({"messages": [{"role": "system", "content": system}, {"role": "user", "content": user},
                                  {"role": "assistant", "content": reply}],
                     "source": f"introprog-{r.get('submission_id', '')}", "label": "right" if result is None else "wrong"})
    print(f"introprog: {right} correct, {wrong} wrong")
    rows_out(PY_OUT / "python_introprog.jsonl", rows)


def cs1qa(src: str, rng) -> None:
    """Real CS1 questions that STUDENTS asked about their own code, with the TA's answer (CS1QA, MIT). TA-asked
    rows are skipped (there the student answers). Short or near-empty answers are dropped."""
    rows, seen = [], set()
    for p in sorted(glob.glob(str(Path(src) / "*.jsonl"))):
        for line in Path(p).open(encoding="utf-8"):
            r = json.loads(line)
            q, a, code = (str(r.get(k) or "").strip() for k in ("question", "answer", "code"))
            if r.get("questioner") != "student" or not q or not code or len(code) > 2500:
                continue
            if not (80 <= len(a) <= 700) or len(re.findall(r"[A-Za-z]{3,}", a)) < 12 or (q, a) in seen:
                continue
            seen.add((q, a))
            rows.append({"messages": [
                {"role": "system", "content": prompts.COMMON},
                {"role": "user", "content": f"Here is my code:\n{fence(code)}\n{q}"},
                {"role": "assistant", "content": a}], "source": f"cs1qa-lab{r.get('labNo')}-{r.get('questionType')}"})
    rows_out(PY_OUT / "python_cs1qa.jsonl", rows)


# ------------------------------------------------------------------------------------------------- Humex rows

MUTATIONS = [(r"<=", "<"), (r"(?<![<>=!])<(?!=)", "<="), (r">=", ">"), (r"(?<![<>=!-])>(?!=)", ">="),
             (r"==", "!="), (r"!=", "=="), (r"\+ ?1\b", "- 1"), (r"- ?1\b", "+ 1"), (r"\band\b", "or"),
             (r"\bor\b", "and"), (r"\bmin\(", "max("), (r"\bmax\(", "min("), (r"\[1:\]", "[2:]"),
             (r"\[:-1\]", "[:-2]"), (r"\brange\((\w+)\)", r"range(1, \1)"), (r"\breturn True\b", "return False"),
             (r"\* ?2\b", "* 3"), (r" // ", " / "), (r"\bsorted\((\w+)\)", r"sorted(\1, reverse=True)")]


def bugs(src: str, rng, limit: int = 2200) -> None:
    """Take a passing MBPP solution, change ONE line, keep it only if a test now fails: the label is that line."""
    rows = []
    data = parquet_rows(src)
    rng.shuffle(data)
    for r in data:
        code, tests = r["code"].replace("\r", "").replace("\t", "    "), list(r["test_list"])
        setup = r.get("test_setup_code") or ""
        if first_failure(code, tests, setup) is not None:
            continue
        lines = code.rstrip().split("\n")
        made = set()
        for _ in range(8):  # up to eight tries at a different bug per solution
            if len(rows) >= limit:
                break
            i = rng.randrange(len(lines))
            options = [(p, s) for p, s in MUTATIONS if re.search(p, lines[i]) and not lines[i].lstrip().startswith("#")]
            if not options:
                continue
            p, s = rng.choice(options)
            bad_line = re.sub(p, s, lines[i], count=1)
            if bad_line == lines[i]:
                continue
            if (i, bad_line) in made:
                continue
            made.add((i, bad_line))
            buggy = "\n".join(lines[:i] + [bad_line] + lines[i + 1:])
            fail = first_failure(buggy, tests, setup)
            if fail in (None, "skip"):
                continue
            call, got, expected = fail
            numbered = "\n".join(f"{k + 1:>2}| {ln}" for k, ln in enumerate(buggy.split("\n")))
            rows.append({"messages": [
                {"role": "system", "content": FIND_BUG},
                {"role": "user", "content": f"Task: {r['text']}\n```python\n{numbered}\n```"},
                {"role": "assistant", "content": f"Line {i + 1} is wrong: `{bad_line.strip()}`. Because of it, "
                                                 f"`{call}` gives {got} instead of {expected}.\n"
                                                 f"Fix: `{lines[i].strip()}`\nAnswer: line {i + 1}"}],
                "source": f"mbpp-bug-{r['task_id']}"})
    rows_out(DBG_OUT / "debug_bugs.jsonl", rows)


def mathdial(src: str, rng) -> None:
    """MathDial (GSM8K problems, real wrong student solutions) -> the correct worked solution from GSM8K.
    No row claims WHICH line is wrong: an automatic line check misread fractions ("5/5 - 3/5 = 2/5") and equations
    with letters ("b x 1.5 + 3 = 15"), so exact first-wrong-step labels come only from step_check.jsonl."""
    rows, bench, dropped = [], bench_texts(), 0
    for r in parquet_rows(src):
        wrong = str(r.get("student_incorrect_solution") or "").strip()
        truth = str(r.get("ground_truth") or "").strip()
        q = str(r.get("question") or "").strip()
        if not wrong or not truth or not q or len(wrong) > 1500:
            continue
        if leaks(q, bench):  # MathDial shares GSM8K problems with MathTutorBench and SocraticTutorData
            dropped += 1
            continue
        final = truth.split("####")[-1].strip() if "####" in truth else None
        if not final:
            m = re.findall(r"-?\d[\d,]*\.?\d*", truth)
            final = m[-1] if m else None
        if final is None:
            continue
        lines = [ln.strip() for ln in wrong.splitlines() if ln.strip()]
        last = re.findall(r"-?\d[\d,]*\.?\d*", wrong)
        if last and last[-1].replace(",", "").rstrip(".") == final.replace(",", ""):
            continue  # the "incorrect" solution actually ends on the right number: unclear, so dropped
        numbered = "\n".join(f"{k}. {ln}" for k, ln in enumerate(lines, 1))
        user = f"Problem: {q}\n\nA learner's working:\n{numbered}\n\nWhere is the mistake?"
        steps = [re.sub(r"<<.*?>>", "", s).strip() for s in truth.split("####")[0].splitlines()
                 if s.strip() and not re.fullmatch(r"[\s$\d.,-]+", s)]
        if not steps or len(steps) > 8:
            continue
        reply = ("This working does not reach the right answer. Compare it, line by line, with a correct way:\n"
                 + "\n".join(f"- {s}" for s in steps) + f"\nThe correct final answer is {final}.\nAnswer: {final}")
        rows.append({"messages": [{"role": "system", "content": FIND_MATH_MISTAKE},
                                  {"role": "user", "content": user}, {"role": "assistant", "content": reply}],
                     "source": f"mathdial-{r.get('qid', '')}"})
    print(f"mathdial: dropped {dropped} rows whose problem is in the benchmark")
    rows_out(DBG_OUT / "debug_mathdial.jsonl", rows)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=["mbpp", "introprog", "cs1qa", "bugs", "mathdial"])
    ap.add_argument("src", help="parquet glob (or the CS1QA folder)")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    rng = random.Random(a.seed)
    {"mbpp": mbpp, "introprog": introprog, "cs1qa": cs1qa, "bugs": bugs, "mathdial": mathdial}[a.kind](a.src, rng)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
