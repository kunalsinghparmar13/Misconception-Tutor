"""The main tutor model thinks first for the diagnosis (explainer) and the maths answer (solver), nothing else."""
from tutor_agents import agents as A
from tutor_agents.model_client import ChatResult


class _Recorder:
    """Stands in for ModelClient: records the thinking flag of each call and replies from a script."""

    mode = "injected"

    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def chat(self, messages, max_tokens=512, temperature=0.2, **kw):
        self.calls.append(kw.get("thinking"))
        return ChatResult(self.replies.pop(0), "fake", 1.0, "fake")


def _agent(cls, client):
    return cls(client) if cls is not A.SolverAgent else cls(client, code_client=None)


def test_default_agents(monkeypatch):
    monkeypatch.delenv("MAIN_THINKING_AGENTS", raising=False)
    assert A.main_thinking_agents() == {"explainer", "solver"}
    monkeypatch.setenv("MAIN_THINKING_AGENTS", "none")
    assert A.main_thinking_agents() == set()


def test_explainer_and_solver_think_practice_and_reviewer_do_not(monkeypatch):
    monkeypatch.delenv("MAIN_THINKING_AGENTS", raising=False)
    monkeypatch.delenv("LLM_SOLVE_THINKING", raising=False)
    for cls, expected in [(A.ExplainerAgent, True), (A.SolverAgent, True),
                          (A.PracticeAgent, None), (A.ReviewerAgent, None)]:
        client = _Recorder(["ok"])
        _agent(cls, client)._ask("sys", "user")
        assert client.calls == [expected], cls.__name__


def test_switch_off_and_explicit_setting_win(monkeypatch):
    monkeypatch.setenv("MAIN_THINKING_AGENTS", "none")
    client = _Recorder(["ok"])
    A.ExplainerAgent(client)._ask("sys", "user")
    assert client.calls == [None]

    monkeypatch.delenv("MAIN_THINKING_AGENTS", raising=False)
    monkeypatch.setenv("LLM_SOLVE_THINKING", "0")   # an explicit choice for solving agents is kept
    client = _Recorder(["ok"])
    A.SolverAgent(client, code_client=None)._ask("sys", "user")
    assert client.calls == [False]


def test_code_questions_on_the_humex_client_are_untouched(monkeypatch):
    monkeypatch.delenv("MAIN_THINKING_AGENTS", raising=False)
    monkeypatch.delenv("LLM_SOLVE_THINKING", raising=False)
    main, code = _Recorder([]), _Recorder(["ok"])
    A.SolverAgent(main, code_client=code)._ask("sys", "user", code)
    assert code.calls == [None] and main.calls == []


def test_empty_thinking_reply_is_asked_again_without_thinking(monkeypatch):
    monkeypatch.delenv("MAIN_THINKING_AGENTS", raising=False)
    monkeypatch.delenv("LLM_SOLVE_THINKING", raising=False)
    client = _Recorder(["", "Final answer: 5/12"])
    res = A.ExplainerAgent(client)._ask("sys", "user")
    assert client.calls == [True, False]
    assert res.text == "Final answer: 5/12" and res.seconds == 2.0
