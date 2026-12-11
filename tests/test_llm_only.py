"""LLM_ONLY_MODEL is read in one place (llm_engine.llm_only) and every route agrees with it."""

from __future__ import annotations

import pytest

from backend import llm_engine
from backend.api import app


@pytest.mark.parametrize("value, expected", [
    (None, True), ("1", True), ("true", True), ("yes", True), ("anything", True),
    ("0", False), ("false", False), ("No", False), (" off ", False),
])
def test_llm_only_parsing(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("LLM_ONLY_MODEL", raising=False)
    else:
        monkeypatch.setenv("LLM_ONLY_MODEL", value)
    assert llm_engine.llm_only() is expected


def test_status_route_agrees_with_the_engine_when_the_variable_is_unset(monkeypatch):
    """Regression: api.py used to default the flag to off while llm_engine defaulted it to on, so an unset
    variable with the model offline reported liveAiEnabled: true."""
    monkeypatch.delenv("LLM_ONLY_MODEL", raising=False)
    from backend import api

    real = api.llm_engine.status()
    monkeypatch.setattr(api.llm_engine, "status", lambda: {
        **real, "loaded": False, "model": None, "error": "offline", "modelState": "offline"})
    data = app.test_client().get("/api/backend-status").get_json()
    assert data["modelOnly"] is True
    assert data["liveAiEnabled"] is False
    assert data["llmLoaded"] is False
    assert data["modelState"] == "offline"


def test_nothing_else_reads_the_variable():
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    readers = [p for p in (root / "backend").rglob("*.py")
               if "LLM_ONLY_MODEL\"" in p.read_text(encoding="utf-8") and p.name != "llm_engine.py"]
    assert readers == []
