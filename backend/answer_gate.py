"""Answer gate: the tutor explains first, and the correct answer opens only when the learner types it.

For a maths question with an exactly verified answer, the browser never receives that answer or the worked
solution. The server keeps them in an answer key (``kind="tutor_gate"``); the learner submits what they think
the answer is to ``/api/tutor/attempt``. A wrong answer earns a nudge back to the explanation, then a simpler
explanation, then a smaller step; the solution is released only by a correct answer.

Everything the browser does get (grounding, explanation, review text) is scrubbed of the answer first.
"""

from __future__ import annotations

import re
from math import lcm
from typing import Any, Dict, Optional

GATED_KINDS = {"fraction", "arithmetic", "equation"}
MASK = "▢"
_FRACTION_EXPR = re.compile(r"(\d+)\s*/\s*(\d+)\s*([+\-−])\s*(\d+)\s*/\s*(\d+)")


def secret_for(grounding: Optional[Dict[str, Any]]) -> Optional[str]:
    """The verified answer to hide, or None when this question is not gated.

    Not gated: code questions, questions without an exact answer, and learners who already got it right
    (nothing left to withhold).
    """
    g = grounding or {}
    answer = g.get("verified_answer")
    if not answer or g.get("kind") not in GATED_KINDS or g.get("student_correct") is True:
        return None
    return str(answer)


def _pattern(secret: str) -> "re.Pattern[str]":
    body = r"\s*".join(re.escape(part) for part in secret.split())
    return re.compile(r"(?<![\w/.])" + body + r"(?![\w/]|\.\d)")


def scrub(obj: Any, secret: str) -> Any:
    """Copy of ``obj`` with the secret answer masked in every string."""
    pat = _pattern(secret)

    def walk(x: Any) -> Any:
        if isinstance(x, str):
            return pat.sub(MASK, x)
        if isinstance(x, list):
            return [walk(i) for i in x]
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items()}
        return x

    return walk(obj)


def scrub_grounding(grounding: Dict[str, Any], secret: str) -> Dict[str, Any]:
    out = scrub(grounding, secret)
    out["verified_answer"] = None
    return out


def stub(gate_id: str) -> Dict[str, Any]:
    """What the browser gets in place of the solution."""
    return {"gated": True, "gate_id": gate_id, "kind": "math", "final_answer": None, "steps": "", "text": ""}


def key_payload(grounding: Dict[str, Any], solution: Dict[str, Any]) -> Dict[str, Any]:
    return {"expected": grounding.get("verified_answer"), "answer_kind": grounding.get("kind"),
            "expression": grounding.get("expression") or "", "solution": solution}


def hint(expression: str, wrong_attempts: int) -> str:
    """Nudge for the Nth wrong answer. Never contains the final answer."""
    m = _FRACTION_EXPR.search(expression or "")
    if wrong_attempts <= 1:
        return "Not quite. Look back at \"Why it went wrong\" above, then try again."
    if m:
        a, b, op, c, d = int(m[1]), int(m[2]), m[3], int(m[4]), int(m[5])
        common = lcm(b, d)
        na, nc = a * common // b, c * common // d
        symbol = "+" if op == "+" else "-"
        if wrong_attempts == 2:
            return (f"Let's make it simpler. Pieces can only be combined when they are the same size. The bottoms "
                    f"are {b} and {d}, and both fit into {common}. So {a}/{b} = {na}/{common} and "
                    f"{c}/{d} = {nc}/{common}. Now try again.")
        word = "add" if symbol == "+" else "subtract"
        return (f"Nearly there. You now have {na}/{common} {symbol} {nc}/{common}. Keep the bottom {common} and "
                f"{word} the tops ({na} {symbol} {nc}). Simplify if you can.")
    if wrong_attempts == 2:
        return ("Let's go slower. Write the problem down and do only the first step, then check that step against "
                "the explanation above before moving on.")
    return ("Read \"How to think about it\" once more and redo each step on paper, one line at a time. "
            "Type your answer when you have it.")


def check(expected: str, typed: str, kind: str) -> Optional[bool]:
    """True/False, or None when the typed text can't be read as an answer."""
    from tutor_agents import grounding as gr
    return gr.same_answer(expected, typed, "equation" if kind == "equation" else "")


def gate_result(result: Dict[str, Any], issue_key) -> Dict[str, Any]:
    """Gate a finished tutor result. ``issue_key(payload) -> gate_id`` stores the answer server-side.

    The result carries the agents' output under ``agents`` (grounding, explanation, solution, review) and a
    rendered ``answer`` text; both are scrubbed. Returns the result unchanged when the question isn't gated.
    """
    agents = result.get("agents") if isinstance(result.get("agents"), dict) else {}
    grounding = result.get("grounding") or agents.get("grounding") or {}
    secret = secret_for(grounding)
    solution = result.get("solution") or agents.get("solution") or agents.get("solver")
    if not secret or not isinstance(solution, dict) or solution.get("gated"):
        return result
    gate_id = issue_key(key_payload(grounding, solution))
    keep_top = result.get("practice_set")
    keep_agent = agents.get("practice")
    out = scrub(result, secret)
    if keep_top is not None:
        out["practice_set"] = keep_top  # practice problems are other questions; masking would corrupt them
    if "grounding" in out:
        out["grounding"] = scrub_grounding(grounding, secret)
    for key in ("solution", "solver"):
        if key in out:
            out[key] = stub(gate_id)
    if isinstance(out.get("agents"), dict):
        inner = out["agents"]
        if "grounding" in inner:
            inner["grounding"] = scrub_grounding(grounding, secret)
        for key in ("solution", "solver"):
            if key in inner:
                inner[key] = stub(gate_id)
        if keep_agent is not None:
            inner["practice"] = keep_agent
    return out


def issue_for_learner(learner_id: str):
    from backend import answer_keys, backend_code

    def issue(payload: Dict[str, Any]) -> str:
        conn = backend_code.get_connection()
        try:
            with conn:
                return answer_keys.issue(conn, learner_id, "tutor_gate", payload)
        finally:
            conn.close()

    return issue


class StreamGate:
    """Gating for one streamed answer: scrubs events as they pass and issues the key once."""

    def __init__(self, issue_key) -> None:
        self._issue = issue_key
        self.secret: Optional[str] = None
        self.gate_id: Optional[str] = None
        self._grounding: Dict[str, Any] = {}

    def _issue_once(self, payload: Dict[str, Any]) -> str:
        if self.gate_id is None:
            self.gate_id = self._issue(payload)
        return self.gate_id

    def event(self, event: Dict[str, Any]) -> Dict[str, Any]:
        kind, data = event.get("event"), event.get("data")
        if kind == "grounding" and isinstance(data, dict):
            self.secret = secret_for(data)
            self._grounding = data
            if self.secret:
                return {**event, "data": scrub_grounding(data, self.secret)}
            return event
        if not self.secret or kind != "agent_result" or not isinstance(data, dict):
            return event
        agent = event.get("agent")
        if agent == "solver":
            gate_id = self._issue_once(key_payload(self._grounding, data))
            return {**event, "data": stub(gate_id)}
        if agent == "practice":
            return event
        return {**event, "data": scrub(data, self.secret)}

    def result(self, result: Dict[str, Any]) -> Dict[str, Any]:
        return gate_result(result, self._issue_once)
