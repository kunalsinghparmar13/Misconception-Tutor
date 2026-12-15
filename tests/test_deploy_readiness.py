"""Deployment hygiene: what goes into the image, what the server warns about, what the browser downloads."""
from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest

from backend import auth

ROOT = Path(__file__).resolve().parents[1]


def test_docker_context_never_includes_local_secrets_or_data():
    rules = {line.strip() for line in (ROOT / ".dockerignore").read_text().splitlines()}
    for pattern in (".env", ".env.*", "data/", ".git", "LLM/gemma-*", "LLM/humex*", "LLM/**/*.safetensors"):
        assert pattern in rules, pattern
    assert "!.env.example" in rules


def test_runtime_requirements_are_pinned_and_test_tools_stay_out_of_the_image():
    reqs = [line.split("#")[0].strip() for line in (ROOT / "requirements.txt").read_text().splitlines()]
    reqs = [r for r in reqs if r]
    assert reqs and all(re.match(r"^[A-Za-z0-9_.\-\[\]]+==[\w.]+$", r) for r in reqs), reqs
    names = {r.split("==")[0].lower() for r in reqs}
    assert not names & {"pytest", "ruff", "playwright"}
    assert "-r requirements.txt" in (ROOT / "requirements-dev.txt").read_text()


def test_production_warns_when_progress_cannot_reach_supabase(monkeypatch, caplog):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("AUTH_REQUIRED", "1")
    monkeypatch.setenv("ADMIN_TOKEN", "z" * 24)
    monkeypatch.delenv("SUPABASE_SECRET_KEY", raising=False)
    with caplog.at_level(logging.WARNING, logger="backend.auth"):
        auth.check_deployment_config()
    assert "SUPABASE_SECRET_KEY is not set" in caplog.text
    caplog.clear()
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_test")
    with caplog.at_level(logging.WARNING, logger="backend.auth"):
        auth.check_deployment_config()
    assert "SUPABASE_SECRET_KEY" not in caplog.text


@pytest.mark.parametrize("key", ["SUPABASE_SECRET_KEY", "TRUST_PROXY_HOPS", "ADMIN_TOKEN"])
def test_render_blueprint_declares_the_production_settings(key):
    assert f"key: {key}" in (ROOT / "render.yaml").read_text()
