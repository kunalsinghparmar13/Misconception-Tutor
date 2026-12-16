"""LangSmith tracing must never run in production, where real learners' questions would be sent to LangSmith."""

import langsmith
from langsmith import utils as ls_utils

from backend.security import tracing_guard

ON = {"LANGSMITH_TRACING": "true", "LANGCHAIN_TRACING_V2": "true",
      "LANGSMITH_API_KEY": "lsv2_test_not_real", "LANGCHAIN_API_KEY": "lsv2_test_not_real"}


def _set(monkeypatch, app_env):
    monkeypatch.setenv("APP_ENV", app_env)
    for k, v in ON.items():
        monkeypatch.setenv(k, v)
    ls_utils.get_env_var.cache_clear()


def test_production_turns_tracing_off_and_removes_keys(monkeypatch):
    _set(monkeypatch, "production")
    try:
        assert tracing_guard.disable_in_production() is True
        for name in tracing_guard.TRACING_SWITCHES:
            assert tracing_guard.os.environ[name] == "false"
        for name in tracing_guard.TRACING_KEYS:
            assert name not in tracing_guard.os.environ
        assert not ls_utils.tracing_is_enabled()
    finally:
        langsmith.configure(enabled=None)  # undo the global switch for the other tests
        ls_utils.get_env_var.cache_clear()


def test_development_leaves_tracing_settings_alone(monkeypatch):
    _set(monkeypatch, "development")
    assert tracing_guard.disable_in_production() is False
    for k, v in ON.items():
        assert tracing_guard.os.environ[k] == v


def test_the_app_imports_the_guard_first():
    """The guard has to run before the tutor graph is imported, or LangSmith may already have read its settings."""
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "backend" / "api.py"
    imports = [line for line in src.read_text().splitlines() if line.startswith(("import ", "from "))]
    assert imports[0] == "from __future__ import annotations"
    assert imports[1].startswith("import backend.security.tracing_guard")
