"""RAG for diagnosis: find the named misconceptions that best match a learner's wrong answer.

The Explainer is told "these known misconceptions may match" before it names one, so it picks from a list of
real, named student errors instead of inventing a label. The library is:

  built-in   the app's own fraction bugs (M1-M5) and common Python bugs; always present, in this file
  Eedi       2,587 named maths misconceptions from the Kaggle "Eedi - Mining Misconceptions in Mathematics"
             competition, if downloaded to LLM/data/misconceptions/ (see the README there). Competition data is
             not committed: its terms do not allow redistribution.

Search is BM25 (Okapi BM25, the classic search-engine ranking): a document scores high when it shares the
query's rare words, and long documents get no free advantage. It is plain Python, needs no embedding model or
GPU, and is fast for a few thousand short documents. Eedi entries are made easier to find by adding the topic
names and question text of training questions that show the misconception (document expansion); questions
held out for evaluation are never added (``held_out``).
"""
from __future__ import annotations

import csv
import math
import os
import re
import zlib
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional

LIBRARY_DIR = Path(os.getenv("TUTOR_MISCONCEPTION_DIR", Path(__file__).resolve().parents[1] / "data" / "misconceptions"))

BUILTIN = [
    ("M1_add_across", "Adds the numerators and adds the denominators when adding fractions (1/2 + 1/3 = 2/5)"),
    ("M2_tops_add_bottoms_multiply", "Adds the numerators but multiplies the denominators when adding fractions"),
    ("M3_no_scaling", "Finds a common denominator but does not scale the numerators when adding fractions"),
    ("M4_divide_multiply_across", "Divides fractions by multiplying straight across without flipping the second fraction"),
    ("M5_flip_wrong_fraction", "Flips the first fraction (the dividend) instead of the divisor when dividing fractions"),
    ("PY_off_by_one", "Python loop runs one index past the end: range(len(x) + 1) gives IndexError list index out of range"),
    ("PY_str_int_concat", "Python joins a string and a number with + without str(), TypeError can only concatenate str"),
    ("PY_no_return", "Python function computes a value but never returns it, so it returns None"),
    ("PY_assign_vs_compare", "Python uses = (assignment) instead of == (comparison) in an if condition, SyntaxError"),
    ("PY_indentation", "Python loop or if body is not indented, IndentationError expected an indented block"),
    ("PY_missing_key", "Python reads a dictionary key that does not exist, KeyError; use get() or check in"),
    ("PY_mutable_default", "Python function uses a mutable default argument like bag=[] that keeps values between calls"),
    ("PY_loop_never_ends", "Python while loop variable never changes, so the loop never stops"),
    ("PY_sort_returns_none", "Python list.sort() sorts in place and returns None; sorted() returns a new list"),
    ("PY_string_immutable", "Python strings cannot be changed in place, TypeError str object does not support item assignment"),
    ("PY_integer_division", "Python / gives a float and // gives floor division; mixes them up"),
    ("PY_shadow_builtin", "Python variable named list, str or sum hides the built-in function of the same name"),
]

_WORD = re.compile(r"[a-z]+|\d+(?:\.\d+)?|[+\-*/=^%<>]")
_STOP = set("a the of to and in is it that for on as with by an be this are or at from when not does".split())


def tokens(text: str) -> List[str]:
    text = re.sub(r"\\(frac|times|div|left|right|cdot|quad|text|mathrm)", r" \1 ", (text or "").lower())
    return [t for t in _WORD.findall(text) if t not in _STOP]


class BM25:
    def __init__(self, docs: List[List[str]], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.docs = [Counter(d) for d in docs]
        self.lens = [len(d) for d in docs]
        self.avg = sum(self.lens) / max(len(docs), 1)
        df = Counter(t for d in self.docs for t in d)
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: List[str]) -> List[float]:
        out = []
        for d, length in zip(self.docs, self.lens):
            s = 0.0
            for t in set(query):
                f = d.get(t)
                if f:
                    s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * length / self.avg))
            out.append(s)
        return out


@dataclass
class Match:
    id: str
    name: str
    score: float


def held_out(question_id: str, share: float = 0.2) -> bool:
    """A fixed fifth of Eedi questions, kept out of the library so they can test diagnosis fairly."""
    return zlib.crc32(str(question_id).encode()) % 1000 < share * 1000


class MisconceptionLibrary:
    def __init__(self, entries: List[tuple], expansions: Optional[Dict[str, List[str]]] = None) -> None:
        self.ids = [e[0] for e in entries]
        self.names = [e[1] for e in entries]
        expansions = expansions or {}
        docs = [tokens(name) * 3 + tokens(" ".join(expansions.get(mid, []))) for mid, name in entries]
        self.index = BM25(docs)

    def __len__(self) -> int:
        return len(self.ids)

    def search(self, query: str, k: int = 5) -> List[Match]:
        scores = self.index.scores(tokens(query))
        top = sorted(range(len(scores)), key=lambda i: -scores[i])[:k]
        return [Match(self.ids[i], self.names[i], round(scores[i], 2)) for i in top if scores[i] > 0]


def eedi_question_text(row: Dict[str, str]) -> str:
    return " ".join([row.get("SubjectName", ""), row.get("ConstructName", ""), row.get("QuestionText", "")])


def load_library(directory: Path = LIBRARY_DIR, include_eedi: bool = True) -> MisconceptionLibrary:
    entries: List[tuple] = list(BUILTIN)
    expansions: Dict[str, List[str]] = {}
    mapping, train = directory / "misconception_mapping.csv", directory / "train.csv"
    if include_eedi and mapping.exists():
        with mapping.open(encoding="utf-8") as f:
            entries += [(f"EEDI_{r['MisconceptionId']}", r["MisconceptionName"]) for r in csv.DictReader(f)]
        if train.exists():
            with train.open(encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    if held_out(row["QuestionId"]):
                        continue
                    for c in "ABCD":
                        mid = (row.get(f"Misconception{c}Id") or "").strip()
                        if mid:
                            expansions.setdefault(f"EEDI_{int(float(mid))}", []).append(
                                eedi_question_text(row) + " " + row.get(f"Answer{c}Text", ""))
    return MisconceptionLibrary(entries, expansions)


@lru_cache(maxsize=1)
def library() -> MisconceptionLibrary:
    return load_library()


def rag_enabled() -> bool:
    return os.getenv("TUTOR_RAG", "1").strip().lower() not in {"0", "false", "no", "off"}


def context_block(query: str, k: int = 5) -> str:
    """The text added to the Explainer's prompt ('' when RAG is off or nothing matches)."""
    if not rag_enabled():
        return ""
    matches = library().search(query, k)
    if not matches:
        return ""
    lines = "\n".join(f"- {m.name}" for m in matches)
    return ("Known misconceptions from a library of real student errors that may match (use one only if it "
            f"really fits this learner's work; otherwise name your own):\n{lines}")
