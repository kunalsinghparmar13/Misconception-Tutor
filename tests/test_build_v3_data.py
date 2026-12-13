"""The v3 data builder must never write a wrong label: these pin the checks that decide labels."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "LLM" / "train"))
import build_v3_data as b  # noqa: E402


def test_assert_pairs_splits_and_chains_and_rejects_other_shapes():
    assert b.assert_pairs("assert f(1) == 2 and g(3) == 4") == [("f(1)", "2"), ("g(3)", "4")]
    assert b.assert_pairs("assert f(1) == 2") == [("f(1)", "2")]
    assert b.assert_pairs("assert f(1) > 2") == []
    assert b.assert_pairs("assert f(1) == 2 or g(1) == 3") == []


def test_student_prints_cannot_shift_the_labels():
    code = "def f(x):\n    print('debug', x)\n    return x + 1"
    assert b.evaluate(code, "f(1)", "3") == ("2", "3", "False")


def test_first_failure_names_the_failing_check_exactly():
    code = "def double(x):\n    print(x)\n    return x * 3"
    assert b.first_failure(code, ["assert double(0) == 0 and double(2) == 4"]) == ("double(2)", "6", "4")
    assert b.first_failure("def double(x):\n    return 2 * x", ["assert double(2) == 4"]) is None


def test_crashing_code_is_skipped_not_labelled():
    assert b.first_failure("def f(x):\n    return undefined_name", ["assert f(1) == 1"]) == "skip"


def test_leak_filter_matches_problem_text_inside_a_benchmark_prompt():
    problem = "Tim's cat bit him. He decided to get himself and the cat checked out. His doctor's visits cost $300."
    bench = [b._norm("Find the first mistake. Problem: " + problem + " Student Solution: ...")]
    assert b.leaks(problem, bench)
    assert not b.leaks("A completely different problem about apples and oranges and a long walk home.", bench)
