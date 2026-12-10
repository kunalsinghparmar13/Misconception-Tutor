"""Fixes from the 20-benchmark report: correct-is-correct, exact algebra, output prediction, stop/adapter options."""

import pytest

from tutor_agents import ModelClient, backends as b, grounding as gr, verdicts
from tutor_agents.agents import ExplainerAgent, ReviewerAgent
from tutor_agents.humex import check_reply, fallback_hint


# ---- verdicts ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, wrong, right", [
    ("That's not quite right. Let's look at the denominators.", True, False),
    ("Correct! Your answer 5/6 is right.", False, True),
    ("Is that right? What do the bottoms tell you?", False, False),        # questions are not verdicts
    ("Mistakes are normal. What would you try first?", False, False),     # general remark
    ("You made a small slip in step 2.", True, False),
])
def test_verdict_detection(text, wrong, right):
    assert bool(verdicts.says_wrong(text)) is wrong
    assert bool(verdicts.says_right(text)) is right


def test_contradiction_only_against_the_exact_check():
    assert verdicts.contradiction("That's wrong.", True)
    assert verdicts.contradiction("Yes, that's right!", False)
    assert not verdicts.contradiction("That's wrong.", None)
    assert not verdicts.contradiction("Correct! Well reasoned.", True)


# ---- algebra grounding (SymPy) --------------------------------------------------------------------------------
@pytest.mark.parametrize("question, answer, correct", [
    ("Solve x^2 - 5x + 6 = 0. I got x = 2 and x = 3", "x = 2 or x = 3", True),
    ("x^2 = 9, I think x = 3", "x = -3 or x = 3", False),                  # a missing root is not correct
    ("factor x^2+5x+6, I got (x+2)(x+3)", "(x + 2)(x + 3)", True),
    ("factorise x^2 + 5x + 6. is it x^2+5x+6?", "(x + 2)(x + 3)", False),  # equal, but not factorised
    ("derivative of x^3 + 2x is 3x^2 + 2", "3x^2 + 2", True),
    ("differentiate x^2, i got x", "2x", False),
])
def test_algebra_is_checked_exactly(question, answer, correct):
    pytest.importorskip("sympy")
    g = gr.ground(question, "Mathematics")
    assert g.verified_answer == answer and g.student_correct is correct


@pytest.mark.parametrize("text", ["factor __import__('os').system('ls')", "expand (x+1)^999", "factor " + "x+" * 60 + "1"])
def test_algebra_refuses_unsafe_or_huge_input(text):
    assert gr.parse_algebra(text.split(" ", 1)[1]) is None


def test_same_answer_and_reveal_for_algebra():
    pytest.importorskip("sympy")
    assert gr.same_answer("(x + 2)(x + 3)", "(x+3)(x+2)", "algebra") is True
    assert gr.same_answer("x = 2 or x = 3", "x = 3, x = 2", "equation") is True
    g = gr.ground("factor x^2+5x+6", "Mathematics")
    assert gr.reveals_answer("It is (x+3)(x+2).", g) and not gr.reveals_answer("Try two numbers that multiply to 6", g)


# ---- output prediction ----------------------------------------------------------------------------------------
def test_learner_prediction_is_compared_with_the_real_output():
    if gr.run_code("print(1)") is None:
        pytest.skip("no sandbox")
    code = "```python\nprint(sum([1, 2, 3]) * 2)\n```\n"
    assert gr.ground(code + "I think it prints 12", "Python").student_correct is True
    assert gr.ground(code + "I think it prints 6", "Python").student_correct is False
    assert gr.ground(code + "It should print 6, why not?", "Python").student_correct is None  # a wish, not a prediction


# ---- correct is correct in the tutor and in Humo ------------------------------------------------------------
def client(*replies):
    seen = []

    def transport(messages, max_tokens, temperature):
        seen.append(messages[0]["content"])
        return replies[min(len(seen) - 1, len(replies) - 1)]

    return ModelClient(transport=transport), seen


def test_explainer_confirms_a_correct_learner():
    c, seen = client("Verdict: Correct! 5/6 is right.\nWhy it works: same-size pieces.\nCheck yourself: try 1/3 + 1/4?")
    g = gr.ground("1/2 + 1/3 = 5/6", "Mathematics")
    exp = ExplainerAgent(c).run("1/2 + 1/3 = 5/6", g)
    assert exp.confirmed and "do NOT invent a mistake" in seen[0]
    checks = ReviewerAgent(c).check_explanation(g, exp)
    assert {k.name: k.status for k in checks}["verdict_matches_exact_check"] == "pass"


def test_explainer_retries_once_when_it_calls_a_right_answer_wrong():
    c, seen = client("Verdict: That's not quite right.", "Verdict: Correct! 5/6.\nWhy it works: x.\nCheck yourself: y?")
    exp = ExplainerAgent(c).run("1/2 + 1/3 = 5/6", gr.ground("1/2 + 1/3 = 5/6", "Mathematics"))
    assert len(seen) == 2 and exp.text.startswith("Verdict: Correct!")


def test_humo_blocks_contradicting_verdicts_and_confirms_in_fallback():
    g = gr.ground("1/2 + 1/3 = 5/6", "Mathematics")
    bad = {c.name: c.ok for c in check_reply("Hmm, that's not quite right. What are the bottoms?", g, "1/2 + 1/3 = 5/6")}
    assert bad["matches_exact_check"] is False
    assert fallback_hint(g, "en").startswith("Yes, that's right!")


# ---- serving options --------------------------------------------------------------------------------------------
def test_stop_strings_and_extra_adapters():
    assert b.cut_at_stop("Answer: 4\nMore text", ["\nMore"]) == "Answer: 4"
    assert b.cut_at_stop("no stop here", ["###"]) == "no stop here"
    assert b.extra_adapters("solver=LLM/humex, coach = LLM/humex-v6,bad") == {"solver": "LLM/humex", "coach": "LLM/humex-v6"}


def test_server_passes_stop_and_adapter(monkeypatch):
    from serve import model_server

    seen = []

    class Recorder:
        name = "recorder"

        def generate(self, messages, max_new_tokens=64, temperature=0.0, **extra):
            seen.append(extra)
            return "ok"

    monkeypatch.setitem(model_server._state, "backend", Recorder())
    monkeypatch.delenv("MODEL_SERVER_TOKEN", raising=False)
    web = model_server.app.test_client()
    body = {"messages": [{"role": "user", "content": "hi"}]}
    assert web.post("/v1/chat/completions", json={**body, "stop": "\n\n", "adapter": "solver"}).status_code == 200
    assert web.post("/v1/chat/completions", json={**body, "stop": [1]}).status_code == 400
    assert seen == [{"stop": ["\n\n"], "adapter": "solver"}]


# ---------------------------------------------------------------- accuracy steps: unfenced code, check-and-retry, routing
def test_unfenced_python_finds_code_without_a_fence():
    from tutor_agents.parsing import unfenced_python

    reply = "Corrected code:\ndef add(a, b):\n    return a + b\n\nprint(add(2, 3))\n\nWhat changed: return instead of print."
    code = unfenced_python(reply)
    assert code is not None and code.startswith("def add") and "print(add(2, 3))" in code
    assert "What changed" not in code
    assert unfenced_python("The answer is that you forgot a colon. Try again!") is None
    assert unfenced_python("```python\nx = 1\n```") is None  # fenced code is the normal parser's job


class _Scripted:
    """A fake model client that returns the given replies in order and records the prompts."""

    mode = "injected"
    configured = True

    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    def chat(self, messages, **kw):
        from tutor_agents.model_client import ChatResult

        self.prompts.append(messages[-1]["content"])
        return ChatResult(text=self.replies.pop(0), model="fake", seconds=1.0, backend="fake")


def _grounding(**kw):
    from tutor_agents import grounding as gr

    return gr.Grounding(**kw)


def test_solver_retries_once_when_the_exact_check_disagrees():
    from tutor_agents.agents import SolverAgent

    client = _Scripted("Final answer: 7\nSteps:\n1. guess", "Final answer: 6\nSteps:\n1. 2*3")
    sol = SolverAgent(client, check_retry=True).run("what is 2*3", _grounding(verified_answer="6", kind="arithmetic"))
    assert sol.final_answer == "6" and len(client.prompts) == 2
    assert "does not match the exact calculation" in client.prompts[1]


def test_solver_does_not_retry_when_the_answer_checks_out():
    from tutor_agents.agents import SolverAgent

    client = _Scripted("Final answer: 6\nSteps:\n1. 2*3")
    SolverAgent(client, check_retry=True).run("what is 2*3", _grounding(verified_answer="6", kind="arithmetic"))
    assert len(client.prompts) == 1


def test_solver_sends_code_to_the_code_client():
    from tutor_agents.agents import SolverAgent

    main, coder = _Scripted(), _Scripted("Corrected code:\n```python\nprint(1)\n```")
    g = _grounding(kind="python")
    sol = SolverAgent(main, code_client=coder).run("fix my code", g)
    assert sol.code.strip() == "print(1)" and main.prompts == [] and len(coder.prompts) == 1


def test_solver_takes_the_last_final_answer_and_asks_for_steps_first():
    from tutor_agents import prompts
    from tutor_agents.agents import SolverAgent
    from tutor_agents.parsing import find_last_field

    assert find_last_field("Final answer: 12.0\nSteps:\n1. 6 + 4 = 10\nFinal answer: 10", ["final answer"]) == "10"
    assert prompts.SOLVER_MATH.index("Steps:") < prompts.SOLVER_MATH.index("Final answer:")
    client = _Scripted("Steps:\n1. 2*3 = 6\nFinal answer: 6\nCheck: 6/3 = 2")
    sol = SolverAgent(client).run("what is 2*3", _grounding(verified_answer="6", kind="arithmetic"))
    assert sol.final_answer == "6" and "2*3 = 6" in sol.steps and "Final answer" not in sol.steps
    assert client.prompts[0].index("'Steps:'") < client.prompts[0].index("'Final answer:'")
