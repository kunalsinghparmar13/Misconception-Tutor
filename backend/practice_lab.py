"""Practice Lab: topic catalog, problem generation and server-side grading.

Each generated problem has two halves. The public half (title, prompt, starter code) goes to the browser.
The private half (how to grade it) is stored as an answer key (backend/answer_keys.py) and never leaves the
server. Grading is exact:

* fractions: exact rational arithmetic; a wrong answer is matched against the buggy rules to name the slip
* factorising: SymPy checks the answer is a product that expands to the given polynomial
* integration: SymPy differentiates the answer and compares it with the integrand
* Python: the learner's code runs in the sandbox against hidden tests
"""

from __future__ import annotations

import random
import re
from fractions import Fraction
from typing import Any, Dict, List, Optional, Tuple

from backend import backend_code

TOPICS: List[Dict[str, Any]] = [
    {"id": "math_fractions", "name": "Adding fractions", "subject": "Mathematics", "difficulty": "Beginner",
     "description": "Add fractions with unlike denominators."},
    {"id": "math_fraction_division", "name": "Dividing fractions", "subject": "Mathematics", "difficulty": "Beginner",
     "description": "Divide one fraction by another."},
    {"id": "math_quadratic", "name": "Factorising quadratics", "subject": "Mathematics", "difficulty": "Intermediate",
     "description": "Factor ax² + bx + c into two brackets, keeping the signs right."},
    {"id": "math_calculus", "name": "Integration by parts", "subject": "Mathematics", "difficulty": "Advanced",
     "description": "Integrate x·f(x) and keep track of the minus signs."},
    {"id": "py_recursion", "name": "Recursion base cases", "subject": "Python", "difficulty": "Intermediate",
     "description": "Make a recursive function stop."},
    {"id": "py_indexing", "name": "Grid boundaries", "subject": "Python", "difficulty": "Beginner",
     "description": "Check an index is inside the grid before using it."},
    {"id": "py_mutability", "name": "Mutable default arguments", "subject": "Python", "difficulty": "Intermediate",
     "description": "Stop calls from sharing one default list."},
]
TOPIC_BY_ID = {t["id"]: t for t in TOPICS}

# What each topic's practice counts towards in the mastery model.
TOPIC_CONCEPT = {
    "math_quadratic": "factorising_signs",
    "math_calculus": "integration_by_parts_signs",
    "py_recursion": "py_base_case",
    "py_indexing": "py_index_bounds",
    "py_mutability": "py_mutable_default",
}

# Names for every concept the mastery model tracks (buggy rules and practice topics).
CONCEPT_NAMES: Dict[str, Tuple[str, str]] = {
    "M1_add_across": ("Adding fractions: adding across", "Mathematics"),
    "M2_tops_add_bottoms_multiply": ("Adding fractions: multiplying the bottoms", "Mathematics"),
    "M3_no_scaling": ("Adding fractions: scaling the numerators", "Mathematics"),
    "M6_keep_first_denominator": ("Adding fractions: keeping one denominator", "Mathematics"),
    "M8_multiply_instead_of_add": ("Adding fractions: multiplying instead", "Mathematics"),
    "M4_divide_multiply_across": ("Dividing fractions: forgetting to flip", "Mathematics"),
    "M5_flip_wrong_fraction": ("Dividing fractions: flipping the first fraction", "Mathematics"),
    "M9_flip_both": ("Dividing fractions: flipping both", "Mathematics"),
    "factorising_signs": ("Factorising: signs in the brackets", "Mathematics"),
    "integration_by_parts_signs": ("Integration by parts: minus signs", "Mathematics"),
    "py_base_case": ("Recursion: base cases", "Python"),
    "py_index_bounds": ("Grids: index boundaries", "Python"),
    "py_mutable_default": ("Functions: mutable defaults", "Python"),
}


def catalog() -> Dict[str, Any]:
    by_subject: Dict[str, List[Dict[str, Any]]] = {}
    for topic in TOPICS:
        by_subject.setdefault(topic["subject"], []).append(dict(topic))
    return {
        "total_modules": len(TOPICS),
        "categories": [{"subject": subject, "topics": topics} for subject, topics in by_subject.items()],
    }


# ----------------------------------------------------------------------------- generation

def _fraction_problem(operation: str, weakest: Optional[str]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    rules = backend_code.BUGS_ADD if operation == "fraction_add" else backend_code.BUGS_DIV
    target = weakest if weakest in rules else random.choice(list(rules))
    p = backend_code.generate_targeted_problem(target, difficulty=random.choice([1, 1, 2]))
    symbol = "+" if operation == "fraction_add" else "÷"
    public = {
        "title": "Add the fractions" if operation == "fraction_add" else "Divide the fractions",
        "prompt": f"Work out {p['a']}/{p['b']} {symbol} {p['c']}/{p['d']}. Give your answer as a fraction in lowest terms.",
        "hints": ["Make the pieces the same size before adding." if operation == "fraction_add"
                  else "Keep the first fraction, change ÷ to ×, flip the second."],
    }
    key = {"grader": "fraction", "operation": operation, "a": p["a"], "b": p["b"], "c": p["c"], "d": p["d"],
           "correct": p["correct_answer"], "target": target,
           "solution": f"{p['a']}/{p['b']} {symbol} {p['c']}/{p['d']} = {p['correct_answer']}"}
    return public, key


def _quadratic_problem() -> Tuple[Dict[str, Any], Dict[str, Any]]:
    import sympy as sp

    x = sp.Symbol("x")
    while True:
        p, r = random.choice([1, 2, 3]), 1
        q, s = random.choice([-5, -4, -3, -2, -1, 1, 2, 3, 4, 5]), random.choice([-6, -5, -4, -3, -2, -1, 1, 2, 3, 4, 5, 6])
        if sp.gcd(p, q) != 1:
            continue
        expr = sp.expand((p * x + q) * (r * x + s))
        a, b, c = (int(expr.coeff(x, k)) for k in (2, 1, 0))
        if b != 0:
            break
    poly = _pretty_poly(a, b, c)
    public = {"title": "Factorise the quadratic", "prompt": f"Factorise {poly} into two brackets.",
              "hints": [f"Find two numbers that multiply to {a * c} and add to {b}."]}
    key = {"grader": "factor", "a": a, "b": b, "c": c,
           "solution": f"{poly} = {_pretty_bracket(p, q)}{_pretty_bracket(r, s)}"}
    return public, key


def _calculus_problem() -> Tuple[Dict[str, Any], Dict[str, Any]]:
    k = random.choice([1, 2, 3])
    fn = random.choice(["sin", "cos", "exp"])
    shown = {"sin": f"sin({_k(k)}x)", "cos": f"cos({_k(k)}x)", "exp": f"e^({_k(k)}x)"}[fn]
    public = {"title": "Integration by parts", "prompt": f"Find ∫ x·{shown} dx. Write your answer in terms of x (you can leave out + C).",
              "hints": [f"Let u = x and dv = {shown} dx. Then ∫ u dv = uv − ∫ v du."]}
    key = {"grader": "antiderivative", "fn": fn, "k": k, "integrand": f"x*{fn}({k}*x)",
           "solution": _ibp_solution(fn, k)}
    return public, key


_PY_TASKS: Dict[str, List[Dict[str, Any]]] = {
    "py_recursion": [{
        "title": "Give the countdown a base case",
        "prompt": "countdown(n) should print n, n-1, ..., 1 and then stop. Right now it never stops. Fix it.",
        "starter_code": "def countdown(n):\n    print(n)\n    countdown(n - 1)\n",
        "tests": "countdown(3)\ncountdown(0)\nprint('done')\n",
        "expected": "3\n2\n1\ndone",
        "solution": "def countdown(n):\n    if n <= 0:\n        return\n    print(n)\n    countdown(n - 1)",
    }, {
        "title": "Stop the recursive sum",
        "prompt": "total(n) should return 1 + 2 + ... + n, and 0 when n is 0. It recurses forever. Fix it.",
        "starter_code": "def total(n):\n    return n + total(n - 1)\n",
        "tests": "print(total(0))\nprint(total(4))\nprint(total(10))\n",
        "expected": "0\n10\n55",
        "solution": "def total(n):\n    if n <= 0:\n        return 0\n    return n + total(n - 1)",
    }],
    "py_indexing": [{
        "title": "Check the right-hand neighbour safely",
        "prompt": "has_right_neighbor(grid, r, c) should return True when there is a non-None cell to the right of "
                  "grid[r][c], and False when c is the last column. It crashes on the last column. Fix it.",
        "starter_code": "def has_right_neighbor(grid, r, c):\n    return grid[r][c + 1] is not None\n",
        "tests": "g = [[1, 2, None], [4, None, 6]]\nprint(has_right_neighbor(g, 0, 0))\nprint(has_right_neighbor(g, 0, 1))\n"
                 "print(has_right_neighbor(g, 0, 2))\nprint(has_right_neighbor(g, 1, 2))\n",
        "expected": "True\nFalse\nFalse\nFalse",
        "solution": "def has_right_neighbor(grid, r, c):\n    if c + 1 >= len(grid[r]):\n        return False\n    return grid[r][c + 1] is not None",
    }, {
        "title": "Sum the last column",
        "prompt": "last_column_sum(grid) should add up the last number in every row. It raises IndexError. Fix it.",
        "starter_code": "def last_column_sum(grid):\n    total = 0\n    for row in grid:\n        total += row[len(row)]\n    return total\n",
        "tests": "print(last_column_sum([[1, 2], [3, 4], [5, 6]]))\nprint(last_column_sum([[7]]))\n",
        "expected": "12\n7",
        "solution": "def last_column_sum(grid):\n    total = 0\n    for row in grid:\n        total += row[len(row) - 1]\n    return total",
    }],
    "py_mutability": [{
        "title": "Give each call its own list",
        "prompt": "append_value(val) should return a new list holding just val each time it's called without a "
                  "target. Calls currently share one list. Fix it.",
        "starter_code": "def append_value(val, target=[]):\n    target.append(val)\n    return target\n",
        "tests": "print(append_value(1))\nprint(append_value(2))\nmine = [0]\nprint(append_value(3, mine))\n",
        "expected": "[1]\n[2]\n[0, 3]",
        "solution": "def append_value(val, target=None):\n    if target is None:\n        target = []\n    target.append(val)\n    return target",
    }, {
        "title": "Stop the shared tally",
        "prompt": "count_word(word) should return a fresh dictionary counting just that word unless a counts "
                  "dictionary is passed in. Fix the shared default.",
        "starter_code": "def count_word(word, counts={}):\n    counts[word] = counts.get(word, 0) + 1\n    return counts\n",
        "tests": "print(count_word('a'))\nprint(count_word('b'))\nprint(count_word('a', {'a': 2}))\n",
        "expected": "{'a': 1}\n{'b': 1}\n{'a': 3}",
        "solution": "def count_word(word, counts=None):\n    if counts is None:\n        counts = {}\n    counts[word] = counts.get(word, 0) + 1\n    return counts",
    }],
}


# ----------------------------------------------------------------------------- Python templates
# Each template makes a fresh exercise (names, numbers and shape vary) with the same underlying mistake. The expected
# output is never typed by hand: the reference solution is run in the sandbox with the tests, so it is always right.

def _tpl_recursion(rng: random.Random) -> Dict[str, Any]:
    name = rng.choice(["total", "add_up", "sum_to", "running_sum"])
    kind = rng.choice(["sum", "product", "digits", "power"])
    if kind == "sum":
        body, base, about = f"n + {name}(n - 1)", "0", "1 + 2 + ... + n (and 0 when n is 0)"
        calls = sorted(rng.sample(range(0, 15), 3))
        sig = "n"
    elif kind == "product":
        name = rng.choice(["factorial", "fact", "product_to"])
        body, base, about = f"n * {name}(n - 1)", "1", "n! = 1 × 2 × ... × n (and 1 when n is 0)"
        calls = sorted(rng.sample(range(0, 9), 3))
        sig = "n"
    elif kind == "digits":
        name = rng.choice(["count_digits", "digit_count", "num_digits"])
        return _py_task(
            f"Count the digits with {name}",
            f"{name}(n) should return how many digits the positive whole number n has. It never stops. Fix it.",
            f"def {name}(n):\n    return 1 + {name}(n // 10)\n",
            f"def {name}(n):\n    if n < 10:\n        return 1\n    return 1 + {name}(n // 10)\n",
            "".join(f"print({name}({v}))\n" for v in rng.sample([7, 42, 305, 9999, 12345, 80], 3)))
    else:
        name = rng.choice(["power", "raise_to", "pow_rec"])
        b = rng.choice([2, 3, 5])
        return _py_task(
            f"Stop {name}",
            f"{name}(b, e) should return b to the power e for whole numbers e ≥ 0. It recurses forever. Fix it.",
            f"def {name}(b, e):\n    return b * {name}(b, e - 1)\n",
            f"def {name}(b, e):\n    if e == 0:\n        return 1\n    return b * {name}(b, e - 1)\n",
            "".join(f"print({name}({b}, {e}))\n" for e in sorted(rng.sample(range(0, 7), 3))))
    return _py_task(
        f"Give {name} a base case",
        f"{name}({sig}) should return {about}. It recurses forever. Fix it.",
        f"def {name}(n):\n    return {body}\n",
        f"def {name}(n):\n    if n <= 0:\n        return {base}\n    return {body}\n",
        "".join(f"print({name}({v}))\n" for v in calls))


def _tpl_indexing(rng: random.Random) -> Dict[str, Any]:
    kind = rng.choice(["neighbor", "differences", "pairs"])
    if kind == "neighbor":
        name = rng.choice(["has_right", "right_filled", "next_is_set"])
        rows = [[rng.choice([None, rng.randint(1, 9)]) for _ in range(rng.randint(3, 4))] for _ in range(2)]
        probes = [(r, c) for r in range(2) for c in range(len(rows[r]))]
        tests = f"g = {rows!r}\n" + "".join(f"print({name}(g, {r}, {c}))\n" for r, c in rng.sample(probes, 4))
        tests += f"print({name}(g, 0, {len(rows[0]) - 1}))\n"
        return _py_task(
            f"Check the right-hand cell safely ({name})",
            f"{name}(grid, r, c) should return True when the cell to the right of grid[r][c] exists and is not None, "
            "and False on the last column. It crashes on the last column. Fix it.",
            f"def {name}(grid, r, c):\n    return grid[r][c + 1] is not None\n",
            f"def {name}(grid, r, c):\n    if c + 1 >= len(grid[r]):\n        return False\n    return grid[r][c + 1] is not None\n",
            tests)
    if kind == "differences":
        name = rng.choice(["steps", "gaps", "differences"])
        xs = [rng.randint(0, 30) for _ in range(rng.randint(3, 6))]
        return _py_task(
            f"Gaps between neighbours ({name})",
            f"{name}(xs) should return the list of xs[i+1] - xs[i] for each pair of neighbours. It raises IndexError. Fix it.",
            f"def {name}(xs):\n    out = []\n    for i in range(len(xs)):\n        out.append(xs[i + 1] - xs[i])\n    return out\n",
            f"def {name}(xs):\n    out = []\n    for i in range(len(xs) - 1):\n        out.append(xs[i + 1] - xs[i])\n    return out\n",
            f"print({name}({xs!r}))\nprint({name}([5]))\n")
    name = rng.choice(["last_items", "row_ends", "final_values"])
    grid = [[rng.randint(1, 9) for _ in range(rng.randint(1, 4))] for _ in range(rng.randint(2, 4))]
    return _py_task(
        f"Take the last item of every row ({name})",
        f"{name}(grid) should return a list with the last number of each row. It raises IndexError. Fix it.",
        f"def {name}(grid):\n    return [row[len(row)] for row in grid]\n",
        f"def {name}(grid):\n    return [row[len(row) - 1] for row in grid]\n",
        f"print({name}({grid!r}))\n")


def _tpl_mutability(rng: random.Random) -> Dict[str, Any]:
    kind = rng.choice(["list", "dict", "set"])
    vals = rng.sample(["red", "blue", "kiwi", "fig", "oak", "elm", "cat", "owl"], 3)
    if kind == "list":
        name = rng.choice(["add_item", "collect", "push_value"])
        bad = f"def {name}(item, bag=[]):\n    bag.append(item)\n    return bag\n"
        good = f"def {name}(item, bag=None):\n    if bag is None:\n        bag = []\n    bag.append(item)\n    return bag\n"
        tests = f"print({name}({vals[0]!r}))\nprint({name}({vals[1]!r}))\nprint({name}({vals[2]!r}, ['x']))\n"
        what = "a new list holding just item"
    elif kind == "dict":
        name = rng.choice(["tally", "count_it", "bump"])
        bad = f"def {name}(word, counts={{}}):\n    counts[word] = counts.get(word, 0) + 1\n    return counts\n"
        good = (f"def {name}(word, counts=None):\n    if counts is None:\n        counts = {{}}\n"
                f"    counts[word] = counts.get(word, 0) + 1\n    return counts\n")
        tests = f"print({name}({vals[0]!r}))\nprint({name}({vals[1]!r}))\nprint({name}({vals[0]!r}, {{{vals[0]!r}: 4}}))\n"
        what = "a fresh dictionary counting just that word"
    else:
        name = rng.choice(["remember", "seen_with", "tag"])
        bad = f"def {name}(x, seen=set()):\n    seen.add(x)\n    return sorted(seen)\n"
        good = f"def {name}(x, seen=None):\n    if seen is None:\n        seen = set()\n    seen.add(x)\n    return sorted(seen)\n"
        tests = f"print({name}({vals[0]!r}))\nprint({name}({vals[1]!r}))\n"
        what = "a sorted list holding just x"
    return _py_task(
        f"Stop {name} sharing its default",
        f"{name}(...) should return {what} each time it is called without the second argument. "
        "Calls currently share one default object. Fix it.", bad, good, tests)


def _py_task(title: str, prompt: str, starter: str, solution: str, tests: str) -> Dict[str, Any]:
    return {"title": title, "prompt": prompt, "starter_code": starter, "solution": solution.rstrip("\n"), "tests": tests}


_PY_TEMPLATES = {"py_recursion": _tpl_recursion, "py_indexing": _tpl_indexing, "py_mutability": _tpl_mutability}


def python_from_template(topic_id: str, rng: Optional[random.Random] = None) -> Optional[Dict[str, Any]]:
    """A fresh exercise for a Python topic, with its expected output computed by running the solution in the
    sandbox. None if the reference solution does not run cleanly (the caller then uses a fixed exercise)."""
    from backend.sandbox import run_student_code

    make = _PY_TEMPLATES.get(topic_id)
    if make is None:
        return None
    task = make(rng or random.Random())
    run = run_student_code(f"{task['solution']}\n\n{task['tests']}")
    if not run.get("success"):
        return None
    task["expected"] = (run.get("stdout") or "").strip()
    return task


def generate(topic_id: str, weakest_bug: Optional[str] = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """``(public problem, private answer key)`` for a topic. Raises KeyError for an unknown topic."""
    topic = TOPIC_BY_ID[topic_id]
    if topic_id == "math_fractions":
        public, key = _fraction_problem("fraction_add", weakest_bug)
    elif topic_id == "math_fraction_division":
        public, key = _fraction_problem("fraction_div", weakest_bug)
    elif topic_id == "math_quadratic":
        public, key = _quadratic_problem()
    elif topic_id == "math_calculus":
        public, key = _calculus_problem()
    else:
        # Mostly fresh template exercises; the hand-written ones stay in the mix and are the fallback.
        task = (python_from_template(topic_id) if random.random() < 0.75 else None) or random.choice(_PY_TASKS[topic_id])
        public = {"title": task["title"], "prompt": task["prompt"], "starter_code": task["starter_code"],
                  "hints": ["Run through the smallest input by hand first."]}
        key = {"grader": "python", "tests": task["tests"], "expected": task["expected"], "solution": task["solution"]}
    key["topic_id"] = topic_id
    public.update(topic_id=topic_id, subject=topic["subject"], difficulty=topic["difficulty"])
    public.setdefault("starter_code", "")
    return public, key


# ----------------------------------------------------------------------------- grading

def grade(key: Dict[str, Any], answer: str) -> Dict[str, Any]:
    """``{"correct", "feedback", "concept", "detected_bug"?, "details"?}``. Never raises on bad input."""
    grader = key.get("grader")
    if grader == "fraction":
        return _grade_fraction(key, answer)
    if grader == "factor":
        return _grade_factor(key, answer)
    if grader == "antiderivative":
        return _grade_antiderivative(key, answer)
    if grader == "python":
        return _grade_python(key, answer)
    raise ValueError(f"unknown grader {grader!r}")


def _grade_fraction(key: Dict[str, Any], answer: str) -> Dict[str, Any]:
    from backend.security.sanitizer import sanitize_math_answer

    correct, parsed = backend_code.check_answer(sanitize_math_answer(answer), key["correct"])
    if correct:
        return {"correct": True, "feedback": "Correct.", "concept": key["target"]}
    if parsed is None:
        return {"correct": False, "feedback": "Write your answer as a fraction, like 5/12.", "concept": None}
    bug = backend_code.match_bug(key["operation"], key["a"], key["b"], key["c"], key["d"], parsed)
    if bug:
        info = backend_code.EXPLANATIONS.get(bug, {})
        return {"correct": False, "concept": bug, "detected_bug": bug,
                "feedback": f"{info.get('title', 'That matches a common slip')}. {info.get('fix_hint', '')}".strip(),
                "details": backend_code.generate_replay(bug, key["a"], key["b"], key["c"], key["d"])}
    tip = ("are the pieces the same size before you add them?" if key["operation"] == "fraction_add"
           else "did you flip only the second fraction?")
    return {"correct": False, "concept": key["target"], "feedback": f"Not quite. Check each step: {tip}"}


_SUPERSCRIPTS = str.maketrans({"²": "^2", "³": "^3", "−": "-", "×": "*", "·": "*"})


def _parse_expr(text: str):
    import sympy as sp
    from sympy.parsing.sympy_parser import (convert_xor, implicit_multiplication_application,
                                            parse_expr, standard_transformations)

    cleaned = text.translate(_SUPERSCRIPTS).strip()
    cleaned = re.sub(r"\+\s*[cC]\s*$", "", cleaned).strip()
    cleaned = cleaned.replace("e^", "E^")
    if not cleaned or len(cleaned) > 200:
        return None
    if not re.fullmatch(r"[0-9xXE+\-*/^().\s]*", re.sub(r"sin|cos|exp", "", cleaned)):
        return None  # only numbers, x, e, sin, cos, exp and arithmetic: nothing SymPy could misuse
    try:
        transforms = standard_transformations + (implicit_multiplication_application, convert_xor)
        return parse_expr(cleaned.replace("X", "x"), local_dict={"x": sp.Symbol("x"), "E": sp.E},
                          transformations=transforms, evaluate=True)
    except Exception:  # SymPy raises many exception types for malformed input
        return None


def _grade_factor(key: Dict[str, Any], answer: str) -> Dict[str, Any]:
    import sympy as sp

    x = sp.Symbol("x")
    target = key["a"] * x**2 + key["b"] * x + key["c"]
    expr = _parse_expr(answer)
    if expr is None:
        return {"correct": False, "concept": None, "feedback": "Write it as two brackets, like (2x + 1)(x - 3)."}
    equal = sp.expand(expr - target) == 0
    # Two brackets: a product with two factors in x, or one bracket squared (SymPy writes (x+3)(x+3) as (x+3)**2).
    factors = expr.args if isinstance(expr, sp.Mul) else (expr,)
    x_factors = sum(int(f.exp) if isinstance(f, sp.Pow) and f.base.has(x) and f.exp.is_Integer else int(f.has(x))
                    for f in factors)
    factored = x_factors >= 2
    if equal and factored:
        return {"correct": True, "feedback": "Correct.", "concept": "factorising_signs"}
    if equal:
        return {"correct": False, "concept": None, "feedback": "That's the same polynomial, but not factorised into two brackets yet."}
    expanded = sp.expand(expr)
    if expanded.coeff(x, 2) == key["a"] and abs(expanded.coeff(x, 1)) == abs(key["b"]) and abs(expanded.coeff(x, 0)) == abs(key["c"]):
        return {"correct": False, "concept": "factorising_signs",
                "feedback": "Close: the numbers are right but a sign is wrong. Expand your brackets and compare the middle term."}
    return {"correct": False, "concept": "factorising_signs",
            "feedback": "Expand your brackets: they don't give the original polynomial."}


def _grade_antiderivative(key: Dict[str, Any], answer: str) -> Dict[str, Any]:
    import sympy as sp

    x = sp.Symbol("x")
    k = key["k"]
    integrand = x * {"sin": sp.sin, "cos": sp.cos, "exp": sp.exp}[key["fn"]](k * x)
    expr = _parse_expr(answer)
    if expr is None:
        return {"correct": False, "concept": None, "feedback": "Write your answer in terms of x, like -x*cos(x) + sin(x)."}
    if sp.simplify(sp.diff(expr, x) - integrand) == 0:
        return {"correct": True, "feedback": "Correct: differentiating your answer gives back the integrand.",
                "concept": "integration_by_parts_signs"}
    flipped = sp.simplify(sp.diff(expr, x) - integrand)
    hint = ("Differentiate your answer: it doesn't give back the integrand. "
            "Check the sign in front of ∫ v du.")
    return {"correct": False, "concept": "integration_by_parts_signs", "feedback": hint,
            "details": f"d/dx of your answer minus the integrand is {flipped}, not 0."}


def _grade_python(key: Dict[str, Any], answer: str) -> Dict[str, Any]:
    from backend.sandbox import run_student_code

    from backend import python_diagnosis

    concept = TOPIC_CONCEPT.get(key.get("topic_id", ""), None)
    run = run_student_code(f"{answer}\n\n{key['tests']}")
    produced = (run.get("stdout") or "").strip()
    if run.get("success") and produced == key["expected"]:
        return {"correct": True, "feedback": "Correct: your code passed every test.", "concept": concept}
    # Name the misconception from what the run actually did (exception, line, output), not from a guess.
    found = python_diagnosis.diagnose(answer, run, key["expected"], hint_concept=concept)
    extra = {"detected_bug": found["concept"], "diagnosis": found} if found else {}
    if not run.get("success"):
        return {"correct": False, "concept": concept, **extra,
                "feedback": f"Your code stopped with {run.get('error_type')}: {run.get('error_message')}"
                            + (f" {found['title']}." if found else ""),
                "details": produced}
    return {"correct": False, "concept": concept, **extra,
            "feedback": "Your code runs, but one of the hidden tests printed something different."
                        + (f" {found['evidence']}" if found else ""),
            "details": f"Your output:\n{produced}"}


# ----------------------------------------------------------------------------- formatting

def _k(k: int) -> str:
    return "" if k == 1 else str(k)


def _pretty_poly(a: int, b: int, c: int) -> str:
    out = f"{'' if a == 1 else a}x²"
    out += f" {'+' if b > 0 else '−'} {'' if abs(b) == 1 else abs(b)}x"
    out += f" {'+' if c > 0 else '−'} {abs(c)}"
    return out


def _pretty_bracket(p: int, q: int) -> str:
    return f"({'' if p == 1 else p}x {'+' if q > 0 else '−'} {abs(q)})"


def _coef(f: Fraction) -> str:
    return "" if f == 1 else f"({f})"


def _ibp_solution(fn: str, k: int) -> str:
    kk = _coef(Fraction(1, k))
    k2 = _coef(Fraction(1, k * k))
    if fn == "sin":
        return f"−{kk}x·cos({_k(k)}x) + {k2}sin({_k(k)}x) + C"
    if fn == "cos":
        return f"{kk}x·sin({_k(k)}x) + {k2}cos({_k(k)}x) + C"
    return f"{kk}x·e^({_k(k)}x) − {k2}e^({_k(k)}x) + C"


def topic_for_concept(concept: str) -> Optional[str]:
    """The Practice Lab topic that gives evidence about a concept."""
    if concept in backend_code.BUGS_ADD:
        return "math_fractions"
    if concept in backend_code.BUGS_DIV:
        return "math_fraction_division"
    for topic, key in TOPIC_CONCEPT.items():
        if key == concept:
            return topic
    return None


def recommend(masteries: Dict[str, float], last_seen: Dict[str, str], now_iso: str,
              review_after_days: int = 3) -> Optional[Dict[str, Any]]:
    """What to practise next: the weakest concept not yet mastered, else the mastered one longest unseen
    (spaced review). None when there is no evidence yet."""
    from datetime import datetime

    practisable = {k: v for k, v in masteries.items() if topic_for_concept(k)}
    if not practisable:
        return None
    weak = [k for k, v in practisable.items() if v < 0.8]
    if weak:
        concept = min(weak, key=lambda k: practisable[k])
        reason = "weakest"
    else:
        now = datetime.fromisoformat(now_iso.replace("Z", "+00:00"))

        def age(k: str) -> float:
            try:
                seen = datetime.fromisoformat(str(last_seen.get(k, "")).replace("Z", "+00:00"))
                if seen.tzinfo is None:
                    seen = seen.replace(tzinfo=now.tzinfo)
                return (now - seen).total_seconds()
            except ValueError:
                return float("inf")

        concept = max(practisable, key=age)
        if age(concept) < review_after_days * 86400:
            return None
        reason = "review"
    name, subject = CONCEPT_NAMES.get(concept, (concept, "Mathematics"))
    return {"concept": concept, "name": name, "subject": subject, "topic_id": topic_for_concept(concept),
            "mastery_percent": int(round(practisable[concept] * 100)), "reason": reason}
