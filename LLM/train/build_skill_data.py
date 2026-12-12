"""Build two small training sets whose labels are exact (no model wrote them), for the skills the benchmark found weak.

    PYTHONPATH=.:src:LLM python LLM/train/build_skill_data.py --out LLM/data/skills [--n 600] [--seed 7]

1. correct_is_correct.jsonl - the learner's maths answer is checked exactly (tutor_agents.grounding: fractions,
   arithmetic, equations, algebra with SymPy). About 60% of rows are RIGHT answers, answered in the app's CONFIRMER
   format ("Verdict: Correct! ..."); the rest are wrong answers made by a known mistake (adding across fractions,
   a sign slip, forgetting the power rule), answered in the EXPLAINER format with the real mistake named.
   Why: on ProcessBench both models called fully correct work wrong (Gemma accepted 4 of 10).
2. code_tracing.jsonl - small random programs that were actually run; the reply is the real output with a short
   reason. Plus learner-prediction rows ("I think it prints 12") confirmed or corrected against the real run.
   Why: both models predicted program output right only 30% of the time (CRUXEval).

Every row is chat format ({"messages": [...]}) built like the app builds its prompts, so it plugs into
retrain_gemma.py and build_humex_v6.py --extra.
"""

from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "LLM"), str(ROOT)]

from tutor_agents import grounding as gr  # noqa: E402
from tutor_agents import prompts  # noqa: E402


def fr(x: Fraction) -> str:
    return gr.fmt(Fraction(x))


def user_turn(message: str, g: gr.Grounding) -> str:
    """Exactly how ExplainerAgent builds its user turn."""
    text = f"Learner's message:\n{message}\n"
    return text + (f"\n{g.facts_block()}\n" if g.facts_block() else "")


# ---------------------------------------------------------------------------------------------- maths problems

def fraction_add(rng):
    b, d = rng.sample([2, 3, 4, 5, 6, 8, 10, 12], 2)
    a, c = rng.randint(1, b - 1), rng.randint(1, d - 1)
    right = Fraction(a, b) + Fraction(c, d)
    lcm = b * d // __import__("math").gcd(b, d)
    why = (f"Fractions can only be added when they count the same size of piece. Rewriting both over {lcm} makes the "
           f"pieces equal, then you add the tops: {a * (lcm // b)}/{lcm} + {c * (lcm // d)}/{lcm}.")
    wrong = Fraction(a + c, b + d)
    mistake = ("Adding across", f"You added the tops ({a}+{c}) and the bottoms ({b}+{d}).",
               "Adding tops and bottoms works for whole numbers, so it feels natural, but the bottom number is the "
               "size of the piece, not a count. This is a very common mistake.",
               why)
    return f"{a}/{b} + {c}/{d}", fr(right), (fr(wrong) if wrong != right else None), why, mistake


def equation(rng):
    a, x, b = rng.randint(2, 9), rng.randint(-6, 9), rng.randint(1, 20)
    c = a * x + b
    why = f"Undo the +{b} by subtracting {b} from both sides ({a}x = {c - b}), then divide both sides by {a}."
    wrong = Fraction(c + b, a)          # sign slip: moved +b across without changing its sign
    mistake = ("Moving a term without changing its sign",
               f"You moved +{b} to the other side but added it: {a}x = {c} + {b}.",
               "When a term crosses the equals sign it must do the opposite operation. Forgetting the sign is a "
               "common slip when working fast.", why)
    return f"Solve {a}x + {b} = {c}", f"x = {x}", (f"x = {fr(wrong)}" if wrong != x else None), why, mistake


def derivative(rng):
    n, k = rng.randint(2, 6), rng.randint(1, 9)
    right = f"{k * n}x^{n - 1}" if n > 2 else f"{k * n}x"
    wrong = f"{k}x^{n - 1}" if n > 2 else f"{k}x"      # forgot to multiply by the power
    why = f"The power rule: bring the power {n} down to multiply, then lower the power by one."
    mistake = ("Forgetting to multiply by the power",
               f"You lowered the power to {n - 1} but did not multiply {k} by {n}.",
               "The power rule has two steps, and it is easy to do only the second one.", why)
    return f"derivative of {k}x^{n}", right, wrong, why, mistake


def quadratic(rng):
    p, q = rng.sample(range(-7, 8), 2)
    s, t = -(p + q), p * q
    poly = "x^2" + (f" + {s}x" if s > 0 else f" - {-s}x" if s < 0 else "") + (f" + {t}" if t > 0 else f" - {-t}" if t < 0 else "")
    lo, hi = sorted((p, q))
    why = f"It factorises as (x {'-' if lo >= 0 else '+'} {abs(lo)})(x {'-' if hi >= 0 else '+'} {abs(hi)}) = 0, and a product is zero when either factor is."
    mistake = ("Keeping only one solution", f"You found x = {hi} but a quadratic like this has two solutions.",
               "Once one value works it feels finished, but each factor gives its own solution.", why)
    return f"Solve {poly} = 0", f"x = {lo} and x = {hi}", f"x = {hi}", why, mistake


MATHS = [fraction_add, equation, derivative, quadratic]
RIGHT_MSG = ["{p}. I got {a}. Is that right?", "For {p} my answer is {a}", "I worked out {p} and got {a}",
             "{p} - I think it's {a}. Can you check?"]
WRONG_MSG = RIGHT_MSG


def confirm_reply(answer: str, why: str, rng) -> str:
    nxt = rng.choice(["Try one where the numbers are bigger: does the same method still work?",
                      "Can you make up a similar problem whose answer is a whole number?",
                      "What would change if the plus were a minus?"])
    return f"Verdict: Correct! Your answer {answer} is right.\nWhy it works: {why}\nCheck yourself: {nxt}"


def explain_reply(mistake, rng) -> str:
    name, where, why_mistake, right_idea = mistake
    check = rng.choice(["Can you redo it with this idea and compare?", "Which step would you change now, and why?"])
    return (f"Misconception: {name}\nWhat went wrong: {where}\nWhy you made this mistake: {why_mistake}\n"
            f"How to think about it correctly: {right_idea}\nCheck yourself: {check}")


def maths_rows(n: int, rng) -> list:
    rows, tries = [], 0
    while len(rows) < n and tries < n * 20:
        tries += 1
        problem, right, wrong, why, mistake = rng.choice(MATHS)(rng)
        correct = rng.random() < 0.6 or wrong is None
        msg = rng.choice(RIGHT_MSG if correct else WRONG_MSG).format(p=problem, a=right if correct else wrong)
        g = gr.ground(msg, "Mathematics")
        if g.student_correct is not correct:      # the exact check must agree, or the row is dropped
            continue
        system = prompts.CONFIRMER if correct else prompts.EXPLAINER
        reply = confirm_reply(right, why, rng) if correct else explain_reply(mistake, rng)
        rows.append({"messages": [{"role": "system", "content": system},
                                  {"role": "user", "content": user_turn(msg, g)},
                                  {"role": "assistant", "content": reply}],
                     "category": "maths-" + ("right" if correct else "wrong")})
    return rows


# ---------------------------------------------------------------------------------------------- code tracing

def prog(rng):
    """(code, one-line reason). Small programs that exercise the things models trace badly."""
    a, b, k = rng.randint(1, 6), rng.randint(7, 15), rng.randint(2, 4)
    xs = rng.sample(range(1, 20), 5)
    w = rng.choice(["banana", "python", "tutor", "level", "missing"])
    options = [
        (f"total = 0\nfor i in range({a}, {b}, {k}):\n    total += i\nprint(total)",
         f"range({a}, {b}, {k}) stops before {b}, so it adds {list(range(a, b, k))}."),
        (f"xs = {xs}\nprint(xs[1:4], xs[-1])", "A slice includes the start index and stops before the end index."),
        (f"xs = {xs}\nys = xs\nys.append({a})\nprint(len(xs))", "ys = xs does not copy: both names point to one list."),
        (f"print({b} // {k}, {b} % {k}, {b} / {k})", "// keeps the whole part, % the remainder, / always gives a float."),
        (f"word = '{w}'\nprint(word.count('{w[1]}'), word[::-1])", "count finds every match; [::-1] reverses."),
        (f"d = {{}}\nfor ch in '{w}':\n    d[ch] = d.get(ch, 0) + 1\nprint(d)",
         "Keys keep the order they were first added; get(ch, 0) starts each count at 0."),
        (f"def f(n):\n    if n <= 1:\n        return 1\n    return n * f(n - 1)\nprint(f({a + 1}))", "Each call multiplies by n until n reaches 1."),
        (f"x = {a}\ndef g():\n    x = {b}\n    return x\nprint(g(), x)", "x inside g is a new local name; the outer x is unchanged."),
        (f"xs = {xs}\nprint(sorted(xs)[{k - 2}], max(xs) - min(xs))", "sorted returns a new list in increasing order."),
        (f"s = ''\nfor i in range({k + 1}):\n    s += str(i) * i\nprint(s)", "str(i) * i repeats the digit i times; i = 0 adds nothing."),
        (f"n = {b}\nsteps = 0\nwhile n != 1:\n    n = n // 2 if n % 2 == 0 else 3 * n + 1\n    steps += 1\nprint(steps)",
         "The loop runs until n reaches 1, counting each step."),
        (f"print([x * x for x in range({k + 2}) if x % 2 == 1])", "Only odd x pass the filter; each is squared."),
    ]
    return rng.choice(options)


def run(code: str):
    try:
        res = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=5)
    except subprocess.TimeoutExpired:
        return None
    return res.stdout.strip() if res.returncode == 0 and res.stdout.strip() else None


TRACE_SYSTEM = (prompts.COMMON + "\n\nYOUR JOB: predict exactly what the learner's Python program prints. Trace it "
                "step by step in your head, then give the exact output.")


def tracing_rows(n: int, rng) -> list:
    rows, seen = [], set()
    while len(rows) < n:
        code, reason = prog(rng)
        if code in seen:
            continue
        seen.add(code)
        out = run(code)
        if out is None:
            continue
        if rng.random() < 0.5:   # plain tracing question
            rows.append({"messages": [
                {"role": "system", "content": TRACE_SYSTEM},
                {"role": "user", "content": f"What does this print?\n```python\n{code}\n```"},
                {"role": "assistant", "content": f"Why: {reason}\nOutput:\n```\n{out}\n```"}],
                "category": "trace"})
            continue
        # learner prediction, right or wrong, checked against the real output exactly like the app does
        correct = rng.random() < 0.5
        guess = out if correct else rng.choice([out + "0", out.replace("1", "2", 1), out.split("\n")[0] + " ?"])
        guess = " ".join(guess.split())
        if not correct and guess == " ".join(out.split()):
            continue
        msg = f"```python\n{code}\n```\nI think it prints {guess}"
        g = gr.ground(msg, "Python")
        if g.student_correct is not correct:
            continue
        if correct:
            reply = confirm_reply(guess, reason, rng)
            system = prompts.CONFIRMER
        else:
            reply = explain_reply(("Tracing the code from memory", f"You predicted {guess}, but running it prints {' '.join(out.split())}.",
                                   "It is easy to skip a detail when reading code quickly.", reason), rng)
            system = prompts.EXPLAINER
        rows.append({"messages": [{"role": "system", "content": system},
                                  {"role": "user", "content": user_turn(msg, g)},
                                  {"role": "assistant", "content": reply}],
                     "category": "predict-" + ("right" if correct else "wrong")})
    return rows


# ---------------------------------------------------------------------------------------------- first wrong step
# The Explainer must say "the exact step where their work first goes off track". These rows teach that with
# exact labels: a worked solution is computed step by step, then (in 80% of rows) one step's result is changed
# and every later step carries the wrong value on, as a real slip would. That step is the first error.
STORIES = [
    ("A shop has {a} boxes of {b} pens. It sells {c} pens and then gets {d} more boxes. How many pens now?",
     [("{a} boxes x {b} pens", "*", "a", "b"), ("minus {c} sold", "-", None, "c"), ("{d} boxes x {b} pens", "*", "d", "b"),
      ("add the new pens", "+", None, None)]),
    ("Riya saves {a} rupees a week for {b} weeks, spends {c} rupees, then saves {d} more rupees. How much does she have?",
     [("{a} a week x {b} weeks", "*", "a", "b"), ("minus {c} spent", "-", None, "c"), ("plus {d} more", "+", None, "d")]),
    ("A train goes {a} km/h for {b} hours, then {c} km/h for {d} hours. How far does it go in total?",
     [("{a} x {b}", "*", "a", "b"), ("{c} x {d}", "*", "c", "d"), ("add both distances", "+", None, None)]),
]


def _steps(story, v):
    """(text, value) for each step, computed exactly."""
    out, prev, results = [], None, []
    for text, op, x, y in story:
        left = v[x] if x else prev
        right = v[y] if y else (results[-2] if len(results) >= 2 else prev)
        value = {"*": left * right, "+": left + right, "-": left - right}[op]
        out.append([text.format(**v), op, left, right, value])
        results.append(value)
        prev = value
    return out


def step_check_rows(n: int, rng) -> list:
    rows = []
    while len(rows) < n:
        question, story = rng.choice(STORIES)
        v = {"a": rng.randint(3, 15), "b": rng.randint(4, 12), "c": rng.randint(2, 20), "d": rng.randint(2, 9)}
        steps = _steps(story, v)
        if any(s[4] < 0 for s in steps):
            continue
        bad = rng.randrange(len(steps)) if rng.random() < 0.8 else None
        if bad is not None:  # one slip, then the later steps honestly use the wrong number
            steps[bad][4] += rng.choice([-10, -2, -1, 1, 2, 10])
            for k in range(bad + 1, len(steps)):
                text, op, x, y = story[k]
                left = v[x] if x else steps[k - 1][4]
                right = v[y] if y else (steps[k - 2][4] if k >= 2 else steps[k - 1][4])
                steps[k][2:] = [left, right, {"*": left * right, "+": left + right, "-": left - right}[op]]
        sym = {"*": "x", "+": "+", "-": "-"}
        lines = "\n".join(f"Step {i + 1}: {t}: {lhs} {sym[op]} {rhs} = {val}" for i, (t, op, lhs, rhs, val) in enumerate(steps))
        q = question.format(**v)
        none_label = rng.choice(["0", "-1"])
        prompt = (f"{q}\n\nA learner's working:\n{lines}\n\nWhich is the FIRST step with a mistake? Check each step's "
                  f"arithmetic. Write the final line as 'Answer: <step number>', or 'Answer: {none_label}' if every step is correct.")
        if bad is None:
            reply = "Each step's arithmetic checks out:\n" + "\n".join(
                f"Step {i + 1}: {lhs} {sym[op]} {rhs} = {val}, correct." for i, (_, op, lhs, rhs, val) in enumerate(steps))
            reply += f"\nAnswer: {none_label}"
        else:
            checks = [f"Step {i + 1}: {lhs} {sym[op]} {rhs} = {val}, correct." for i, (_, op, lhs, rhs, val) in enumerate(steps[:bad])]
            _, op, lhs, rhs, val = steps[bad]
            right = {"*": lhs * rhs, "+": lhs + rhs, "-": lhs - rhs}[op]
            checks.append(f"Step {bad + 1}: {lhs} {sym[op]} {rhs} is {right}, not {val}. This is the first mistake; "
                          "later steps carry the wrong number on.")
            reply = "\n".join(checks) + f"\nAnswer: {bad + 1}"
        rows.append({"messages": [{"role": "user", "content": prompt}, {"role": "assistant", "content": reply}],
                     "category": "step-" + ("none" if bad is None else str(bad + 1))})
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "LLM" / "data" / "skills")
    ap.add_argument("--n", type=int, default=600, help="rows per file")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--only", choices=["correct_is_correct", "code_tracing", "step_check"],
                    help="build one file and leave the others as they are")
    args = ap.parse_args()
    rng = random.Random(args.seed)
    if args.only == "step_check":  # pure arithmetic, needs no sandbox
        builders = {"step_check": lambda: step_check_rows(args.n, rng)}
    else:
        if gr.run_code("print(1)") is None:
            raise SystemExit("The app sandbox is not importable: run from the repo root with PYTHONPATH=.:src:LLM")
        builders = {"correct_is_correct": lambda: maths_rows(args.n, rng), "code_tracing": lambda: tracing_rows(args.n, rng),
                    "step_check": lambda: step_check_rows(args.n, rng)}
        if args.only:
            builders = {args.only: builders[args.only]}
    args.out.mkdir(parents=True, exist_ok=True)
    for name, rows in ((name, build()) for name, build in builders.items()):
        cats = {}
        with (args.out / f"{name}.jsonl").open("w", encoding="utf-8") as f:
            for r in rows:
                cats[r["category"]] = cats.get(r["category"], 0) + 1
                f.write(json.dumps({"messages": r["messages"]}, ensure_ascii=False) + "\n")
        print(f"{name}: {len(rows)} rows {dict(sorted(cats.items()))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
