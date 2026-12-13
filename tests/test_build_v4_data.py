"""Checks for LLM/train/build_v4_data.py: the parts that decide labels must be exact."""
import importlib.util
import random
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "build_v4_data", Path(__file__).resolve().parents[1] / "LLM" / "train" / "build_v4_data.py")
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)


def test_boxed_reads_nested_braces():
    assert b.boxed(r"so the total is \boxed{\frac{3}{4}}.") == r"\frac{3}{4}"
    assert b.boxed(r"first \boxed{1}, finally \boxed{2}") == "2"
    assert b.boxed("no box here") is None


def test_fence_wraps_code_in_one_python_block():
    assert b.fence("x = 1\r\n") == "```python\nx = 1\n```"


def test_run_reports_output_errors_and_timeouts():
    assert b.run("print(2 + 3)")[:2] == (True, "5\n")
    ok, _, err = b.run("1 / 0")
    assert not ok and err.startswith("ZeroDivisionError")
    ok, _, err = b.run("print(input())", "hi")
    assert ok


def test_near_bench_catches_copies_only():
    b.BENCH_TRI[:] = [b.trigrams("What is the sum of the first ten positive odd numbers and why")]
    assert b.near_bench("What is the sum of the first ten positive odd numbers and why?")
    assert not b.near_bench("Write a function that reverses a linked list in place without extra memory")
    b.BENCH_TRI.clear()


def test_planted_bug_label_is_the_changed_line():
    code = "def add_one(xs):\n    out = []\n    for x in xs:\n        out.append(x + 1)\n    return out"
    rows = b.planted_bugs([(code, ["assert add_one([1, 2]) == [2, 3]"])] * 10, random.Random(0), n=1)
    assert len(rows) == 1
    answer = rows[0]["messages"][-1]["content"]
    bad_line = answer.rsplit("Answer: ", 1)[1].strip()
    assert bad_line in rows[0]["messages"][1]["content"]   # the answer is a line of the code shown
    assert bad_line not in [line.strip() for line in code.split("\n")]   # and it is not in the working code
