"""Find test cases that also appear, exactly or nearly, in a training file (train/test leakage).

    python LLM/eval/check_overlap.py <train.jsonl> <cases.jsonl> [--threshold 0.8]

Exact-string exclusion (what build_humex_v6.py does) misses near-duplicates: the same question with other
spacing, case or punctuation, or one word changed. This compares the learner text of every case with the
user text of every training row three ways:

  exact      the same text after lower-casing and squashing punctuation and spaces
  near       word-trigram Jaccard similarity at or above --threshold (default 0.8)
  template   the same text once every number is replaced by '#': the same generator family. Not leakage on
             its own (the numbers differ), but a sign that train and test come from the same templates.

Training rows may be chat rows ({"messages": [...]}, {"conversations": [...]}) or flat ({"prompt"/"input"/
"instruction"/"text": ...}). Exit code 1 when any exact or near overlap is found, so it can gate a build.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Dict, Iterable, List, Set, Tuple

_FLAT_KEYS = ("prompt", "input", "instruction", "question", "text", "message")


def normalise(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


def template(text: str) -> str:
    return re.sub(r"\d+", "#", normalise(text))


def trigrams(text: str) -> Set[Tuple[str, ...]]:
    words = normalise(text).split()
    if len(words) < 3:
        return {tuple(words)} if words else set()
    return {tuple(words[i:i + 3]) for i in range(len(words) - 2)}


def jaccard(a: Set, b: Set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def user_texts(row: Dict) -> List[str]:
    """The learner/user side of a training row."""
    for key in ("messages", "conversations"):
        turns = row.get(key)
        if isinstance(turns, list):
            out = []
            for t in turns:
                if not isinstance(t, dict):
                    continue
                role = t.get("role") or t.get("from")
                if role in ("user", "human"):
                    content = t.get("content") if "content" in t else t.get("value")
                    if isinstance(content, str):
                        out.append(content)
            return out
    return [row[k] for k in _FLAT_KEYS if isinstance(row.get(k), str)]


def case_text(case: Dict) -> str:
    return case.get("message") or " ".join(user_texts(case))


def read_jsonl(path: str) -> Iterable[Dict]:
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def find_overlap(train_rows: Iterable[Dict], cases: Iterable[Dict], threshold: float = 0.8) -> Dict[str, List]:
    exact: Dict[str, int] = {}
    templ: Dict[str, int] = {}
    index: Dict[Tuple[str, ...], List[int]] = {}
    grams: List[Set] = []
    for i, row in enumerate(train_rows):
        for text in user_texts(row):
            exact.setdefault(normalise(text), i)
            templ.setdefault(template(text), i)
            g = trigrams(text)
            grams.append((i, g))  # type: ignore[arg-type]
            for t in g:
                index.setdefault(t, []).append(len(grams) - 1)

    found: Dict[str, List] = {"exact": [], "near": [], "template": []}
    for case in cases:
        text, cid = case_text(case), case.get("id", "?")
        if normalise(text) in exact:
            found["exact"].append((cid, exact[normalise(text)], 1.0))
            continue
        g = trigrams(text)
        candidates = {j for t in g for j in index.get(t, [])}
        best = max(((jaccard(g, grams[j][1]), grams[j][0]) for j in candidates), default=(0.0, -1))
        if best[0] >= threshold:
            found["near"].append((cid, best[1], round(best[0], 3)))
        elif template(text) in templ:
            found["template"].append((cid, templ[template(text)], None))
    return found


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("train")
    ap.add_argument("cases")
    ap.add_argument("--threshold", type=float, default=0.8)
    args = ap.parse_args(argv)
    cases = list(read_jsonl(args.cases))
    found = find_overlap(read_jsonl(args.train), cases, args.threshold)
    print(f"{len(cases)} cases checked against {args.train}")
    for kind in ("exact", "near", "template"):
        print(f"  {kind:8} {len(found[kind]):4}")
        for cid, row, score in found[kind][:10]:
            print(f"           {cid} ~ train row {row}" + (f" (similarity {score})" if score is not None else ""))
    leaked = len(found["exact"]) + len(found["near"])
    print("LEAKAGE FOUND" if leaked else "no exact or near overlap")
    return 1 if leaked else 0


if __name__ == "__main__":
    sys.exit(main())
