"""Bayesian diagnosis of fraction misconceptions: a posterior over buggy rules, and information-gain probing.

One wrong answer often fits more than one buggy rule (1/2 + 1/3 = 2/6 fits M2 and M3), so a single answer cannot
name the misconception for sure. Instead each learner gets a probability for every hypothesis:

* each buggy rule for the operation (BUGS_ADD or BUGS_DIV in backend_code),
* "correct" (the learner knows the method), and
* "other" (a mistake none of our rules describes).

Every answer updates that posterior with Bayes' rule. To pick the next question, every candidate problem is scored by
its expected information gain: how much, on average, the learner's answer would shrink the uncertainty (entropy) of
the posterior. A problem on which the likely rules all give the same wrong answer scores near 0; one on which they
give different answers scores high, so the tutor asks the question that tells them apart.

The answer model is deliberately simple and its numbers are assumptions, not fitted values (see OUTCOME_MODEL).
"""

from __future__ import annotations

import json
import math
from fractions import Fraction
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from backend import backend_code

CORRECT = "correct"
OTHER = "other"
UNKNOWN = "unknown_answer"   # an answer no hypothesis predicts

# How a learner who holds each hypothesis answers. These are modelling assumptions (a 10% slip rate), chosen to be
# simple and stated openly; tests/test_diagnosis.py checks the behaviour they produce, not the exact values.
OUTCOME_MODEL = {
    "rule_follow": 0.80,   # a learner with buggy rule R gives R's answer
    "rule_correct": 0.10,  # ... gets it right anyway
    "rule_other": 0.10,    # ... makes some other slip
    "correct_right": 0.90,  # a learner who knows the method gets it right
    "correct_slip": 0.10,
    "other_unknown": 0.70,  # a learner with an unmodelled mistake gives an answer no rule predicts
    "other_right": 0.10,
    "other_rule": 0.20,    # ... or lands on some rule's answer by chance (shared among those answers)
}


def rules_for(operation: str) -> Dict[str, Any]:
    return backend_code.BUGS_ADD if operation == "fraction_add" else backend_code.BUGS_DIV


def hypotheses(operation: str) -> List[str]:
    return list(rules_for(operation)) + [CORRECT, OTHER]


def _exact(operation: str, a: int, b: int, c: int, d: int) -> Fraction:
    return Fraction(a, b) + Fraction(c, d) if operation == "fraction_add" else Fraction(a, b) / Fraction(c, d)


def _rule_answers(operation: str, a: int, b: int, c: int, d: int) -> Dict[str, Optional[Fraction]]:
    out: Dict[str, Optional[Fraction]] = {}
    for bug_id, rule in rules_for(operation).items():
        try:
            top, bot = rule(a, b, c, d)
            out[bug_id] = Fraction(top, bot) if bot else None
        except (ArithmeticError, ValueError):
            out[bug_id] = None
    return out


def outcome_table(operation: str, a: int, b: int, c: int, d: int) -> Tuple[List[Any], Dict[str, Dict[Any, float]]]:
    """``(outcomes, P(outcome | hypothesis))`` for one problem. Outcomes are the exact answers the hypotheses
    predict (rules that agree share one outcome) plus UNKNOWN for anything else."""
    exact = _exact(operation, a, b, c, d)
    answers = _rule_answers(operation, a, b, c, d)
    outcomes: List[Any] = [exact] + sorted({v for v in answers.values() if v is not None and v != exact}) + [UNKNOWN]
    rule_values = [o for o in outcomes if o not in (exact, UNKNOWN)]
    m = OUTCOME_MODEL
    table: Dict[str, Dict[Any, float]] = {}
    for h in hypotheses(operation):
        p = {o: 0.0 for o in outcomes}
        if h == CORRECT:   # a slip can land anywhere, including on a rule's answer
            p[exact] += m["correct_right"]
            wrong = [o for o in outcomes if o != exact]
            for o in wrong:
                p[o] += m["correct_slip"] / len(wrong)
        elif h == OTHER:
            p[exact] += m["other_right"]
            if rule_values:
                for v in rule_values:
                    p[v] += m["other_rule"] / len(rule_values)
                p[UNKNOWN] += m["other_unknown"]
            else:
                p[UNKNOWN] += m["other_unknown"] + m["other_rule"]
        else:
            v = answers.get(h)
            target = exact if v is None or v == exact else v
            if v is None:   # the rule cannot run on these numbers: the learner does something else
                target = UNKNOWN
            p[target] += m["rule_follow"]
            p[exact] += m["rule_correct"]
            p[UNKNOWN] += m["rule_other"]
        table[h] = p
    return outcomes, table


def outcome_of(operation: str, a: int, b: int, c: int, d: int, answer: Optional[Fraction]) -> Any:
    outcomes, _ = outcome_table(operation, a, b, c, d)
    return answer if answer is not None and answer in outcomes else UNKNOWN


def prior(operation: str, masteries: Optional[Dict[str, float]] = None) -> Dict[str, float]:
    """Flat prior, or one tilted by BKT: a rule the learner has mastered (high p) is less likely to be held."""
    hs = hypotheses(operation)
    w = {h: 1.0 for h in hs}
    if masteries:
        for h in rules_for(operation):
            if h in masteries:
                w[h] = max(0.05, 1.0 - float(masteries[h]))
    total = sum(w.values())
    return {h: v / total for h, v in w.items()}


def update(post: Dict[str, float], operation: str, a: int, b: int, c: int, d: int,
           answer: Optional[Fraction]) -> Dict[str, float]:
    """Bayes' rule for one answer."""
    _, table = outcome_table(operation, a, b, c, d)
    o = outcome_of(operation, a, b, c, d, answer)
    new = {h: post.get(h, 0.0) * table[h].get(o, 0.0) for h in table}
    z = sum(new.values())
    return {h: v / z for h, v in new.items()} if z > 0 else dict(post)


def posterior(operation: str, observations: Iterable[Tuple[int, int, int, int, Optional[Fraction]]],
              masteries: Optional[Dict[str, float]] = None) -> Dict[str, float]:
    post = prior(operation, masteries)
    for a, b, c, d, answer in observations:
        post = update(post, operation, a, b, c, d, answer)
    return post


def entropy(dist: Dict[str, float]) -> float:
    return -sum(p * math.log2(p) for p in dist.values() if p > 0)


def expected_information_gain(post: Dict[str, float], operation: str, a: int, b: int, c: int, d: int) -> float:
    """Expected drop in posterior entropy (bits) from asking a/b (op) c/d."""
    outcomes, table = outcome_table(operation, a, b, c, d)
    h_now = entropy(post)
    gain = 0.0
    for o in outcomes:
        p_o = sum(post.get(h, 0.0) * table[h][o] for h in table)
        if p_o <= 0:
            continue
        after = {h: post.get(h, 0.0) * table[h][o] / p_o for h in table}
        gain += p_o * (h_now - entropy(after))
    return gain


def choose_probe(post: Dict[str, float], operation: str, candidates: Sequence[Dict[str, Any]]) -> Tuple[Dict[str, Any], float]:
    """The candidate problem with the highest expected information gain (ties: the first)."""
    best, best_gain = None, -1.0
    for p in candidates:
        g = expected_information_gain(post, operation, p["a"], p["b"], p["c"], p["d"])
        if g > best_gain:
            best, best_gain = p, g
    if best is None:
        raise ValueError("no candidate problems")
    return best, best_gain


def summary(post: Dict[str, float]) -> Dict[str, Any]:
    ranked = sorted(post.items(), key=lambda kv: -kv[1])
    top, p_top = ranked[0]
    return {
        "posterior": {h: round(p, 4) for h, p in ranked},
        "most_likely": top,
        "probability": round(p_top, 4),
        "entropy_bits": round(entropy(post), 3),
        # Only name a misconception when the evidence is strong; otherwise say it is still open.
        "confident": p_top >= 0.7,
    }


def learner_observations(conn, learner_id: str, operation: str, limit: int = 30) -> List[Tuple[int, int, int, int, Optional[Fraction]]]:
    """The learner's recent diagnosed fraction answers for ``operation``, oldest first. Operands come from the
    server's answer keys (kept 7 days), never from the browser."""
    from backend import answer_keys

    answer_keys.init_table(conn)
    rows = conn.execute(
        """SELECT k.payload_json, a.student_answer FROM attempts a
           JOIN answer_keys k ON k.id = a.problem_id AND k.learner_id = a.learner_id
           WHERE a.learner_id = ? AND k.kind = 'fraction' ORDER BY a.id DESC LIMIT ?""",
        (learner_id, limit),
    ).fetchall()
    out = []
    for payload_json, answer in reversed(rows):
        try:
            p = json.loads(payload_json)
        except (TypeError, ValueError):
            continue
        if p.get("operation") != operation:
            continue
        out.append((int(p["a"]), int(p["b"]), int(p["c"]), int(p["d"]), backend_code.parse_fraction(str(answer or ""))))
    return out
