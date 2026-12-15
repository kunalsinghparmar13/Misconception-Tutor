"""Pre/post study: does targeted practice reduce a learner's fraction-addition errors, including on transfer items?

A learner takes a short pretest, practises, then takes a posttest made of fresh items (new numbers). Each test has:

* near items: fraction additions like the ones practised (a/b + c/d), and
* transfer items: the same skill in a form that was not practised:
  - a word problem (same arithmetic, described in words), and
  - a subtraction a/b - c/d (the same "unlike denominators" idea, a different operation).

Answers are graded on the server (keys never leave it) and no correctness feedback is shown during a test, so
the test itself does not teach. For each wrong answer the buggy rule is identified (addition rules from
backend_code, subtraction analogues below), so the report can count misconception errors, not only wrong answers.

The report compares pre and post per learner and across learners (mean gain, a 95% interval and Hake's normalised
gain). It reports what the data says; with few learners the interval will be wide, and without a control group a
gain cannot be credited to the tutor alone. Both caveats are returned with the numbers.
"""

from __future__ import annotations

import json
import math
import random
from fractions import Fraction
from typing import Any, Dict, List, Optional, Tuple

from backend import answer_keys, backend_code

PHASES = ("pre", "post")
NEAR_ITEMS = 4
KIND = "study"

# Subtraction analogues of the addition rules, used only to label errors on the subtraction transfer item.
BUGS_SUB = {
    "M1_add_across": lambda a, b, c, d: (a - c, b - d),                     # subtract across
    "M2_tops_add_bottoms_multiply": lambda a, b, c, d: (a - c, b * d),       # subtract tops, multiply bottoms
    "M6_keep_first_denominator": lambda a, b, c, d: (a - c, b),              # keep the first bottom
}

_CONTEXTS = [
    ("A recipe uses {f1} of a cup of milk and {f2} of a cup of water. How many cups of liquid is that in total?"),
    ("Asha walked {f1} of a kilometre to the shop and then {f2} of a kilometre to school. How far did she walk?"),
    ("A tank was {f1} full. Then {f2} of the tank was added. How full is the tank now?"),
]


def _fraction_pair(rng: random.Random, unlike: bool = True) -> Tuple[int, int, int, int]:
    while True:
        b, d = rng.choice([3, 4, 5, 6, 8, 10, 12]), rng.choice([2, 3, 4, 5, 6, 8, 9])
        a, c = rng.randint(1, b - 1), rng.randint(1, d - 1)
        if (b != d) == unlike:
            return a, b, c, d


def _items(rng: random.Random) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    rules = list(backend_code.BUGS_ADD)
    for i in range(NEAR_ITEMS):
        p = backend_code.generate_targeted_problem(rules[i % len(rules)], difficulty=1)
        items.append({"type": "near", "operation": "fraction_add", "a": p["a"], "b": p["b"], "c": p["c"], "d": p["d"],
                      "text": p["text"]})
    a, b, c, d = _fraction_pair(rng)
    context = rng.choice(_CONTEXTS).format(f1=f"{a}/{b}", f2=f"{c}/{d}")
    items.append({"type": "transfer_word", "operation": "fraction_add", "a": a, "b": b, "c": c, "d": d, "text": context})
    while True:
        a, b, c, d = _fraction_pair(rng)
        if Fraction(a, b) > Fraction(c, d):
            break
    items.append({"type": "transfer_subtract", "operation": "fraction_sub", "a": a, "b": b, "c": c, "d": d,
                  "text": f"{a}/{b} - {c}/{d} = ?"})
    rng.shuffle(items)
    return items


def _exact(item: Dict[str, Any]) -> Fraction:
    x, y = Fraction(item["a"], item["b"]), Fraction(item["c"], item["d"])
    return x + y if item["operation"] == "fraction_add" else x - y


def _bugs(item: Dict[str, Any], answer: Optional[Fraction]) -> List[str]:
    if answer is None:
        return []
    if item["operation"] == "fraction_add":
        return backend_code.match_bugs("fraction_add", item["a"], item["b"], item["c"], item["d"], answer)
    hits = []
    for bug_id, rule in BUGS_SUB.items():
        top, bot = rule(item["a"], item["b"], item["c"], item["d"])
        if bot and Fraction(top, bot) == answer:
            hits.append(bug_id)
    return hits


def start_test(conn, learner_id: str, phase: str, seed: Optional[int] = None) -> Dict[str, Any]:
    """Issue a pre- or posttest. Each item's key (with the answer) stays on the server."""
    if phase not in PHASES:
        raise ValueError("phase must be 'pre' or 'post'")
    rng = random.Random(seed)
    test_id = f"{phase}_{random.Random().getrandbits(48):012x}"
    public = []
    for n, item in enumerate(_items(rng)):
        key = {**item, "phase": phase, "test_id": test_id, "correct": backend_code.format_fraction(_exact(item))}
        item_id = answer_keys.issue(conn, learner_id, KIND, key)
        public.append({"id": item_id, "number": n + 1, "text": item["text"]})
    return {"test_id": test_id, "phase": phase, "items": public,
            "instructions": "Answer each as a fraction, like 5/12. You will see your results after the test."}


def submit_answer(conn, learner_id: str, item_id: str, answer: str) -> Dict[str, Any]:
    """Grade and store one answer. Only the first answer to an item counts; no correctness is returned."""
    key = answer_keys.fetch(conn, item_id, learner_id, kind=KIND)
    if not key:
        return {"error": "This test item has expired or is not yours."}
    if key.get("attempts", 0) >= 1:
        return {"recorded": False, "reason": "already answered"}
    parsed = backend_code.parse_fraction(answer or "")
    correct = parsed is not None and parsed == _exact(key)
    bugs = [] if correct else _bugs(key, parsed)
    answer_keys.record_attempt(conn, item_id, correct)
    conn.execute(
        "UPDATE answer_keys SET payload_json = ? WHERE id = ? AND learner_id = ?",
        (json.dumps({**{k: v for k, v in key.items() if k not in {"attempts", "solved", "id", "learner_id",
                                                                    "kind", "created_at"}},
                     "answer": answer[:40], "is_correct": correct, "bugs": bugs}), item_id, learner_id),
    )
    return {"recorded": True}


def _learner_rows(conn, learner_id: Optional[str] = None) -> List[Tuple[str, Dict[str, Any]]]:
    answer_keys.init_table(conn)
    sql = "SELECT learner_id, payload_json FROM answer_keys WHERE kind = ?"
    args: List[Any] = [KIND]
    if learner_id is not None:
        sql += " AND learner_id = ?"
        args.append(learner_id)
    out = []
    for lid, payload in conn.execute(sql + " ORDER BY created_at", args).fetchall():
        try:
            out.append((lid, json.loads(payload)))
        except (TypeError, ValueError):
            continue
    return out


def _score(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    answered = [i for i in items if "is_correct" in i]

    def rate(sel: List[Dict[str, Any]]) -> Optional[float]:
        return round(sum(i["is_correct"] for i in sel) / len(sel), 3) if sel else None

    near = [i for i in answered if i["type"] == "near"]
    transfer = [i for i in answered if i["type"].startswith("transfer")]
    misconception_errors = sum(1 for i in answered if i.get("bugs"))
    return {"answered": len(answered), "accuracy": rate(answered), "near_accuracy": rate(near),
            "transfer_accuracy": rate(transfer),
            "misconception_error_rate": round(misconception_errors / len(answered), 3) if answered else None}


def learner_result(conn, learner_id: str) -> Dict[str, Any]:
    """This learner's latest pre- and posttest scores (only completed answers count)."""
    tests: Dict[str, Dict[str, List[Dict[str, Any]]]] = {"pre": {}, "post": {}}
    for _lid, item in _learner_rows(conn, learner_id):
        tests.setdefault(item.get("phase", ""), {}).setdefault(item.get("test_id", ""), []).append(item)
    out: Dict[str, Any] = {}
    for phase in PHASES:
        runs = list(tests.get(phase, {}).values())
        # The latest finished test; a retake left half-done does not hide an earlier finished one.
        finished = [r for r in runs if all("is_correct" in i for i in r)]
        chosen = finished[-1] if finished else (runs[-1] if runs else None)
        out[phase] = _score(chosen) if chosen else None
    if out["pre"] and out["post"] and out["pre"]["accuracy"] is not None and out["post"]["accuracy"] is not None:
        out["gain"] = round(out["post"]["accuracy"] - out["pre"]["accuracy"], 3)
    return out


def _mean_ci(xs: List[float]) -> Dict[str, Any]:
    n = len(xs)
    if n == 0:
        return {"n": 0, "mean": None, "ci95": None}
    mean = sum(xs) / n
    if n < 2:
        return {"n": n, "mean": round(mean, 3), "ci95": None}
    sd = math.sqrt(sum((x - mean) ** 2 for x in xs) / (n - 1))
    half = 1.96 * sd / math.sqrt(n)
    return {"n": n, "mean": round(mean, 3), "ci95": [round(mean - half, 3), round(mean + half, 3)]}


def report(conn) -> Dict[str, Any]:
    """Across learners who finished both tests: mean pre/post change for each measure, and Hake's normalised gain."""
    learners = sorted({lid for lid, _ in _learner_rows(conn)})
    measures = ("accuracy", "near_accuracy", "transfer_accuracy", "misconception_error_rate")
    diffs: Dict[str, List[float]] = {m: [] for m in measures}
    hake: List[float] = []
    for lid in learners:
        r = learner_result(conn, lid)
        if not (r.get("pre") and r.get("post")):
            continue
        for m in measures:
            if r["pre"][m] is not None and r["post"][m] is not None:
                diffs[m].append(r["post"][m] - r["pre"][m])
        pre, post = r["pre"]["accuracy"], r["post"]["accuracy"]
        if pre is not None and post is not None and pre < 1:
            hake.append((post - pre) / (1 - pre))
    paired = len(diffs["accuracy"])
    return {
        "learners_with_both_tests": paired,
        "change_post_minus_pre": {m: _mean_ci(v) for m, v in diffs.items()},
        "normalised_gain": _mean_ci(hake),
        "caveats": [
            "No control group: a gain shows change after practice, not that the tutor caused it.",
            "Fewer than 30 learners gives a wide interval; treat small-n results as a pilot."
            if paired < 30 else "Interval assumes learners are independent.",
            "For misconception_error_rate a negative change is the improvement.",
        ],
    }
