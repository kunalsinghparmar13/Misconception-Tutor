"""Shared test setup: keep tests away from the real dataset/database and the real model."""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "src", ROOT / "LLM"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

# Legacy tests exercise the deterministic engine; model-only behaviour has its own tests.
os.environ.setdefault("LLM_ONLY_MODEL", "0")
os.environ.setdefault("TUTOR_FAST", "0")  # fast mode has its own tests
os.environ.setdefault("TUTOR_CACHE", "0")
os.environ.setdefault("AUTH_REQUIRED", "0")  # sign-in has its own tests (test_auth.py)
os.environ.pop("LLM_BACKEND_URL", None)
# Tests never touch the committed database or the real Supabase project.
import tempfile  # noqa: E402

_TEST_DATA = tempfile.mkdtemp(prefix="tutor_tests_")
os.environ["TUTOR_DB_PATH"] = os.path.join(_TEST_DATA, "tutor.db")
os.environ.setdefault("TUTOR_TRAINING_DIR", os.path.join(_TEST_DATA, "training"))
os.environ["SUPABASE_URL"] = "http://127.0.0.1:9"
os.environ.pop("SUPABASE_SECRET_KEY", None)
os.environ["CLOUD_SYNC_BACKGROUND"] = "0"  # tests call backend.cloud_sync.flush() themselves
os.environ.pop("LLM_LOCAL_MODEL", None)

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_dataset(tmp_path, monkeypatch):
    """Never append test traffic to the committed training dataset."""
    try:
        from backend import llm_engine as engine_module
    except Exception:  # pragma: no cover
        yield
        return
    monkeypatch.setattr(engine_module, "TRAINING_DATASET_PATH", tmp_path / "dataset.jsonl")
    engine_module.llm_engine._seed_initial_training_samples()
    yield


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """Every test client shares one IP, so one busy test must not leave the next rate limited."""
    from backend.security.middleware import rate_limiter

    with rate_limiter._lock:
        rate_limiter._history.clear()
        rate_limiter._heavy_history.clear()
    yield
