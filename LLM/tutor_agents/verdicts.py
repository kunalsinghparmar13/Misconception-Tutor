"""Does a reply tell the learner they are right, or that they are wrong?

The benchmark found both models call correct work wrong (Gemma accepted only 4 of 10 fully correct solutions). The
grounding tools often *know* whether the learner is right (``Grounding.student_correct``), so a reply that contradicts
that fact can be caught exactly, without trusting the model:

    learner right  + reply says "that's wrong"   -> false alarm, block it
    learner wrong  + reply says "that's correct" -> false praise, block it

Questions are ignored ("Is that right?" is not a verdict), and so are general remarks about mistakes
("mistakes are normal").
"""

from __future__ import annotations

import re
from typing import Optional

_SAYS_WRONG = re.compile(
    r"\b(not (quite )?(right|correct)|isn'?t (quite )?(right|correct)|incorrect|that'?s wrong|is wrong|are wrong|"
    r"went wrong|made an? (small )?(mistake|error|slip)|there'?s an? (small )?(mistake|error|slip)|"
    r"not the (right|correct) answer|off by|doesn'?t (quite )?work|does not work|"
    r"गलत|सही नहीं)",
    re.IGNORECASE,
)
_SAYS_RIGHT = re.compile(
    r"(\b(that'?s|it'?s|this is|your answer is|you are|you'?re|you got it|absolutely|exactly) (right|correct|spot on)\b|"
    r"^\s*(yes|correct|right|exactly)[!.,]|\bcorrect!|\bwell done\b(?! for)|\bnailed it\b|\bperfect\b|"
    r"बिल्कुल सही|सही है|सही जवाब)",
    re.IGNORECASE | re.MULTILINE,
)
_GENERAL = re.compile(r"\b(mistakes? (is|are) (normal|common|okay|fine)|common mistake|people often|many learners)\b",
                      re.IGNORECASE)


def _statements(text: str):
    """Sentences that are not questions."""
    for sentence in re.split(r"(?<=[.!?।])\s+|\n+", text or ""):
        s = sentence.strip()
        if s and not s.endswith(("?", "？")) and not _GENERAL.search(s):
            yield s


def says_wrong(text: str) -> Optional[str]:
    for s in _statements(text):
        m = _SAYS_WRONG.search(s)
        if m:
            return m.group(0)
    return None


def says_right(text: str) -> Optional[str]:
    for s in _statements(text):
        m = _SAYS_RIGHT.search(s)
        if m and not _SAYS_WRONG.search(s):      # "not quite right" is not praise
            return m.group(0).strip()
    return None


def contradiction(text: str, student_correct: Optional[bool]) -> str:
    """'' if the reply agrees with the exact check (or there is none); otherwise what it got wrong."""
    if student_correct is True:
        hit = says_wrong(text)
        return f"calls the learner's correct answer wrong ('{hit}')" if hit else ""
    if student_correct is False:
        hit = says_right(text)
        return f"tells the learner a wrong answer is right ('{hit}')" if hit else ""
    return ""
