"""Confusion-matrix evaluation of the fraction misconception classifier, on simulated learners.

Each simulated learner holds one hypothesis (a buggy rule from backend_code, or "correct") and answers fraction
problems: with probability FOLLOW they apply their rule exactly, otherwise they slip (half the time to the right
answer, half the time to a random wrong fraction). The simulator is separate from the posterior's own answer model.

Three classifiers are compared on the same learners:

  single_match   the old method: the first buggy rule that reproduces the learner's FIRST answer
  posterior_rand the Bayesian posterior after ROUNDS problems chosen at random (BKT-style targeting)
  posterior_eig  the Bayesian posterior after ROUNDS problems chosen by expected information gain

What this shows: whether the classifier can tell the rules apart, and how many questions it needs. What it does
not show: how real learners behave (their slips are not uniform, and many hold rules we do not model). For real
students see LLM/eval/diagnosis (Eedi), which is licensed and kept out of git.

Run:  PYTHONPATH=src:.:LLM python LLM/eval/confusion/run_confusion.py [--learners 200] [--rounds 3] [--seed 7]
Writes LLM/eval/confusion/results.json and prints the matrices.
"""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

from backend import backend_code as B
from backend import diagnosis as D

FOLLOW = 0.85


def simulate_answer(rng: random.Random, truth: str, op: str, p: dict) -> Fraction:
    exact = Fraction(p["correct_answer"]) if isinstance(p["correct_answer"], str) and "/" not in p["correct_answer"] \
        else B.parse_fraction(str(p["correct_answer"]))
    if truth != D.CORRECT and rng.random() < FOLLOW:
        top, bot = D.rules_for(op)[truth](p["a"], p["b"], p["c"], p["d"])
        if bot:
            return Fraction(top, bot)
    if truth == D.CORRECT and rng.random() < FOLLOW + (1 - FOLLOW) / 2:
        return exact
    if rng.random() < 0.5:
        return exact
    return Fraction(rng.randint(1, 30), rng.randint(2, 40))


def classify_single(op: str, p: dict, ans: Fraction) -> str:
    exact = B.parse_fraction(str(p["correct_answer"]))
    if ans == exact:
        return D.CORRECT
    hit = B.match_bug(op, p["a"], p["b"], p["c"], p["d"], ans)
    return hit or D.OTHER


def run(op: str, learners: int, rounds: int, rng: random.Random) -> dict:
    truths = list(D.rules_for(op)) + [D.CORRECT]
    labels = truths + [D.OTHER]
    mats = {k: defaultdict(Counter) for k in ("single_match", "posterior_rand", "posterior_eig")}
    for truth in truths:
        for _ in range(learners):
            # random problems (shared by single_match and posterior_rand)
            post = D.prior(op)
            first = None
            for r in range(rounds):
                p = B.generate_targeted_problem(rng.choice(list(D.rules_for(op))), difficulty=1)
                ans = simulate_answer(rng, truth, op, p)
                if r == 0:
                    first = classify_single(op, p, ans)
                post = D.update(post, op, p["a"], p["b"], p["c"], p["d"], ans)
            mats["single_match"][truth][first] += 1
            mats["posterior_rand"][truth][D.summary(post)["most_likely"]] += 1
            # information-gain probes
            post = D.prior(op)
            for _r in range(rounds):
                cands = B.generate_candidate_batch(16, difficulty=1, operation=op)
                p, _g = D.choose_probe(post, op, cands)
                ans = simulate_answer(rng, truth, op, p)
                post = D.update(post, op, p["a"], p["b"], p["c"], p["d"], ans)
            mats["posterior_eig"][truth][D.summary(post)["most_likely"]] += 1
    out = {"labels": labels, "truths": truths, "learners_per_truth": learners, "rounds": rounds}
    for name, m in mats.items():
        total = sum(sum(row.values()) for row in m.values())
        right = sum(m[t][t] for t in truths)
        out[name] = {
            "accuracy": round(right / total, 4),
            "matrix": {t: {lbl: m[t][lbl] for lbl in labels} for t in truths},
            "per_truth_recall": {t: round(m[t][t] / max(1, sum(m[t].values())), 3) for t in truths},
        }
    return out


def print_matrix(name: str, res: dict) -> None:
    labels, truths = res["labels"], res["truths"]
    short = {lbl: lbl.split("_")[0] for lbl in labels}
    print(f"\n{name}: accuracy {res[name]['accuracy']:.1%}   (rows = true rule, columns = predicted)")
    print("true\\pred " + " ".join(f"{short[lbl]:>8}" for lbl in labels))
    for t in truths:
        print(f"{short[t]:>9} " + " ".join(f"{res[name]['matrix'][t][lbl]:>8}" for lbl in labels))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--learners", type=int, default=200)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    random.seed(args.seed)
    rng = random.Random(args.seed)
    results = {"seed": args.seed, "follow_rate": FOLLOW,
               "note": "Simulated learners, not real students. See the module docstring."}
    for op in ("fraction_add", "fraction_div"):
        res = run(op, args.learners, args.rounds, rng)
        results[op] = res
        print(f"\n===== {op} ({args.learners} learners per rule, {args.rounds} questions each)")
        for name in ("single_match", "posterior_rand", "posterior_eig"):
            print_matrix(name, res)
    path = Path(__file__).with_name("results.json")
    path.write_text(json.dumps(results, indent=1))
    print(f"\nwrote {path}")


if __name__ == "__main__":
    main()
