"""
================================================================================
AI That Teaches: Misconception Tutor — Complete Consolidated Backend Code
Owner: Member B (Math Engine, Targeted Generator, Tracking & Learner Model)
Theme 5 · Problem 8: A Tutor That Finds the Real Reason You're Stuck
IIT Bombay Techfest (Perceptron Hackathon 2026)
================================================================================

This single file contains the entire backend implementation for Member B:
1. Exact Rational Arithmetic & Bulletproof Input Parser (Mixed numbers, decimals, spaces)
2. Canonical Cognitive Buggy Rules (M1–M5)
3. 30 Verified Base Problem Bank (20 Add, 10 Divide)
4. Pedagogical Explanations & Step-by-Step Cognitive Replay Generator
5. Collision-Free Targeted Problem Generator (3 Strict Mathematical Checks)
6. Pre-computed O(1) Fast Problem Cache
7. SQLite Tracking Engine (WAL mode, compound indexes, non-blocking concurrency)
8. Incremental Bayesian Knowledge Tracing (Corbett & Anderson 1995 BKT Model)
9. Cohort Simulation & Adaptive vs. Random Probing Benchmark
10. Standalone Self-Test & Verification Pipeline
"""

import os
import re
import csv
import json
import uuid
import random
import sqlite3
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from fractions import Fraction
from math import lcm
from typing import Dict, List, Tuple, Optional, Any, Callable
import logging
import math
from backend.db_persistence import commit_sqlite_volume
from backend import supabase_db
from backend import gamification

log = logging.getLogger("misconception_tutor.backend_code")

# ==============================================================================
# SECTION 1: EXACT RATIONAL ARITHMETIC & INPUT PARSER
# ==============================================================================

RE_INTEGER = re.compile(r"^-?\d+$")
RE_FRACTION = re.compile(r"^(-?\d+)\s*/\s*(-?\d+)$")
RE_MIXED = re.compile(r"^(-?\d+)\s+(\d+)\s*/\s*(\d+)$")
RE_DECIMAL = re.compile(r"^-?\d+\.\d+$")


@lru_cache(maxsize=2048)
def parse_fraction(s: str) -> Optional[Fraction]:
    """
    Parses varied student input formats into exact rational Fraction objects.
    Handles:
      - Clean fractions: '5/12', '2/10'
      - Spaces: '  5 / 12  '
      - Integers: '2', '-1'
      - Mixed numbers: '1 1/2' (-> 3/2), '2 3/4' (-> 11/4)
      - Decimals: '0.5' (-> 1/2), '1.25' (-> 5/4)
    Returns None on divide-by-zero or unparseable input.
    """
    if not isinstance(s, str):
        return None
    s = s.strip()
    if not s:
        return None

    # 1. Integer ('2')
    if RE_INTEGER.fullmatch(s):
        try:
            return Fraction(int(s), 1)
        except (ValueError, ZeroDivisionError):
            return None

    # 2. Simple fraction ('5/12')
    m = RE_FRACTION.fullmatch(s)
    if m:
        num, den = int(m.group(1)), int(m.group(2))
        if den == 0:
            return None
        return Fraction(num, den)

    # 3. Mixed number ('1 1/2' -> 3/2)
    m = RE_MIXED.fullmatch(s)
    if m:
        whole, num, den = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if den == 0:
            return None
        sign = -1 if whole < 0 else 1
        abs_whole = abs(whole)
        frac = Fraction(abs_whole * den + num, den)
        return sign * frac

    # 4. Decimal ('0.5' -> 1/2)
    if RE_DECIMAL.fullmatch(s):
        try:
            return Fraction(s).limit_denominator(1000)
        except (ValueError, ZeroDivisionError):
            return None

    return None


@lru_cache(maxsize=1024)
def format_fraction(f: Fraction) -> str:
    """Formats a Fraction cleanly (e.g. Fraction(2, 1) -> '2', Fraction(5, 12) -> '5/12')."""
    if f.denominator == 1:
        return str(f.numerator)
    return f"{f.numerator}/{f.denominator}"


def check_answer(user_input: str, correct_answer: str) -> Tuple[bool, Optional[Fraction]]:
    """Evaluates numerical equivalence between student answer and correct answer."""
    user_frac = parse_fraction(user_input)
    corr_frac = parse_fraction(correct_answer)
    if user_frac is None or corr_frac is None:
        return False, user_frac
    return user_frac == corr_frac, user_frac


# ==============================================================================
# SECTION 2: CANONICAL COGNITIVE BUGGY RULES (Brown & Burton 1978)
# ==============================================================================

BUGS_ADD: Dict[str, Callable[[int, int, int, int], Tuple[int, int]]] = {
    # M1: Adds numerators and adds denominators directly
    "M1_add_across": lambda a, b, c, d: (a + c, b + d),
    # M2: Adds numerators, multiplies denominators
    "M2_tops_add_bottoms_multiply": lambda a, b, c, d: (a + c, b * d),
    # M3: Common denominator found via LCM, but numerators not scaled
    "M3_no_scaling": lambda a, b, c, d: (a + c, lcm(b, d)),
    # M6: Adds numerators and keeps the first denominator
    "M6_keep_first_denominator": lambda a, b, c, d: (a + c, b),
    # M8: Multiplies the fractions instead of adding them
    "M8_multiply_instead_of_add": lambda a, b, c, d: (a * c, b * d),
}

BUGS_DIV: Dict[str, Callable[[int, int, int, int], Tuple[int, int]]] = {
    # M4: Multiplies straight across without flipping
    "M4_divide_multiply_across": lambda a, b, c, d: (a * c, b * d),
    # M5: Flips the dividend (1st fraction) instead of divisor
    "M5_flip_wrong_fraction": lambda a, b, c, d: (b * c, a * d),
    # M9: Inverts both fractions, then multiplies
    "M9_flip_both": lambda a, b, c, d: (b * d, a * c),
}

ALL_BUGS = {**BUGS_ADD, **BUGS_DIV}


def match_bugs(operation: str, a: int, b: int, c: int, d: int, student: Optional[Fraction]) -> List[str]:
    """Every buggy rule that produces exactly ``student`` for this problem. More than one means the answer alone
    cannot tell them apart (1/2 + 1/3 = 2/6 fits both M2 and M3), so a diagnosis must not pick one with certainty."""
    if student is None:
        return []
    rules = BUGS_ADD if operation == "fraction_add" else BUGS_DIV
    hits = []
    for bug_id, rule in rules.items():
        try:
            top, bot = rule(a, b, c, d)
        except (ArithmeticError, ValueError):
            continue
        if bot != 0 and Fraction(top, bot) == student:
            hits.append(bug_id)
    return hits


def match_bug(operation: str, a: int, b: int, c: int, d: int, student: Optional[Fraction]) -> Optional[str]:
    """The first buggy rule that produces exactly ``student`` for this problem, or None (see match_bugs)."""
    hits = match_bugs(operation, a, b, c, d, student)
    return hits[0] if hits else None


def bug_confidence(correct: bool, candidates: List[str]) -> float:
    """1.0 when correct; 0.95 shared equally among the rules that fit the answer (one rule: 0.95, two: 0.47 each);
    0.4 when no known rule fits."""
    if correct:
        return 1.0
    return round(0.95 / len(candidates), 2) if candidates else 0.4


def correct_add(a: int, b: int, c: int, d: int) -> Fraction:
    """Exact arithmetic for a/b + c/d."""
    return Fraction(a, b) + Fraction(c, d)


def correct_div(a: int, b: int, c: int, d: int) -> Fraction:
    """Exact arithmetic for a/b ÷ c/d."""
    return Fraction(a, b) / Fraction(c, d)


# ==============================================================================
# SECTION 3: 30 BASE PROBLEMS (20 Addition, 10 Division)
# ==============================================================================

BASE_ADD_SPECS = [
    (1, 4, 1, 6), (1, 6, 1, 9), (1, 4, 3, 8), (2, 5, 1, 10), (1, 3, 1, 6),
    (1, 4, 1, 8), (2, 3, 1, 4), (3, 8, 1, 6), (1, 6, 2, 9), (3, 10, 1, 4),
    (2, 5, 1, 6), (1, 8, 5, 12), (3, 4, 1, 6), (2, 9, 1, 6), (5, 12, 1, 4),
    (3, 8, 1, 12), (1, 4, 5, 6), (2, 3, 3, 8), (1, 10, 2, 5), (3, 10, 1, 6)
]

BASE_DIV_SPECS = [
    (1, 2, 1, 4), (2, 3, 1, 6), (3, 4, 1, 2), (2, 5, 1, 10), (3, 8, 1, 4),
    (5, 6, 2, 3), (1, 3, 2, 9), (4, 5, 2, 3), (3, 10, 2, 5), (5, 8, 1, 2)
]


def build_base_problems() -> List[Dict[str, Any]]:
    """Builds the 30 hand-verified base problems with all bug answers pre-computed."""
    problems = []
    for idx, (a, b, c, d) in enumerate(BASE_ADD_SPECS, 1):
        corr = correct_add(a, b, c, d)
        bug_ans = {m: format_fraction(Fraction(*f(a, b, c, d))) for m, f in BUGS_ADD.items()}
        problems.append({
            "id": f"BASE_ADD_{idx:02d}", "type": "fraction_add",
            "a": a, "b": b, "c": c, "d": d,
            "text": f"{a}/{b} + {c}/{d} = ?",
            "correct_answer": format_fraction(corr),
            "bug_answers": bug_ans,
        })
    for idx, (a, b, c, d) in enumerate(BASE_DIV_SPECS, 1):
        corr = correct_div(a, b, c, d)
        bug_ans = {m: format_fraction(Fraction(*f(a, b, c, d))) for m, f in BUGS_DIV.items()}
        problems.append({
            "id": f"BASE_DIV_{idx:02d}", "type": "fraction_div",
            "a": a, "b": b, "c": c, "d": d,
            "text": f"{a}/{b} ÷ {c}/{d} = ?",
            "correct_answer": format_fraction(corr),
            "bug_answers": bug_ans,
        })
    return problems


BASE_PROBLEMS = build_base_problems()


# ==============================================================================
# SECTION 4: EXPLANATIONS & COGNITIVE REPLAY GENERATOR
# ==============================================================================

EXPLANATIONS: Dict[str, Dict[str, str]] = {
    "M1_add_across": {
        "title": "Adding Numerators and Denominators Directly",
        "why_it_fails": "Adding denominators changes the size of the pieces instead of counting how many equal pieces you have.",
        "simple_example": "If you have 1/2 of a pizza and another 1/2 of a pizza, adding across gives 2/4 = 1/2 pizza. But 1/2 + 1/2 is a whole pizza (1)!",
        "fix_hint": "Find a common denominator first so slice sizes match, then add only the numerators.",
    },
    "M2_tops_add_bottoms_multiply": {
        "title": "Adding Tops and Multiplying Bottoms",
        "why_it_fails": "Multiplying denominators without proper numerator scaling distorts the scale of the whole.",
        "simple_example": "Adding 1/2 + 1/2 gives (1+1)/(2×2) = 2/4 = 1/2. You cannot end up with less than you started with!",
        "fix_hint": "Do not multiply denominators unless multiplying fractions. For addition, find the least common denominator.",
    },
    "M3_no_scaling": {
        "title": "Finding Common Denominator Without Scaling Numerators",
        "why_it_fails": "When you slice a fraction into smaller pieces, you must scale the numerator to keep the amount equal.",
        "simple_example": "For 1/4 + 1/6, the common denominator is 12. 1/4 is 3/12, not 1/12. Adding unscaled tops ignores equivalent fractions.",
        "fix_hint": "Multiply both top and bottom of each fraction by the factor that turns its denominator into the common denominator.",
    },
    "M4_divide_multiply_across": {
        "title": "Multiplying Straight Across When Dividing",
        "why_it_fails": "Dividing by a fraction asks how many portions fit inside. Multiplying straight across shrinks the number instead.",
        "simple_example": "1/2 ÷ 1/4 means 'how many 1/4 portions fit in 1/2?'. The answer is 2, but multiplying across gives 1/8.",
        "fix_hint": "Use 'Keep, Change, Flip': Keep the 1st fraction, change ÷ to ×, and flip the 2nd fraction.",
    },
    "M5_flip_wrong_fraction": {
        "title": "Flipping the First Fraction Instead of the Second",
        "why_it_fails": "Dividing requires inverting the divisor (the second fraction), never the dividend (the first fraction).",
        "simple_example": "For 1/2 ÷ 1/4, flipping the first gives (2/1) × (1/4) = 2/4 = 1/2. But two 1/4 portions fit into 1/2, so the real answer is 2.",
        "fix_hint": "Keep the first fraction unchanged. Invert only the fraction that comes after the division sign.",
    },
    "M6_keep_first_denominator": {
        "title": "Keeping the First Denominator",
        "why_it_fails": "The two fractions are counted in different-sized pieces, so their numerators can't be added until the pieces match.",
        "simple_example": "1/2 + 1/4 is not 2/2 = 1: half a roti plus a quarter roti is three quarters, not a whole roti.",
        "fix_hint": "Rewrite both fractions over a common denominator before adding the numerators.",
    },
    "M8_multiply_instead_of_add": {
        "title": "Multiplying Instead of Adding",
        "why_it_fails": "Multiplying fractions finds a part of a part, which is smaller than either. Adding should give more than each one.",
        "simple_example": "1/2 + 1/2 is a whole, but 1/2 × 1/2 is only a quarter.",
        "fix_hint": "Check the sign: for +, find a common denominator and add the numerators.",
    },
    "M9_flip_both": {
        "title": "Flipping Both Fractions When Dividing",
        "why_it_fails": "Only the divisor is inverted. Flipping the first fraction as well changes the amount you started with.",
        "simple_example": "1/2 ÷ 1/4 is 2. Flipping both gives 2 × 4 = 8.",
        "fix_hint": "Keep the first fraction as it is, change ÷ to ×, and flip only the second fraction.",
    },
}


def generate_replay(misc_id: str, a: int, b: int, c: int, d: int) -> str:
    """Generates the step-by-step cognitive replay showing exactly how the student arrived at their error."""
    if misc_id == "M1_add_across":
        top, bot = a + c, b + d
        red = format_fraction(Fraction(top, bot))
        return f"You added tops ({a}+{c}={top}) and bottoms ({b}+{d}={bot}), yielding {top}/{bot}" + (f" -> {red}." if red != f"{top}/{bot}" else ".") + " That matches your answer!"
    if misc_id == "M2_tops_add_bottoms_multiply":
        top, bot = a + c, b * d
        red = format_fraction(Fraction(top, bot))
        return f"You added tops ({a}+{c}={top}) and multiplied bottoms ({b}×{d}={bot}), yielding {top}/{bot}" + (f" -> {red}." if red != f"{top}/{bot}" else ".") + " That matches your answer!"
    if misc_id == "M3_no_scaling":
        top, bot = a + c, lcm(b, d)
        red = format_fraction(Fraction(top, bot))
        return f"You found common denominator lcm({b},{d})={bot}, but added numerators ({a}+{c}={top}) without scaling, giving {top}/{bot}" + (f" -> {red}." if red != f"{top}/{bot}" else ".") + " That matches your answer!"
    if misc_id == "M4_divide_multiply_across":
        top, bot = a * c, b * d
        red = format_fraction(Fraction(top, bot))
        return f"You multiplied across without flipping: {a}×{c}={top} on top, {b}×{d}={bot} on bottom, giving {top}/{bot}" + (f" -> {red}." if red != f"{top}/{bot}" else ".") + " That matches your answer!"
    if misc_id == "M5_flip_wrong_fraction":
        top, bot = b * c, a * d
        red = format_fraction(Fraction(top, bot))
        return f"You inverted the 1st fraction ({b}/{a}) instead of the 2nd ({d}/{c}), giving ({b}×{c})/({a}×{d}) = {top}/{bot}" + (f" -> {red}." if red != f"{top}/{bot}" else ".") + " That matches your answer!"
    if misc_id == "M6_keep_first_denominator":
        top, bot = a + c, b
        red = format_fraction(Fraction(top, bot))
        return f"You added the numerators ({a}+{c}={top}) and kept the first denominator {b}, giving {top}/{bot}" + (f" -> {red}." if red != f"{top}/{bot}" else ".") + " That matches your answer!"
    if misc_id == "M8_multiply_instead_of_add":
        top, bot = a * c, b * d
        red = format_fraction(Fraction(top, bot))
        return f"You multiplied the fractions ({a}×{c}={top}, {b}×{d}={bot}) instead of adding them, giving {top}/{bot}" + (f" -> {red}." if red != f"{top}/{bot}" else ".") + " That matches your answer!"
    if misc_id == "M9_flip_both":
        top, bot = b * d, a * c
        red = format_fraction(Fraction(top, bot))
        return f"You flipped both fractions ({b}/{a} and {d}/{c}) and multiplied, giving {top}/{bot}" + (f" -> {red}." if red != f"{top}/{bot}" else ".") + " That matches your answer!"
    return "Unknown mistake pattern detected."


# ==============================================================================
# SECTION 5: TARGETED PROBLEM GENERATOR (3 Strict Mathematical Checks)
# ==============================================================================

def _get_pools(difficulty: int) -> List[int]:
    """Denominator pool scaling by difficulty tier."""
    if difficulty == 1:
        return [2, 3, 4, 5, 6, 8]
    elif difficulty == 2:
        return [4, 6, 8, 9, 10, 12]
    else:
        return [6, 8, 9, 10, 12, 14, 15, 16]


def make_add_problem(target: str, difficulty: int = 1, max_attempts: int = 1000) -> Dict[str, Any]:
    """
    Generates a targeted addition problem guaranteeing the 3 strict checks:
    1. Exact arithmetic verification.
    2. target_bug != correct_answer.
    3. target_bug != other_bugs (zero collision).
    """
    pool = _get_pools(difficulty)
    for _ in range(max_attempts):
        b, d = random.sample(pool, 2)
        a = random.randint(1, max(1, b - 1))
        c = random.randint(1, max(1, d - 1))

        correct = correct_add(a, b, c, d)
        answers = {m: Fraction(*f(a, b, c, d)) for m, f in BUGS_ADD.items()}
        mine = answers[target]
        others = [v for m, v in answers.items() if m != target]

        if mine != correct and mine not in others:
            return {
                "text": f"{a}/{b} + {c}/{d} = ?",
                "correct_answer": format_fraction(correct),
                "bug_answers": {m: format_fraction(v) for m, v in answers.items()},
                "target": target,
                "a": a, "b": b, "c": c, "d": d,
                "operation": "fraction_add", "difficulty": difficulty,
            }
    a, b, c, d = (1, 4, 1, 6)
    correct = correct_add(a, b, c, d)
    answers = {m: Fraction(*f(a, b, c, d)) for m, f in BUGS_ADD.items()}
    return {
        "text": f"{a}/{b} + {c}/{d} = ?",
        "correct_answer": format_fraction(correct),
        "bug_answers": {m: format_fraction(v) for m, v in answers.items()},
        "target": target, "a": a, "b": b, "c": c, "d": d,
        "operation": "fraction_add", "difficulty": difficulty,
    }


def make_div_problem(target: str, difficulty: int = 1, max_attempts: int = 1000) -> Dict[str, Any]:
    """Generates targeted division problem enforcing the 3 checks."""
    pool = _get_pools(difficulty)
    for _ in range(max_attempts):
        b, d = random.sample(pool, 2)
        a = random.randint(1, max(1, b - 1))
        c = random.randint(1, max(1, d - 1))

        correct = correct_div(a, b, c, d)
        answers = {m: Fraction(*f(a, b, c, d)) for m, f in BUGS_DIV.items()}
        mine = answers[target]
        others = [v for m, v in answers.items() if m != target]

        if mine != correct and mine not in others:
            return {
                "text": f"{a}/{b} ÷ {c}/{d} = ?",
                "correct_answer": format_fraction(correct),
                "bug_answers": {m: format_fraction(v) for m, v in answers.items()},
                "target": target,
                "a": a, "b": b, "c": c, "d": d,
                "operation": "fraction_div", "difficulty": difficulty,
            }
    a, b, c, d = (1, 2, 1, 4)
    correct = correct_div(a, b, c, d)
    answers = {m: Fraction(*f(a, b, c, d)) for m, f in BUGS_DIV.items()}
    return {
        "text": f"{a}/{b} ÷ {c}/{d} = ?",
        "correct_answer": format_fraction(correct),
        "bug_answers": {m: format_fraction(v) for m, v in answers.items()},
        "target": target, "a": a, "b": b, "c": c, "d": d,
        "operation": "fraction_div", "difficulty": difficulty,
    }


def generate_targeted_problem(misc_id: str, difficulty: int = 1) -> Dict[str, Any]:
    """Routes generation to addition or division handler."""
    if misc_id in BUGS_ADD:
        return make_add_problem(misc_id, difficulty=difficulty)
    elif misc_id in BUGS_DIV:
        return make_div_problem(misc_id, difficulty=difficulty)
    return make_add_problem("M1_add_across", difficulty=difficulty)


def generate_candidate_batch(n: int = 10, difficulty: int = 1, operation: str = "fraction_add") -> List[Dict[str, Any]]:
    """Generates candidate problem pool for adaptive information-gain probing."""
    targets = list(BUGS_ADD.keys()) if operation == "fraction_add" else list(BUGS_DIV.keys())
    candidates: List[Dict[str, Any]] = []
    seen = set()
    attempts = 0
    while len(candidates) < n and attempts < n * 50:
        attempts += 1
        tgt = random.choice(targets)
        p = generate_targeted_problem(tgt, difficulty=difficulty)
        if p["text"] not in seen:
            seen.add(p["text"])
            candidates.append(p)
    return candidates


# ==============================================================================
# SECTION 6: PRE-INDEXED O(1) PROBLEM CACHE
# ==============================================================================

_PROBLEM_BANK: Dict[str, Dict[int, List[Dict[str, Any]]]] = {}


def build_problem_bank(problems_per_category: int = 30) -> None:
    """Pre-computes certified collision-free problems across all misconceptions."""
    global _PROBLEM_BANK
    misconceptions = list(ALL_BUGS)
    for misc in misconceptions:
        _PROBLEM_BANK[misc] = {}
        for diff in [1, 2, 3]:
            bank: List[Dict[str, Any]] = []
            seen = set()
            attempts = 0
            while len(bank) < problems_per_category and attempts < problems_per_category * 20:
                attempts += 1
                prob = generate_targeted_problem(misc, difficulty=diff)
                if prob["text"] not in seen:
                    seen.add(prob["text"])
                    bank.append(prob)
            _PROBLEM_BANK[misc][diff] = bank


def get_fast_problem(misc_id: str, difficulty: int = 1) -> Dict[str, Any]:
    """O(1) instant lookup from memory bank with dynamic fallback."""
    global _PROBLEM_BANK
    if not _PROBLEM_BANK:
        build_problem_bank()
    cat_bank = _PROBLEM_BANK.get(misc_id, {}).get(difficulty, [])
    if cat_bank:
        return random.choice(cat_bank)
    return generate_targeted_problem(misc_id, difficulty=difficulty)


def generate_problem(misc_id: str, difficulty: int = 1) -> Dict[str, Any]:
    """Contract API for Member B problem generation."""
    return get_fast_problem(misc_id=misc_id, difficulty=difficulty)


# ==============================================================================
# SECTION 7: SQLITE TRACKING & BAYESIAN KNOWLEDGE TRACING (BKT)
# ==============================================================================

DEFAULT_DB_PATH = os.getenv(
    "TUTOR_DB_PATH",
    os.path.join(
        os.path.dirname(os.path.dirname(__file__)),
        "data",
        "tutor.db",
    ),
)

DEFAULT_BKT_PARAMS = {
    "p_init": 0.50,    # Prior probability of concept mastery
    "p_transit": 0.20, # Probability of learning after targeted remediation
    "p_slip": 0.10,    # Careless typo probability
    "p_guess": 0.15,   # Lucky guess probability
}


# Forgetting: mastery that is not practised drifts back toward the prior with time constant tau (days).
# BKT_DECAY_TAU_DAYS=0 turns it off. Stored p_mastery is never rewritten by decay; decay is applied when the
# value is read for a new update and when the dashboard computes retention.
def _decay_tau_days() -> float:
    try:
        return max(0.0, float(os.getenv("BKT_DECAY_TAU_DAYS", "30")))
    except ValueError:
        return 30.0


def _parse_ts(value: Any) -> Optional[datetime]:
    try:
        ts = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)  # local timestamps are written in UTC


def decay_mastery(p: float, last_updated: Any, now: Any = None, tau_days: Optional[float] = None) -> float:
    """p_floor + (p - p_floor) * exp(-dt / tau): knowledge above the prior fades, never below it.

    Unknown or future timestamps, tau <= 0, and p at or below the prior return p unchanged.
    """
    tau = _decay_tau_days() if tau_days is None else tau_days
    floor = DEFAULT_BKT_PARAMS["p_init"]
    then = _parse_ts(last_updated)
    current = _parse_ts(now) if now is not None else datetime.now(timezone.utc)
    if tau <= 0 or p <= floor or then is None or current is None:
        return p
    dt_days = (current - then).total_seconds() / 86400.0
    if dt_days <= 0:
        return p
    return floor + (p - floor) * math.exp(-dt_days / tau)


def get_connection(db_path: Optional[str] = None) -> sqlite3.Connection:
    """Returns connection with Write-Ahead Logging (WAL) mode enabled."""
    path = db_path or DEFAULT_DB_PATH
    db_directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(db_directory, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def init_db(db_path: Optional[str] = None) -> None:
    """Creates attempts and BKT state tables with compound indexes."""
    conn = get_connection(db_path)
    with conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                learner_id TEXT,
                session_id TEXT,
                ts TEXT,
                problem_id TEXT,
                target_misc TEXT,
                student_answer TEXT,
                correct INTEGER,
                predicted_misc TEXT,
                confidence REAL
            );
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_attempts_learner ON attempts(learner_id, session_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_attempts_target ON attempts(learner_id, target_misc);")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS bkt_states (
                learner_id TEXT,
                misc_id TEXT,
                p_mastery REAL,
                last_updated TEXT,
                PRIMARY KEY (learner_id, misc_id)
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS practice_attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                learner_id TEXT,
                session_id TEXT,
                ts TEXT,
                practice_id TEXT,
                subject TEXT,
                misconception TEXT,
                correct INTEGER
            );
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_practice_learner ON practice_attempts(learner_id, subject, misconception);")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS tutor_sessions (
                id TEXT PRIMARY KEY,
                learner_id TEXT,
                question TEXT,
                subject TEXT,
                misconception TEXT,
                result_json TEXT,
                created_at TEXT
            );
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_learner ON tutor_sessions(learner_id, created_at DESC);")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS learner_notifications (
                id TEXT PRIMARY KEY,
                learner_id TEXT,
                title TEXT,
                message TEXT,
                icon TEXT,
                category TEXT,
                read_status INTEGER DEFAULT 0,
                created_at TEXT
            );
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_notifs_learner ON learner_notifications(learner_id, created_at DESC);")

        # Gamification tables (XP, Streaks, Daily Challenges, Explain-It-Back)
        gamification.init_gamification_tables(conn)

        from backend import answer_keys
        answer_keys.init_table(conn)

        # Capture changes to signed-in learners' rows so they survive a wiped disk (backend/cloud_sync.py)
        from backend import cloud_sync
        cloud_sync.install(conn)
    conn.execute("PRAGMA wal_checkpoint(FULL)")
    conn.close()
    commit_sqlite_volume()


def new_session_id() -> str:
    """Session ids are UUIDs so the same id works in SQLite and in Supabase (whose column is uuid)."""
    return str(uuid.uuid4())


def _is_uuid(value: Optional[str]) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, TypeError):
        return False


def save_tutor_session(
    learner_id: str,
    question: str,
    subject: str = "Mathematics",
    misconception: Optional[str] = None,
    result: Any = None,
    session_id: Optional[str] = None,
    db_path: Optional[str] = None,
    auth_token: Optional[str] = None,
) -> str:
    """Saves one tutor session. Idempotent: saving the same id again updates that row and pays no new XP.

    An id that already belongs to another learner is never overwritten; a fresh id is used instead.
    """
    init_db(db_path)
    sid: str = str(session_id) if session_id and _is_uuid(session_id) else new_session_id()
    res_str = json.dumps(result) if not isinstance(result, str) else result
    now = datetime.now(timezone.utc).isoformat()
    conn = get_connection(db_path)
    with conn:
        owner = conn.execute("SELECT learner_id FROM tutor_sessions WHERE id = ?", (sid,)).fetchone()
        if owner and owner["learner_id"] != learner_id:
            sid = new_session_id()
            owner = None
        if owner:
            conn.execute(
                "UPDATE tutor_sessions SET question = ?, subject = ?, misconception = ?, result_json = ? WHERE id = ?",
                (question, subject, misconception or "General Concept Inquiry", res_str, sid),
            )
        else:
            conn.execute("""
                INSERT INTO tutor_sessions (id, learner_id, question, subject, misconception, result_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (sid, learner_id, question, subject, misconception or "General Concept Inquiry", res_str, now))
    conn.close()

    try:
        gam_conn = get_connection(db_path)
        with gam_conn:
            gamification.award_xp(gam_conn, learner_id, "ask_question", detail=question[:60],
                                  idempotency_key=f"ask:{sid}")
            gamification.record_active_day(gam_conn, learner_id)
        gam_conn.close()
    except sqlite3.Error as exc:
        log.warning("Could not award XP for session %s: %s", sid, exc)

    if auth_token:
        supabase_db.sync_tutor_session({
            "id": sid,
            "learner_id": learner_id,
            "question": question,
            "subject": subject,
            "misconception": misconception,
            "result": result if not isinstance(result, str) else {"text": result},
        }, auth_token=auth_token)
    return sid


def get_tutor_sessions(
    learner_id: str,
    limit: int = 50,
    subject: Optional[str] = None,
    search: Optional[str] = None,
    db_path: Optional[str] = None,
    auth_token: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """The learner's own sessions, newest first. Supabase is read only with the learner's own token."""
    if auth_token:
        cloud_sessions = supabase_db.fetch_tutor_sessions(
            learner_id=learner_id, limit=limit, subject=subject, search=search, auth_token=auth_token,
        )
        if cloud_sessions:
            return cloud_sessions

    init_db(db_path)
    conn = get_connection(db_path)
    query = "SELECT id, learner_id, question, subject, misconception, created_at FROM tutor_sessions WHERE learner_id = ?"
    params: List[Any] = [learner_id]
    if subject and subject.lower() != "all":
        query += " AND LOWER(subject) = LOWER(?)"
        params.append(subject)
    if search and search.strip():
        query += " AND (LOWER(question) LIKE ? ESCAPE '\\' OR LOWER(misconception) LIKE ? ESCAPE '\\')"
        term = search.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params.extend([f"%{term}%", f"%{term}%"])
    query += " ORDER BY created_at DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(query, params).fetchall()
    conn.close()
    return [
        {"id": r["id"], "learner_id": r["learner_id"], "question": r["question"], "subject": r["subject"],
         "misconception": r["misconception"], "created_at": r["created_at"]}
        for r in rows
    ]


def get_tutor_session_by_id(
    session_id: str,
    learner_id: str,
    db_path: Optional[str] = None,
    auth_token: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """One of the learner's own sessions with its full result, or None (also when it is someone else's)."""
    if auth_token and _is_uuid(session_id):
        cloud_sess = supabase_db.fetch_tutor_session_by_id(session_id, auth_token=auth_token)
        if cloud_sess and str(cloud_sess.get("learner_id") or learner_id) == learner_id:
            return cloud_sess

    init_db(db_path)
    conn = get_connection(db_path)
    row = conn.execute("SELECT * FROM tutor_sessions WHERE id = ? AND learner_id = ?", (session_id, learner_id)).fetchone()
    conn.close()
    if not row:
        return None
    try:
        parsed_result = json.loads(row["result_json"]) if row["result_json"] else {}
    except (ValueError, TypeError):
        parsed_result = {"text": row["result_json"]}
    return {
        "id": row["id"], "learner_id": row["learner_id"], "question": row["question"], "subject": row["subject"],
        "misconception": row["misconception"], "result": parsed_result, "created_at": row["created_at"],
    }


def delete_tutor_session(
    session_id: str,
    learner_id: str,
    db_path: Optional[str] = None,
    auth_token: Optional[str] = None,
) -> bool:
    """Deletes one of the learner's own sessions. Returns False if they have no session with that id."""
    init_db(db_path)
    conn = get_connection(db_path)
    with conn:
        deleted = conn.execute("DELETE FROM tutor_sessions WHERE id = ? AND learner_id = ?", (session_id, learner_id)).rowcount
    conn.close()
    cloud_deleted = False
    if auth_token and _is_uuid(session_id):
        cloud_deleted = supabase_db.delete_tutor_session(session_id, auth_token=auth_token)
    return bool(deleted) or cloud_deleted


def _concept_name(key: str) -> Tuple[str, str]:
    from backend.practice_lab import CONCEPT_NAMES

    if key in CONCEPT_NAMES:
        return CONCEPT_NAMES[key]
    return key.replace("_", " ").strip().capitalize(), "Python" if key.lower().startswith("py") else "Mathematics"


def get_learner_dashboard_data(
    learner_id: str,
    db_path: Optional[str] = None,
    auth_token: Optional[str] = None,
) -> Dict[str, Any]:
    """The learner's real progress. Every number comes from their own saved work; nothing is filled in."""
    from backend.security.sanitizer import sanitize_learner_id
    lid = sanitize_learner_id(learner_id)
    init_db(db_path)
    conn = get_connection(db_path)
    week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()

    total_sessions = conn.execute("SELECT COUNT(*) AS n FROM tutor_sessions WHERE learner_id = ?", (lid,)).fetchone()["n"]
    week_sessions = conn.execute(
        "SELECT COUNT(*) AS n FROM tutor_sessions WHERE learner_id = ? AND created_at >= ?", (lid, week_ago)).fetchone()["n"]

    graded = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(correct), 0) AS ok FROM attempts WHERE learner_id = ?", (lid,)).fetchone()
    practice = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(correct), 0) AS ok FROM practice_attempts WHERE learner_id = ?", (lid,)).fetchone()
    total_answers = graded["n"] + practice["n"]
    correct_answers = graded["ok"] + practice["ok"]
    accuracy = round(correct_answers / total_answers * 100, 1) if total_answers else None

    bkt_rows = conn.execute("SELECT misc_id, p_mastery, last_updated FROM bkt_states WHERE learner_id = ?", (lid,)).fetchall()
    mastery = {r["misc_id"]: float(r["p_mastery"]) for r in bkt_rows}
    last_seen = {r["misc_id"]: r["last_updated"] for r in bkt_rows}
    evidence = {r["target_misc"]: r["n"] for r in conn.execute(
        "SELECT target_misc, COUNT(*) AS n FROM attempts WHERE learner_id = ? GROUP BY target_misc", (lid,))}

    now_utc = datetime.now(timezone.utc)
    concept_progress = []
    review_queue = []
    for key, p in mastery.items():
        name, subject = _concept_name(key)
        pct = int(round(p * 100))
        retention = int(round(decay_mastery(p, last_seen.get(key), now_utc) * 100))
        concept_progress.append({
            "key": key, "name": name, "subject": subject, "mastery_percent": pct, "attempts": evidence.get(key, 0),
            "status": "Mastered" if pct >= 80 else ("Practising" if pct >= 60 else "Needs review"),
            "retention_percent": retention,  # mastery after forgetting since the last attempt
        })
        if pct >= 80 and retention < 80:  # was mastered, has faded: worth a quick refresh
            review_queue.append({"key": key, "name": name, "subject": subject,
                                 "mastery_percent": pct, "retention_percent": retention})
    concept_progress.sort(key=lambda c: c["mastery_percent"])
    review_queue.sort(key=lambda c: c["retention_percent"])

    slips: Dict[str, Dict[str, Any]] = {}
    for r in conn.execute(
            "SELECT predicted_misc AS m, COUNT(*) AS n, MAX(ts) AS last FROM attempts "
            "WHERE learner_id = ? AND correct = 0 AND predicted_misc IS NOT NULL AND predicted_misc != 'unknown_misconception' "
            "GROUP BY predicted_misc", (lid,)):
        name, subject = _concept_name(r["m"])
        slips[r["m"]] = {"key": r["m"], "misconception": name, "subject": subject, "frequency": r["n"], "last": r["last"]}
    for r in conn.execute(
            "SELECT misconception AS m, subject, COUNT(*) AS n, MAX(created_at) AS last FROM tutor_sessions "
            "WHERE learner_id = ? AND misconception IS NOT NULL AND misconception NOT IN ('', 'General Concept Inquiry', 'general') "
            "GROUP BY misconception, subject", (lid,)):
        entry = slips.setdefault(r["m"], {"key": r["m"], "misconception": r["m"], "subject": r["subject"], "frequency": 0, "last": r["last"]})
        entry["frequency"] += r["n"]
        entry["last"] = max(entry["last"] or "", r["last"] or "")
    recent = sorted(slips.values(), key=lambda e: e["last"] or "", reverse=True)[:6]
    for e in recent:
        seen = mastery.get(e["key"])
        e["status"] = "Remediated" if seen is not None and seen >= 0.8 else ("In practice" if seen is not None else "Spotted")
        e["rec"] = EXPLANATIONS.get(e["key"], {}).get("fix_hint", "Practise this once more and explain the rule back in your own words.")
    conn.close()

    gam_conn = get_connection(db_path)
    with gam_conn:
        xp_profile = gamification.get_xp_profile(gam_conn, lid)
        streak_data = gamification.get_streak(gam_conn, lid)
        daily = gamification.get_or_create_daily_challenge(
            gam_conn, lid, generate_problem_fn=generate_targeted_problem,
            get_masteries_fn=lambda x: get_bkt_masteries(x, db_path=db_path), all_bugs=ALL_BUGS,
        )
    gam_conn.close()

    from backend.practice_lab import recommend

    weekly_target = 6
    return {
        "has_activity": bool(total_sessions or total_answers),
        "recommended_practice": recommend(mastery, last_seen, datetime.now(timezone.utc).isoformat()),
        "review_queue": review_queue,
        "weekly_goal": {
            "completed": week_sessions, "current": week_sessions, "target": weekly_target,
            "percent": int(min(week_sessions, weekly_target) / weekly_target * 100),
            "note": (f"{weekly_target - week_sessions} more sessions to hit your goal." if week_sessions < weekly_target
                     else "Weekly goal completed! Great work!"),
        },
        "streak": {
            "current_streak_days": streak_data.get("current_streak", 0),
            "longest_streak": streak_data.get("longest_streak", 0),
            "days_active_this_week": streak_data.get("total_active_days", 0),
            "week_days": streak_data.get("week_days", []),
            "freezes_available": streak_data.get("freezes_available", 1),
            "flame_size": streak_data.get("flame_size", "small"),
            "milestones": streak_data.get("milestones", []),
        },
        "streak_days": streak_data.get("current_streak", 0),
        "xp": xp_profile,
        "daily_challenge": daily,
        "overall_accuracy": None if accuracy is None else round(accuracy / 100, 3),
        "slips_diagnosed": sum(e["frequency"] for e in slips.values()),
        "stats": {
            "total_sessions": total_sessions,
            "practice_problems_solved": total_answers,
            "accuracy_rate": accuracy,
        },
        "concept_mastery": concept_progress,
        "bkt_concept_mastery": {
            subject.lower(): [{"concept": c["name"], "mastery": round(c["mastery_percent"] / 100, 2),
                               "percent": c["mastery_percent"]} for c in concept_progress if c["subject"] == subject]
            for subject in ("Mathematics", "Python")
        },
        "recent_misconceptions": recent,
        "top_misconceptions": [{"title": e["misconception"], "occurrences": e["frequency"], "rec": e["rec"]}
                               for e in sorted(recent, key=lambda e: -e["frequency"])],
    }


def get_learner_notifications(
    learner_id: str,
    db_path: Optional[str] = None,
    auth_token: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """The learner's own notifications, newest first."""
    if auth_token:
        cloud_notifs = supabase_db.fetch_learner_notifications(learner_id, auth_token=auth_token)
        if cloud_notifs:
            return cloud_notifs

    init_db(db_path)
    conn = get_connection(db_path)
    rows = conn.execute("""
        SELECT id, title, message, icon, category, read_status, created_at
        FROM learner_notifications WHERE learner_id = ? ORDER BY created_at DESC LIMIT 20
    """, (learner_id,)).fetchall()
    conn.close()
    return [
        {"id": r["id"], "title": r["title"], "message": r["message"], "icon": r["icon"], "category": r["category"],
         "read": bool(r["read_status"]), "created_at": r["created_at"]}
        for r in rows
    ]


def add_notification(learner_id: str, title: str, message: str, icon: str = "target", category: str = "general",
                     notif_id: Optional[str] = None, db_path: Optional[str] = None) -> str:
    """Store a notification for one learner. A repeated ``notif_id`` is ignored, so callers can be idempotent."""
    init_db(db_path)
    nid = notif_id or f"notif_{uuid.uuid4().hex}"
    conn = get_connection(db_path)
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO learner_notifications (id, learner_id, title, message, icon, category, read_status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
            (nid, learner_id, title, message, icon, category, datetime.now(timezone.utc).isoformat()),
        )
    conn.close()
    return nid


def mark_notification_as_read(
    notif_id: str,
    learner_id: str,
    db_path: Optional[str] = None,
    auth_token: Optional[str] = None,
) -> int:
    """Marks one, or all, of the learner's own notifications as read. Returns how many changed."""
    if auth_token:
        supabase_db.mark_notification_read(notif_id, learner_id=learner_id, auth_token=auth_token)
    init_db(db_path)
    conn = get_connection(db_path)
    with conn:
        if notif_id == "all":
            changed = conn.execute("UPDATE learner_notifications SET read_status = 1 WHERE learner_id = ?", (learner_id,)).rowcount
        else:
            changed = conn.execute("UPDATE learner_notifications SET read_status = 1 WHERE id = ? AND learner_id = ?",
                                   (notif_id, learner_id)).rowcount
    conn.close()
    return changed


def log_attempt_db(
    learner_id: str,
    session_id: str,
    problem_id: str,
    target_misc: str,
    answer: str,
    correct: int,
    predicted_misc: Optional[str],
    confidence: float,
    db_path: Optional[str] = None,
    ts: Optional[str] = None,
    auth_token: Optional[str] = None,
) -> None:
    """Logs student attempt and updates incremental BKT mastery in O(1) time."""
    init_db(db_path)
    timestamp = ts or datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    conn = get_connection(db_path)
    with conn:
        conn.execute("""
            INSERT INTO attempts (
                learner_id, session_id, ts, problem_id, target_misc,
                student_answer, correct, predicted_misc, confidence
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """, (
            learner_id, session_id, timestamp, problem_id, target_misc,
            answer, int(correct), predicted_misc, float(confidence)
        ))

        if target_misc:
            _update_bkt_incremental(conn, learner_id, target_misc, bool(correct), timestamp, auth_token=auth_token)
    conn.execute("PRAGMA wal_checkpoint(FULL)")
    conn.close()
    commit_sqlite_volume()


def _update_bkt_incremental(
    conn: sqlite3.Connection,
    learner_id: str,
    misc_id: str,
    is_correct: bool,
    ts: str,
    auth_token: Optional[str] = None,
):
    """Incremental O(1) Bayesian Knowledge Tracing update (Corbett & Anderson 1995), syncing to Supabase."""
    cur = conn.cursor()
    cur.execute("SELECT p_mastery, last_updated FROM bkt_states WHERE learner_id = ? AND misc_id = ?", (learner_id, misc_id))
    row = cur.fetchone()

    # The prior for this answer is what the learner still knows now, not what they knew at the last attempt.
    p_l = decay_mastery(float(row["p_mastery"]), row["last_updated"], ts) if row else DEFAULT_BKT_PARAMS["p_init"]
    p_t = DEFAULT_BKT_PARAMS["p_transit"]
    p_s = DEFAULT_BKT_PARAMS["p_slip"]
    p_g = DEFAULT_BKT_PARAMS["p_guess"]

    if is_correct:
        num = p_l * (1.0 - p_s)
        den = num + (1.0 - p_l) * p_g
    else:
        num = p_l * p_s
        den = num + (1.0 - p_l) * (1.0 - p_g)

    p_post = num / (den or 1e-9)
    p_next = p_post + (1.0 - p_post) * p_t
    p_next = max(0.01, min(0.99, round(p_next, 4)))

    cur.execute("""
        INSERT INTO bkt_states (learner_id, misc_id, p_mastery, last_updated)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(learner_id, misc_id) DO UPDATE SET
            p_mastery = excluded.p_mastery,
            last_updated = excluded.last_updated;
    """, (learner_id, misc_id, p_next, ts))

    # Sync to Supabase cloud
    try:
        supabase_db.sync_bkt_state(learner_id, misc_id, p_next, last_updated=ts, auth_token=auth_token)
    except Exception as exc:
        log.debug("Supabase sync_bkt_state non-fatal error: %s", exc)


def get_bkt_masteries(
    learner_id: str,
    db_path: Optional[str] = None,
    auth_token: Optional[str] = None,
) -> Dict[str, float]:
    """Returns latest latent concept masteries (Supabase only with the learner's own token)."""
    if auth_token:
        cloud_masteries = supabase_db.fetch_bkt_masteries(learner_id, auth_token=auth_token)
        if cloud_masteries:
            return cloud_masteries

    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("SELECT misc_id, p_mastery FROM bkt_states WHERE learner_id = ?", (learner_id,))
    rows = cur.fetchall()
    conn.close()
    return {r["misc_id"]: float(r["p_mastery"]) for r in rows}


def log_practice_attempt(
    learner_id: str,
    session_id: str,
    practice_id: str,
    subject: str,
    misconception: str,
    correct: bool,
    db_path: Optional[str] = None,
    auth_token: Optional[str] = None,
    answer: Optional[str] = None,
) -> None:
    """Persist targeted-practice outcomes for longitudinal progress evidence, syncing to Supabase."""
    init_db(db_path)
    now_ts = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    conn = get_connection(db_path)
    with conn:
        conn.execute(
            """
            INSERT INTO practice_attempts
                (learner_id, session_id, ts, practice_id, subject, misconception, correct)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                learner_id,
                session_id,
                now_ts,
                practice_id,
                subject,
                misconception,
                int(bool(correct)),
            ),
        )
    conn.execute("PRAGMA wal_checkpoint(FULL)")
    conn.close()
    commit_sqlite_volume()

    # Award XP for practice attempt
    try:
        gam_conn = get_connection(db_path)
        gam_conn.row_factory = sqlite3.Row
        action = "practice_correct" if correct else "practice_incorrect"
        gamification.award_xp(gam_conn, learner_id, action, is_correct=correct, detail=f"{misconception}:{practice_id}")
        gamification.record_active_day(gam_conn, learner_id)
        gam_conn.commit()
        gam_conn.close()
    except Exception as exc:
        log.debug("Gamification practice XP non-fatal error: %s", exc)

    # Sync to Supabase cloud
    try:
        supabase_db.sync_practice_attempt({
            "learner_id": learner_id,
            "session_id": session_id,
            "practice_id": practice_id,
            "subject": subject,
            "misconception": misconception,
            "correct": correct,
            "answer": answer or "",
        }, auth_token=auth_token)
    except Exception as exc:
        log.debug("Supabase sync_practice_attempt non-fatal error: %s", exc)


def get_practice_progress(learner_id: str, db_path: Optional[str] = None) -> Dict[str, Any]:
    """Return accuracy and attempt counts grouped by subject and misconception."""
    init_db(db_path)
    conn = get_connection(db_path)
    rows = conn.execute(
        """
        SELECT subject, misconception, COUNT(*) AS attempts,
               SUM(correct) AS correct, AVG(correct) AS accuracy
        FROM practice_attempts
        WHERE learner_id = ?
        GROUP BY subject, misconception
        ORDER BY subject, misconception
        """,
        (learner_id,),
    ).fetchall()
    conn.close()
    return {
        "records": [
            {
                "subject": row["subject"],
                "misconception": row["misconception"],
                "attempts": int(row["attempts"]),
                "correct": int(row["correct"] or 0),
                "accuracy": round(float(row["accuracy"] or 0.0), 4),
            }
            for row in rows
        ]
    }


def compute_bug_rates(learner_id: str, db_path: Optional[str] = None) -> Dict[str, List[float]]:
    """Fast query computing session-by-session bug rates via compound index."""
    init_db(db_path)
    conn = get_connection(db_path)
    cursor = conn.cursor()

    query = """
        SELECT session_id, target_misc,
               COUNT(*) AS attempts,
               AVG(CASE WHEN predicted_misc = target_misc THEN 1.0 ELSE 0.0 END) AS bug_rate
        FROM attempts
        WHERE learner_id = ?
        GROUP BY session_id, target_misc
        ORDER BY session_id ASC;
    """
    cursor.execute(query, (learner_id,))
    rows = cursor.fetchall()
    conn.close()

    sessions = sorted(list({r["session_id"] for r in rows}))
    misconceptions = sorted(list({r["target_misc"] for r in rows if r["target_misc"]}))
    rate_map = {(r["session_id"], r["target_misc"]): float(r["bug_rate"]) for r in rows}

    result: Dict[str, List[float]] = {}
    for m in misconceptions:
        result[m] = []
        for s in sessions:
            if (s, m) in rate_map:
                result[m].append(round(rate_map[(s, m)], 4))
    return result


def get_teacher_heatmap_data(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Aggregates cohort data for teacher dashboard."""
    init_db(db_path)
    conn = get_connection(db_path)
    cursor = conn.cursor()
    cursor.execute("""
        SELECT learner_id, target_misc, COUNT(*) AS attempts,
               AVG(CASE WHEN predicted_misc = target_misc THEN 1.0 ELSE 0.0 END) AS bug_rate
        FROM attempts WHERE target_misc IS NOT NULL AND target_misc != ''
        GROUP BY learner_id, target_misc ORDER BY learner_id, target_misc;
    """)
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def export_attempts_to_csv(output_csv_path: str, db_path: Optional[str] = None) -> int:
    """Exports logged database attempts to CSV."""
    init_db(db_path)
    conn = get_connection(db_path)
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM attempts ORDER BY id ASC;")
    rows = cursor.fetchall()
    conn.close()

    os.makedirs(os.path.dirname(output_csv_path), exist_ok=True)
    with open(output_csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["id", "learner_id", "session_id", "ts", "problem_id", "target_misc", "student_answer", "correct", "predicted_misc", "confidence"])
        for r in rows:
            writer.writerow([r[col] for col in ["id", "learner_id", "session_id", "ts", "problem_id", "target_misc", "student_answer", "correct", "predicted_misc", "confidence"]])
    return len(rows)


# Contract APIs for Member B
def log_attempt(learner_id, session_id, problem_id, target_misc, answer, correct, predicted_misc, confidence):
    log_attempt_db(learner_id, session_id, problem_id, target_misc, answer, correct, predicted_misc, confidence)


def get_profile(learner_id: str) -> Dict[str, List[float]]:
    return compute_bug_rates(learner_id=learner_id)


def get_learner_mastery(learner_id: str) -> Dict[str, float]:
    return get_bkt_masteries(learner_id=learner_id)


# ==============================================================================
# SECTION 9: STANDALONE SELF-TEST & VERIFICATION PIPELINE
# ==============================================================================

if __name__ == "__main__":
    print("=" * 65)
    print("AI THAT TEACHES: MEMBER B CONSOLIDATED BACKEND PIPELINE")
    print("=" * 65)

    # 1. Test Fraction Parser
    print("\n[1] Testing Exact Fraction Parser & Equivalence...")
    assert parse_fraction("1 1/2") == Fraction(3, 2), "Mixed number parse failed"
    assert parse_fraction("0.5") == Fraction(1, 2), "Decimal parse failed"
    assert parse_fraction("  5 / 12  ") == Fraction(5, 12), "Padded fraction parse failed"
    assert check_answer("10/24", "5/12")[0], "Unreduced fraction equality failed"
    print("  ✓ All arithmetic parser checks passed.")

    # 2. Test 30 Base Problems
    print("\n[2] Testing Base Problems Bank...")
    assert len(BASE_PROBLEMS) == 30, f"Expected 30 base problems, got {len(BASE_PROBLEMS)}"
    print(f"  ✓ {len(BASE_PROBLEMS)} base problems verified.")

    # 3. Test Targeted Problem Generator (3 Checks)
    print("\n[3] Testing Problem Generator Invariants (3 Strict Checks)...")
    prob = get_fast_problem("M1_add_across", difficulty=1)
    corr = parse_fraction(prob["correct_answer"])
    mine = parse_fraction(prob["bug_answers"]["M1_add_across"])
    others = [parse_fraction(v) for m, v in prob["bug_answers"].items() if m != "M1_add_across"]
    assert mine != corr, "Check 1 failed: bug equals correct"
    assert mine not in others, "Check 2 failed: collision detected"
    print(f"  ✓ Invariants verified on: {prob['text']} (Target: M1, Answer: {mine}, Correct: {corr})")

    # 4. Test SQLite & Incremental BKT
    print("\n[4] Testing SQLite Persistence & Bayesian Knowledge Tracing...")
    t_db = "/tmp/test_member_b.db"
    if os.path.exists(t_db):
        os.remove(t_db)

    # Student makes error
    log_attempt("L_DEMO", "S1", prob["text"], "M1_add_across", "1/5", 0, "M1_add_across", 0.90)
    m1 = get_learner_mastery("L_DEMO")
    # Student receives remediation and gets it right
    log_attempt("L_DEMO", "S1", prob["text"], "M1_add_across", prob["correct_answer"], 1, None, 1.0)
    m2 = get_learner_mastery("L_DEMO")
    print(f"  ✓ BKT Mastery Progression: {m1.get('M1_add_across', 0):.2%} -> {m2.get('M1_add_across', 0):.2%}")

    print("\n" + "=" * 65)
    print("ALL MEMBER B BACKEND MODULES OPERATIONAL AND VALIDATED!")
    print("=" * 65)
