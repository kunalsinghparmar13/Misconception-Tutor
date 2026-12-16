"""Keep LangSmith tracing out of production.

LangSmith (https://smith.langchain.com) records every step of the LangGraph tutor, which is useful when testing.
It also sends each question and answer to LangSmith's servers, so it must never run on the live app with real
learners. The app calls ``disable_in_production()`` before anything else is imported: with APP_ENV=production
it turns tracing off and removes the keys, even if someone set them on the host by mistake.

Local tests and evaluations still trace when LANGSMITH_TRACING=true and LANGSMITH_API_KEY are set in `.env`.
"""

from __future__ import annotations

import os

# Every name LangSmith and LangChain read to switch tracing on, and the keys that let it send data.
TRACING_SWITCHES = ("LANGSMITH_TRACING", "LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING")
TRACING_KEYS = ("LANGSMITH_API_KEY", "LANGCHAIN_API_KEY")


def is_production() -> bool:
    return os.getenv("APP_ENV", "").strip().lower() == "production"


def disable_in_production() -> bool:
    """Turn LangSmith tracing off when APP_ENV=production. Returns True if it did."""
    if not is_production():
        return False
    for name in TRACING_SWITCHES:
        os.environ[name] = "false"
    for name in TRACING_KEYS:
        os.environ.pop(name, None)
    try:
        import langsmith
        from langsmith import utils as ls_utils
    except ImportError:  # LangSmith not installed: nothing can trace.
        return True
    if hasattr(ls_utils.get_env_var, "cache_clear"):
        ls_utils.get_env_var.cache_clear()  # LangSmith caches the settings it has read
    if hasattr(langsmith, "configure"):
        langsmith.configure(enabled=False)  # a global off switch that wins over the settings
    return True


disable_in_production()  # runs on import, so `import backend.security.tracing_guard` first is enough
