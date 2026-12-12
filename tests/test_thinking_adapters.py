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
