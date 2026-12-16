"""The four agents. Each one is a prompt + parser around the user's fine-tuned model."""

from __future__ import annotations

import difflib
import re

import os
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional

from . import grounding as gr
from . import verdicts
from . import parsing, prompts, retrieval
from .model_client import ChatResult, ModelClient

EXPLAIN_HEADINGS = {
    "misconception": ["misconception"],
    "what_went_wrong": ["what went wrong", "where it went wrong", "the mistake"],
    "why_mistake": ["why you made this mistake", "why this mistake happens", "why you made that mistake", "why it happens"],
    "correct_thinking": ["how to think about it correctly", "the right way to think", "correct thinking", "how to fix it"],
    "check_yourself": ["check yourself", "try this"],
}
# When the exact tools prove the learner right, the explainer confirms instead (prompts.CONFIRMER).
CONFIRM_HEADINGS = {
    "verdict": ["verdict"],
    "why_it_works": ["why it works", "why this works", "why your method works"],
    "check_yourself": ["check yourself", "try this"],
}


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " ..."


@dataclass
class Explanation:
    text: str
    sections: Dict[str, str]
    misconception: str
    model: str
    seconds: float
    confirmed: bool = False   # the learner was right: this confirms and explains, it names no mistake

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Solution:
    kind: str  # "math" | "code"
    text: str
    final_answer: Optional[str]
    steps: str
    code: Optional[str]
    what_changed: str
    run: Optional[Dict[str, Any]]
    model: str
    seconds: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class PracticeItem:
    id: str
    type: str  # "math" | "code"
    prompt: str
    correct_answer: Optional[str] = None
    code: Optional[str] = None
    correct_code: Optional[str] = None
    expected_output: Optional[str] = None
    explanation: str = ""
    verified: bool = False
    verification: str = "unchecked"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def fast_mode() -> bool:
    """Fast mode (default on) trades some depth for speed on a small free GPU. TUTOR_FAST=0 turns it off."""
    return os.getenv("TUTOR_FAST", "1").strip().lower() not in {"0", "false", "no", "off"}


# Output-token budgets in fast mode. Generation time is roughly proportional to tokens on a free T4.
FAST_TOKENS = {"explainer": 260, "solver": 300, "practice": 420, "reviewer": 120}


def env_flag(name: str) -> Optional[bool]:
    """True/False from an on/off environment variable; None when unset (the model server's default applies)."""
    value = os.getenv(name)
    if value is None or not value.strip():
        return None
    return value.strip().lower() in {"1", "true", "yes", "on"}


def main_thinking_agents() -> set:
    """Agents whose calls to the main tutor model ask it to think first. MAIN_THINKING_AGENTS (comma list) changes
    it; "none" turns it off. Default: the explainer (diagnosis) and the solver (maths answer). Code questions go to
    Humex's solver adapter, which always thinks, so they are not affected."""
    value = os.getenv("MAIN_THINKING_AGENTS", "explainer,solver").strip().lower()
    if value in {"", "none", "off", "0"}:
        return set()
    return {a.strip() for a in value.split(",") if a.strip()}


class Agent:
    name = "agent"
    # Agents that solve or check (solver, reviewer) may ask a Qwen model to think first: LLM_SOLVE_THINKING=1.
    # Gemma ignores it. Off by default: at today's GPU speed it adds many seconds per call.
    solves = False
    max_tokens = 512
    temperature = 0.2

    def __init__(self, client: ModelClient) -> None:
        self.client = client
        if fast_mode() and self.name in FAST_TOKENS:
            self.max_tokens = min(self.max_tokens, FAST_TOKENS[self.name])

    def _ask(self, system: str, user: str, client: Optional[ModelClient] = None) -> ChatResult:
        extra = {}
        thinking = env_flag("LLM_SOLVE_THINKING") if self.solves else None
        # The main tutor (gemma-v2) thinks first for the diagnosis and the maths answer: on the fresh test thinking
        # took it from 43.7% to 59.0% (predict-the-student 29% -> 61%). Chat and practice stay fast.
        main_thinks = client is None and thinking is None and self.name in main_thinking_agents()
        if main_thinks:
            thinking = True
        if thinking is not None:
            extra["thinking"] = thinking
        code_adapter = os.getenv("TUTOR_CODE_ADAPTER", "solver").strip()  # Humex "solver" (v5) writes the code, always thinking
        if client is not None and code_adapter.lower() not in {"", "main", "default"}:
            extra["adapter"] = code_adapter
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        res = (client or self.client).chat(messages, max_tokens=self.max_tokens, temperature=self.temperature, **extra)
        if main_thinks and not (res.text or "").strip():
            # Gemma ran out of thinking room and gave no reply: ask again without thinking rather than show nothing.
            extra["thinking"] = False
            retry = self.client.chat(messages, max_tokens=self.max_tokens, temperature=self.temperature, **extra)
            retry.seconds += res.seconds
            return retry
        return res


# ------------------------------------------------------------------------------ agent 1
class ExplainerAgent(Agent):
    """Why is the learner's answer wrong, and why did they make that mistake?"""

    name = "explainer"
    max_tokens = 520

    def run(self, question: str, grounding: gr.Grounding, feedback: Optional[List[str]] = None) -> Explanation:
        # Correct is correct: when the exact tools prove the learner right, never ask the model what went wrong
        # (the "explain the mistake" prompt makes it invent one).
        confirming = grounding.student_correct is True
        # A plain question with no attempt has nothing to diagnose: don't let the model invent a mistake.
        no_attempt = (not confirming and grounding.student_correct is None and not grounding.student_answer
                      and not grounding.is_code and not grounding.candidates)
        system = prompts.CONFIRMER if confirming else (prompts.QUESTION_ONLY if no_attempt else prompts.EXPLAINER)
        user = f"Learner's message:\n{question}\n"
        if grounding.facts_block():
            user += f"\n{grounding.facts_block()}\n"
        if not confirming:  # RAG: named misconceptions from real student errors (there is nothing to diagnose
            known = retrieval.context_block(question)  # when the learner is right)
            if known:
                user += f"\n{known}\n"
        if feedback:
            user += "\nA reviewer found problems with your previous attempt. Fix them:\n" + "\n".join(f"- {f}" for f in feedback) + "\n"
        res = self._ask(system, user)
        problem = verdicts.contradiction(res.text, grounding.student_correct)
        if problem and not feedback:   # one retry with the exact fact spelled out
            fact = "The learner's answer is CORRECT." if confirming else "The learner's answer is NOT correct."
            retry = user + f"\nYour previous reply {problem}. {fact} This was checked exactly. Rewrite your reply.\n"
            res = self._ask(system, retry)
        if confirming:
            sections = parsing.split_sections(res.text, CONFIRM_HEADINGS)
            return Explanation(text=res.text, sections=sections, misconception="", model=res.model, seconds=res.seconds,
                               confirmed=True)
        sections = parsing.split_sections(res.text, EXPLAIN_HEADINGS)
        label = (sections.get("misconception") or parsing.find_field(res.text, ["misconception"]) or "").split("\n")[0].strip(" .*")
        label = _clip(label, 80) or (grounding.misconception_id or "")
        return Explanation(text=res.text, sections=sections, misconception=label, model=res.model, seconds=res.seconds)


# ------------------------------------------------------------------------------ agent 2
class SolverAgent(Agent):
    """Correct answer for maths, correct code for programming."""

    name = "solver"
    solves = True
    max_tokens = 600
    temperature = 0.1

    def __init__(self, client: ModelClient, code_client: Optional[ModelClient] = None, check_retry: bool = False) -> None:
        super().__init__(client)
        # The pipeline turns this on only when its review loop is off (fast mode), so wrong answers are never
        # retried twice over.
        self.check_retry = check_retry
        # Benchmarks (Dec 2026): Humex writes working Python 3x as often as Gemma (30% vs 10%); Gemma is
        # better at maths (64% vs 50%). So code questions go to code_client when the app has one.
        self.code_client = code_client

    def run(self, question: str, grounding: gr.Grounding, feedback: Optional[List[str]] = None) -> Solution:
        solution = self._attempt(question, grounding, feedback)
        # Check, then retry once: a crash or an answer that disagrees with the exact check is fed back as
        # the reason. Cheap, because it only costs a second call when a machine check actually failed.
        problem = self.machine_problem(solution, grounding)
        if problem and self.check_retry and not feedback and env_flag("SOLVER_CHECK_RETRY") is not False:
            retry = self._attempt(question, grounding, [problem])
            if self.machine_problem(retry, grounding) is None:
                retry.seconds += solution.seconds
                return retry
        return solution

    @staticmethod
    def machine_problem(solution: Solution, grounding: gr.Grounding) -> Optional[str]:
        """What an exact check says is wrong with ``solution`` (None = nothing found, or nothing checkable)."""
        if solution.kind == "code":
            if not solution.code:
                return "Your reply had no Python code. Give the complete corrected program."
            run = solution.run
            if run and not run.get("success"):
                where = f" on line {run.get('line')}" if run.get("line") else ""
                return (f"Running your code raised {run.get('error_type')}{where}: "
                        f"{str(run.get('error_message'))[:200]}. Fix it.")
            return None
        if grounding.verified_answer and solution.final_answer:
            if gr.same_answer(grounding.verified_answer, solution.final_answer, grounding.kind) is False:
                return (f"Your final answer {solution.final_answer!r} does not match the exact calculation "
                        f"({grounding.verified_answer}). Solve it again carefully.")
        return None

    def _attempt(self, question: str, grounding: gr.Grounding, feedback: Optional[List[str]]) -> Solution:
        is_code = grounding.is_code
        system = prompts.SOLVER_CODE if is_code else prompts.SOLVER_MATH
        # The adapter was fine-tuned to answer learners Socratically, so a learner's chatty message
        # ("my answer was ...") makes it ask a question back. Give the solver a direct task instead,
        # repeat the format in the user turn (small models weight it more than the system turn).
        if is_code:
            user = (
                "Task: write the corrected, complete Python program for the learner's problem below. "
                "Do not ask questions. Start your reply with 'Corrected code:'.\n\n"
                f"Learner's problem:\n{question}\n"
            )
        else:
            problem = grounding.expression or question
            user = (
                "Task: solve this maths problem yourself and show the steps. Do not ask the learner anything. "
                "Start with 'Steps:' as a numbered list and work it out, then write 'Final answer:' on its own "
                "line, then 'Check:'.\n\n"
                f"Problem: {problem}\n"
            )
            if grounding.expression and grounding.expression != question:
                user += f"(The learner wrote: {question})\n"
        if grounding.facts_block():
            user += f"\n{grounding.facts_block()}\n"
        if feedback:
            user += "\nA reviewer found problems with your previous attempt. Fix them:\n" + "\n".join(f"- {f}" for f in feedback) + "\n"
        res = self._ask(system, user, self.code_client if is_code else None)
        if is_code:
            code = parsing.first_python_block(res.text) or parsing.unfenced_python(res.text)
            changed = parsing.find_field(res.text, ["what changed"]) or ""
            run = gr.run_code(code) if code else None
            return Solution("code", res.text, None, "", code, changed, run, res.model, res.seconds)
        final = parsing.find_last_field(res.text, ["final answer"]) or parsing.find_field(res.text, ["answer"])
        sections = parsing.split_sections(res.text, {"steps": ["steps", "solution steps"], "final": ["final answer"],
                                                     "check": ["check"]})
        return Solution("math", res.text, final, sections.get("steps", ""), None, "", None, res.model, res.seconds)


# ------------------------------------------------------------------------------ agent 3

def practice_key(item: "PracticeItem") -> str:
    """What makes two practice items 'the same exercise' (maths: the numbers and operators; code: the code)."""
    if item.type == "math":
        nums = sorted(re.findall(r"\d+(?:\.\d+)?", item.prompt))
        ops = "".join(sorted(re.findall(r"[+\-*/\u00f7\u00d7^]", item.prompt)))
        return "math:" + ",".join(nums) + "|" + ops
    # code: compare the code itself (comments and spacing ignored), not the instruction sentence
    source = item.code or item.prompt or ""
    source = re.sub(r"#[^\n]*", "", source)
    return re.sub(r"\s+", "", source.lower())


def _similar(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    if a.startswith("math:") or b.startswith("math:"):
        return False  # maths keys are exact: different numbers means a different problem
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.85



class PracticeAgent(Agent):
    """Fresh practice problems for the same misconception."""

    name = "practice"
    max_tokens = 1000
    temperature = 0.5

    def run(
        self,
        question: str,
        grounding: gr.Grounding,
        misconception: str,
        count: int = 6,
        avoid: Optional[List[str]] = None,
        id_prefix: str = "pr",
        level: str = "start",
        mistakes: Optional[List[str]] = None,
    ) -> List[PracticeItem]:
        """``level``: start | easier | same | harder. ``mistakes``: the learner's wrong answers so far."""
        # Ask in small batches: one long generation can exceed the ~100 s per-request limit of free
        # tunnels (Cloudflare 524) on a T4, and short batches also parse more reliably.
        items: List[PracticeItem] = []
        seen = list(avoid or [])
        seen_keys = [practice_key(PracticeItem(id="", type="code" if grounding.is_code else "math", prompt=a)) for a in seen]
        own_key = practice_key(PracticeItem(id="", type="code" if grounding.is_code else "math",
                                            prompt=(grounding.expression if not grounding.is_code else None) or question))
        attempts = 0
        rejected = 0
        while len(items) < count and attempts < 2 * count + 1:
            attempts += 1
            # code exercises are ~4x longer than maths ones, so ask for one at a time
            size = 1 if grounding.is_code else self.batch_size
            want = min(size, count - len(items))
            # each time the model repeats itself, sample a little more freely
            temperature = min(1.0, self.temperature + 0.15 * rejected)
            batch = self._run_batch(question, grounding, misconception, want, seen, f"{id_prefix}{attempts}",
                                    level=level, mistakes=mistakes, temperature=temperature)
            for item in batch:
                key = practice_key(item)
                if any(_similar(key, k) for k in seen_keys) or _similar(key, own_key):
                    rejected += 1
                    continue  # same numbers / same code as an earlier problem: not a new exercise
                seen_keys.append(key)
                seen.append(item.prompt)
                items.append(item)
        for i, item in enumerate(items, start=1):
            item.id = f"{id_prefix}_{i}"
        return items[:count]

    batch_size = 3

    def _run_batch(
        self,
        question: str,
        grounding: gr.Grounding,
        misconception: str,
        count: int,
        avoid: List[str],
        id_prefix: str,
        level: str = "start",
        mistakes: Optional[List[str]] = None,
        temperature: Optional[float] = None,
    ) -> List[PracticeItem]:
        label = misconception or grounding.misconception_id or "the mistake in the learner's work"
        level_rule = prompts.LEVEL_RULES.get(level, prompts.LEVEL_RULES["start"])
        system = (prompts.PRACTICE_CODE if grounding.is_code else prompts.PRACTICE_MATH).format(
            count=count, misconception=label, level_rule=level_rule)
        user = f"The learner's original problem:\n{_clip(question, 1200)}\n"
        if grounding.is_code:
            user += ("\nDo NOT copy this code. Each exercise needs its own task, its own data and its own variable names "
                     "(for example scores, temperatures, words, ages), but the same kind of bug.\n")
        else:
            user += "\nDo NOT reuse the learner's numbers. Every problem needs new numbers.\n"
        if grounding.student_answer and not grounding.student_correct:
            user += f"\nThe learner's wrong answer: {grounding.student_answer}\n"
        if grounding.replay:
            user += f"How that mistake happened: {_clip(grounding.replay, 300)}\n"
        if grounding.facts_block():
            user += f"\n{grounding.facts_block()}\n"
        if mistakes:
            user += "\nIn the last practice round the learner still got these wrong (target this same mistake):\n" + \
                "\n".join(f"- {_clip(m, 200)}" for m in mistakes[:6]) + "\n"
        if avoid:
            user += "\nDo not repeat these problems:\n" + "\n".join(f"- {_clip(a, 120)}" for a in avoid) + "\n"
        res = self.client.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            max_tokens=min(self.max_tokens, 200 * count + 120),
            temperature=self.temperature if temperature is None else temperature,
        )
        items: List[PracticeItem] = []
        for i, raw in enumerate(parsing.parse_practice(res.text), start=1):
            if grounding.is_code:
                code, fixed = raw.get("code"), raw.get("correct_code")
                if not (code and fixed):
                    continue
                items.append(PracticeItem(
                    id=f"{id_prefix}_{i}", type="code", prompt=raw.get("question", "Fix this code."),
                    code=code, correct_code=fixed, explanation=raw.get("why", ""),
                ))
            else:
                if not (raw.get("question") and raw.get("answer")):
                    continue
                items.append(PracticeItem(
                    id=f"{id_prefix}_{i}", type="math", prompt=raw["question"],
                    correct_answer=raw["answer"].strip(), explanation=raw.get("why", ""),
                ))
        return items  # keep extras; run() caps the total


# ------------------------------------------------------------------------------ agent 4
@dataclass
class Check:
    name: str
    status: str  # pass | fail | warn | skip
    detail: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Review:
    approved: bool
    verified: bool
    checks: List[Check]
    issues: List[str]
    model_verdict: Optional[str] = None
    model_notes: str = ""
    revisions: int = 0
    seconds: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["checks"] = [c.to_dict() for c in self.checks]
        return d


class ReviewerAgent(Agent):
    """Checks everything. Exact tools decide pass/fail; the model adds an advisory critique."""

    name = "reviewer"
    solves = True
    max_tokens = 220
    temperature = 0.0

    # ---- deterministic checks -------------------------------------------------
    def check_solution(self, grounding: gr.Grounding, solution: Solution) -> List[Check]:
        checks: List[Check] = []
        if solution.kind == "math":
            if grounding.verified_answer is None:
                checks.append(Check("answer_matches_exact_value", "skip", "This kind of problem cannot be computed exactly by the tools, so the answer is not machine-verified."))
            elif not solution.final_answer:
                checks.append(Check("answer_matches_exact_value", "fail", "The solver did not give a clearly marked 'Final answer'."))
            else:
                if gr.same_answer(grounding.verified_answer, solution.final_answer, grounding.kind):
                    checks.append(Check("answer_matches_exact_value", "pass", f"Final answer {solution.final_answer} equals the exact value {grounding.verified_answer}."))
                else:
                    checks.append(Check("answer_matches_exact_value", "fail", f"Solver answered '{solution.final_answer}' but the exact value is {grounding.verified_answer}."))
        else:
            if not solution.code:
                checks.append(Check("code_runs", "fail", "The solver did not provide a Python code block."))
            elif solution.run is None:
                checks.append(Check("code_runs", "skip", "No sandbox available to run the code."))
            elif solution.run.get("success"):
                out = (solution.run.get("stdout") or "").strip()
                checks.append(Check("code_runs", "pass", "Corrected code was executed in the sandbox without errors" + (f"; it printed {out[:120]!r}." if out else ".")))
            else:
                checks.append(Check("code_runs", "fail", f"Corrected code raised {solution.run.get('error_type')} at line {solution.run.get('line')}: {solution.run.get('error_message')}"))
        return checks

    def check_explanation(self, grounding: gr.Grounding, explanation: Explanation) -> List[Check]:
        checks: List[Check] = []
        if explanation.confirmed:
            required = ["verdict", "why_it_works"]
            covered = "Explanation confirms the learner's correct answer and explains why it works."
        else:
            required = ["what_went_wrong", "why_mistake", "correct_thinking"]
            covered = "Explanation covers what went wrong, why the mistake happens and the correct idea."
        missing = [k for k in required if k not in explanation.sections]
        if missing:
            checks.append(Check("explanation_structure", "warn", "Explanation is missing sections: " + ", ".join(m.replace("_", " ") for m in missing) + "."))
        else:
            checks.append(Check("explanation_structure", "pass", covered))
        problem = verdicts.contradiction(explanation.text, grounding.student_correct)
        if grounding.student_correct is not None:
            checks.append(Check("verdict_matches_exact_check", "fail" if problem else "pass",
                                f"Explanation {problem}; the exact check says the learner is "
                                f"{'right' if grounding.student_correct else 'wrong'}." if problem else
                                "Explanation agrees with the exact check on whether the learner is right."))
        if grounding.verified_answer and grounding.kind != "python":
            if not gr.reveals_answer(explanation.text, grounding):
                checks.append(Check("explanation_mentions_exact_value", "warn", f"Explanation never states the exact value {grounding.verified_answer}."))
        if grounding.is_code and grounding.code_run and not grounding.code_run.get("success"):
            etype = str(grounding.code_run.get("error_type") or "")
            if etype and etype.lower() not in explanation.text.lower():
                checks.append(Check("explanation_mentions_error", "warn", f"Explanation never mentions the real error ({etype})."))
        return checks

    def verify_practice(self, grounding: gr.Grounding, items: List[PracticeItem]) -> List[Check]:
        """Mutates ``items``: sets verified/verification and *drops* items proven wrong."""
        kept: List[PracticeItem] = []
        dropped: List[str] = []
        for item in items:
            if item.type == "math":
                status = self._verify_math_item(item)
            else:
                status = self._verify_code_item(item)
            if status == "wrong":
                dropped.append(item.prompt[:60])
                continue
            kept.append(item)
        items[:] = kept
        checks: List[Check] = []
        verified = sum(1 for i in items if i.verified)
        if not items:
            checks.append(Check("practice_items_verified", "warn", "No usable practice problems were produced."))
        else:
            detail = f"{verified}/{len(items)} practice problems machine-verified"
            if dropped:
                detail += f"; {len(dropped)} dropped because their stated answer was wrong or the reference code failed"
            checks.append(Check("practice_items_verified", "pass" if verified else "warn", detail + "."))
        return checks

    @staticmethod
    def _verify_math_item(item: PracticeItem) -> str:
        probe = gr.ground(item.prompt, "Mathematics")
        if probe.verified_answer is None or probe.kind == "python":
            item.verification = "not machine-checkable"
            return "unknown"
        same = gr.same_answer(probe.verified_answer, item.correct_answer or "", probe.kind)
        if same is None:
            item.verification = "not machine-checkable"
            return "unknown"
        if not same:
            return "wrong"
        item.verified, item.verification = True, "answer computed exactly"
        return "ok"

    @staticmethod
    def _verify_code_item(item: PracticeItem) -> str:
        ref = gr.run_code(item.correct_code or "")
        if ref is None:
            item.verification = "no sandbox"
            return "unknown"
        if not ref.get("success"):
            return "wrong"
        item.expected_output = (ref.get("stdout") or "").strip()
        buggy = gr.run_code(item.code or "") or {}
        buggy_differs = (not buggy.get("success")) or (buggy.get("stdout", "").strip() != item.expected_output)
        if not buggy_differs:
            return "wrong"  # the "buggy" code behaves exactly like the fix: not a real exercise
        item.verified, item.verification = True, "reference code executed; buggy code behaves differently"
        return "ok"

    # ---- model critique (advisory) --------------------------------------------
    def critique(self, question: str, explanation: Explanation, solution: Solution, checks: List[Check]) -> Dict[str, str]:
        summary = "\n".join(f"- {c.name}: {c.status} - {c.detail}" for c in checks)
        user = (
            f"Learner's message:\n{_clip(question, 800)}\n\n"
            f"EXPLANATION:\n{_clip(explanation.text, 1100)}\n\n"
            f"SOLUTION:\n{_clip(solution.text, 900)}\n\n"
            f"AUTOMATIC CHECKS:\n{summary}\n"
        )
        res = self._ask(prompts.REVIEWER, user)
        verdict = (parsing.find_field(res.text, ["verdict"]) or "").upper()
        verdict = "FAIL" if verdict.startswith("FAIL") else "PASS" if verdict.startswith("PASS") else ""
        issues = parsing.find_field(res.text, ["issues"]) or ""
        suggestion = parsing.find_field(res.text, ["suggestion"]) or ""
        notes = "; ".join(p for p in (issues if issues.lower() != "none" else "", suggestion if suggestion.lower() != "none" else "") if p)
        return {"verdict": verdict, "notes": notes}


def build_review(checks: List[Check], model_verdict: Optional[str], model_notes: str, revisions: int, seconds: float) -> Review:
    failed = [c for c in checks if c.status == "fail"]
    passed = [c for c in checks if c.status == "pass"]
    issues = [c.detail for c in failed]
    return Review(
        approved=not failed,
        verified=bool(passed) and not failed,
        checks=checks,
        issues=issues,
        model_verdict=model_verdict or None,
        model_notes=model_notes,
        revisions=revisions,
        seconds=seconds,
    )
