"""Humex v4 ("solver") always thinks; the app sends solving and reviewing to it by default."""
from LLM.tutor_agents import backends as B
from LLM.tutor_agents import humex


def test_always_thinking_adapters_are_read_from_the_env(monkeypatch):
    monkeypatch.delenv("LLM_THINKING_ADAPTERS", raising=False)
    assert B.always_thinking_adapters() == set()
    monkeypatch.setenv("LLM_THINKING_ADAPTERS", "solver, other")
    assert B.always_thinking_adapters() == {"solver", "other"}


def test_reviews_go_to_the_solver_adapter_unless_told_otherwise(monkeypatch):
    monkeypatch.delenv("HUMEX_REVIEW_ADAPTER", raising=False)
    assert humex.review_adapter() == "solver"
    monkeypatch.setenv("HUMEX_REVIEW_ADAPTER", "main")
    assert humex.review_adapter() is None


def test_gemma_gets_enable_thinking_only_when_asked(monkeypatch):
    monkeypatch.delenv("LLM_THINKING", raising=False)
    assert B.template_kwargs("gemma") == {}
    assert B.template_kwargs("gemma", False) == {}
    assert B.template_kwargs("gemma", True) == {"enable_thinking": True}
    assert B.template_kwargs("qwen", False) == {"enable_thinking": False}


def test_gemma_thought_channel_is_stripped():
    assert B.strip_thinking("<|channel>thought\nlet me add 2 and 2<channel|>The answer is 4.") == "The answer is 4."
    assert B.strip_thinking("<|channel>thought\nstill going") == ""
    assert B.strip_thinking("<think>hmm</think>Qwen answer") == "Qwen answer"
    assert B.strip_thinking("plain reply") == "plain reply"


class _FakePeft:
    """Records which adapter is active and whether the LoRA is switched off during generation."""

    def __init__(self):
        self.active, self.disabled, self.log = "default", False, []

    def set_adapter(self, name):
        self.active = name

    def disable_adapter(self):
        fake = self

        class _Ctx:
            def __enter__(self):
                fake.disabled = True

            def __exit__(self, *exc):
                fake.disabled = False
        return _Ctx()


def _backend():
    b = B._BaseBackend()
    b.model, b.adapters = _FakePeft(), {"solver": "LLM/humex"}
    b._guarded = lambda m, n, t, o, e, active: b.model.log.append((active, b.model.active, b.model.disabled)) or "ok"
    return b


def test_base_request_switches_lora_off_for_that_reply_only():
    b = _backend()
    assert b._generate_with_guards([], 10, 0.0, {"adapter": "base"}) == "ok"
    assert b.model.log[-1] == ("base", "default", True)   # LoRA off while generating
    assert b.model.disabled is False                       # and back on afterwards
    b._generate_with_guards([], 10, 0.0, {"adapter": None})
    assert b.model.log[-1] == ("default", "default", False)


def test_base_never_counts_as_an_always_thinking_adapter(monkeypatch):
    monkeypatch.setenv("LLM_THINKING_ADAPTERS", "solver")
    assert B.BASE_ADAPTER not in B.always_thinking_adapters()
