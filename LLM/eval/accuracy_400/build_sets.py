"""Build 4 sets of 100 auto-checkable questions: maths and Python for Gemma, a different maths and Python set for Humex.

Maths answers are computed exactly (Fraction); Python answers come from really running the snippet.
No question appears in more than one set.

    python LLM/eval/accuracy_400/build_sets.py      # writes sets/*.jsonl
"""
from __future__ import annotations

import contextlib
import io
import json
import random
from fractions import Fraction
from pathlib import Path

OUT = Path(__file__).parent / "sets"
SEEN: set[str] = set()


def fr(x) -> str:
    x = Fraction(x)
    return str(x.numerator) if x.denominator == 1 else f"{x.numerator}/{x.denominator}"


# ------------------------------------------------------------------ maths (10 kinds x 10)
def m_arith(r):
    a, b, c = r.randint(12, 99), r.randint(3, 19), r.randint(2, 30)
    return f"What is {a} * {b} - {c}?", fr(a * b - c)

def m_order(r):
    a, b, c, d = r.randint(2, 20), r.randint(2, 9), r.randint(2, 9), r.randint(1, 15)
    return f"What is {a} + {b} * {c} - {d}?", fr(a + b * c - d)

def m_frac_add(r):
    a, b, c, d = r.randint(1, 5), r.randint(2, 9), r.randint(1, 5), r.randint(2, 9)
    return f"What is {a}/{b} + {c}/{d}? Give the answer as a fraction in lowest terms.", fr(Fraction(a, b) + Fraction(c, d))

def m_frac_div(r):
    a, b, c, d = r.randint(1, 6), r.randint(2, 9), r.randint(1, 6), r.randint(2, 9)
    return f"What is {a}/{b} ÷ {c}/{d}? Give the answer as a fraction in lowest terms.", fr(Fraction(a, b) / Fraction(c, d))

def m_linear(r):
    x, k, m = r.randint(-9, 12), r.randint(2, 9), r.randint(1, 20)
    return f"Solve for x: {k}x + {m} = {k * x + m}", fr(x)

def m_two_sided(r):
    x, a, c = r.randint(-6, 10), r.randint(4, 9), r.randint(1, 3)
    b = r.randint(-10, 10)
    rhs_const = a * x + b - c * x
    return f"Solve for x: {a}x + ({b}) = {c}x + ({rhs_const})", fr(x)

def m_percent(r):
    p, n = r.choice([5, 10, 12, 15, 20, 25, 30, 40, 60, 75]), r.randint(2, 40) * 10
    return f"What is {p}% of {n}?", fr(Fraction(p * n, 100))

def m_power(r):
    a, b, c = r.randint(2, 9), r.randint(2, 4), r.randint(2, 12)
    return f"What is {a}^{b} - {c}^2?", fr(a ** b - c ** 2)

def m_eval_poly(r):
    a, b, c, x = r.randint(1, 5), r.randint(-9, 9), r.randint(-12, 12), r.randint(-5, 6)
    return f"If f(x) = {a}x^2 + ({b})x + ({c}), what is f({x})?", fr(a * x * x + b * x + c)

def m_mean(r):
    xs = [r.randint(1, 60) for _ in range(r.randint(4, 6))]
    return f"What is the mean of {', '.join(map(str, xs))}? Give an exact fraction if it is not whole.", fr(Fraction(sum(xs), len(xs)))

def m_word(r):
    price, qty, paid = r.randint(3, 25), r.randint(2, 9), None
    total = price * qty
    paid = (total // 50 + 1) * 50
    return f"A pen costs {price} rupees. Riya buys {qty} pens and pays with {paid} rupees. How much change does she get?", fr(paid - total)

MATH_KINDS = [m_arith, m_order, m_frac_add, m_frac_div, m_linear, m_two_sided, m_percent, m_power, m_eval_poly, m_mean]
MATH_KINDS_ALT = MATH_KINDS[:9] + [m_word]  # Humex set swaps 'mean' for a word problem, same difficulty


# ------------------------------------------------------------------ Python (10 kinds x 10), answers by running
def p_range_sum(r):
    a, b, s = r.randint(0, 5), r.randint(6, 15), r.choice([1, 2, 3])
    return f"print(sum(range({a}, {b}, {s})))"

def p_slice(r):
    w = r.choice(["programming", "misconception", "tutorial", "algorithm", "variable", "function", "dictionary"])
    a, b, s = r.randint(0, 3), r.randint(4, 8), r.choice([1, 2, -1])
    return f"s = '{w}'\nprint(s[{a}:{b}:{s}])" if s != -1 else f"s = '{w}'\nprint(s[::-1][{a}:{b}])"

def p_intdiv(r):
    a, b = r.randint(-40, 60), r.choice([3, 4, 5, 7, -3])
    return f"print({a} // {b}, {a} % {b})"

def p_list_ops(r):
    xs = r.sample(range(1, 20), 4)
    v = r.randint(20, 30)
    op = r.choice(["append", "insert", "pop", "remove"])
    stmt = {"append": f"xs.append({v})", "insert": f"xs.insert(1, {v})", "pop": "xs.pop(0)", "remove": f"xs.remove({xs[2]})"}[op]
    return f"xs = {xs}\n{stmt}\nprint(xs)"

def p_append_none(r):
    xs = r.sample(range(1, 10), 3)
    return f"xs = {xs}\ny = xs.append({r.randint(10, 20)})\nprint(y, len(xs))"

def p_dict(r):
    keys = r.sample(["a", "b", "c", "d", "e"], 3)
    d = {k: r.randint(1, 9) for k in keys}
    k = r.choice(keys + ["z"])
    return f"d = {d}\nd['{keys[0]}'] += {r.randint(1, 5)}\nprint(d.get('{k}', 0) + len(d))"

def p_comp(r):
    n, m, k = r.randint(5, 12), r.choice([2, 3]), r.randint(0, 3)
    return f"print([x * x - {k} for x in range({n}) if x % {m} == 0])"

def p_string(r):
    w = r.choice(["Hello World", "data Science", "python Rocks", "make it Work", "zero to Hero"])
    op = r.choice(["upper()", "lower()", "title()", "swapcase()", "split()", "count('o')", "find('o')"])
    return f"print('{w}'.{op})"

def p_bool(r):
    a, b, c = r.randint(0, 10), r.randint(0, 10), r.randint(0, 10)
    return f"a, b, c = {a}, {b}, {c}\nprint(a > b and b < c or a == c, not (a < c))"

def p_loop(r):
    n, k = r.randint(3, 8), r.randint(1, 4)
    return f"total = 0\nfor i in range(1, {n}):\n    if i % 2:\n        total += i * {k}\n    else:\n        total -= i\nprint(total)"

def p_sorted(r):
    words = r.sample(["kiwi", "fig", "banana", "apple", "cherry", "date", "plum", "mango"], 4)
    key = r.choice(["len", "None", "lambda w: w[-1]"])
    rev = r.choice([True, False])
    return f"print(sorted({words}, key={key}, reverse={rev}))"

def p_strmul(r):
    s, n = r.choice(["ab", "x", "hi", "-"]), r.randint(2, 4)
    return f"print('{s}' * {n} + str({n} * {r.randint(2, 9)}))"

PY_KINDS = [p_range_sum, p_slice, p_intdiv, p_list_ops, p_append_none, p_dict, p_comp, p_string, p_bool, p_loop]
PY_KINDS_ALT = [p_range_sum, p_slice, p_intdiv, p_list_ops, p_append_none, p_dict, p_comp, p_string, p_sorted, p_strmul]


def run(code: str) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        exec(code, {})  # our own generated snippets only
    return buf.getvalue().strip()


def build(name: str, kinds, subject: str, seed: int) -> list[dict]:
    r = random.Random(seed)
    rows: list[dict] = []
    for kind in kinds:
        made = tries = 0
        while made < 10:
            tries += 1
            if tries > 5000:
                raise RuntimeError(f"{kind.__name__} cannot make 10 new questions")
            if subject == "math":
                q, ans = kind(r)
            else:
                code = kind(r)
                ans = run(code)
                if "\n" in ans:
                    continue
                q = f"What does this Python code print?\n```python\n{code}\n```"
            if q in SEEN:
                continue
            SEEN.add(q)
            made += 1
            rows.append({"id": f"{name}-{len(rows) + 1:03d}", "subject": subject, "kind": kind.__name__, "question": q, "answer": ans})
    return rows


def main() -> None:
    OUT.mkdir(exist_ok=True)
    sets = {
        "gemma_math": build("gm", MATH_KINDS, "math", 101),
        "gemma_python": build("gp", PY_KINDS, "python", 202),
        "humex_math": build("hm", MATH_KINDS_ALT, "math", 303),
        "humex_python": build("hp", PY_KINDS_ALT, "python", 404),
    }
    for name, rows in sets.items():
        (OUT / f"{name}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
        print(name, len(rows))


if __name__ == "__main__":
    main()
