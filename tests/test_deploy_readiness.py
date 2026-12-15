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


@pytest.mark.parametrize("key", ["SUPABASE_SECRET_KEY", "TRUST_PROXY_HOPS", "ADMIN_TOKEN",
                                 "LLM_BACKEND_URL", "HUMEX_MODEL_URL", "HUMEX_MODEL_TOKEN"])
def test_render_blueprint_declares_the_production_settings(key):
    assert f"key: {key}" in (ROOT / "render.yaml").read_text()


# ------------------------------------------------------------------------------------------- page weight

@pytest.fixture()
def web(monkeypatch):
    monkeypatch.setenv("AUTH_REQUIRED", "0")
    from backend.api import app

    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


@pytest.mark.parametrize("path", ["/", "/app.js", "/vendor/three-0.170.0.module.min.js", "/ex/mind-data.js"])
@pytest.mark.parametrize("encoding,decode", [("br", "brotli"), ("gzip", "gzip")])
def test_static_assets_are_compressed_and_decode_to_the_same_bytes(web, path, encoding, decode):
    import importlib

    raw = web.get(path).data
    res = web.get(path, headers={"Accept-Encoding": encoding})
    assert res.headers["Content-Encoding"] == encoding and len(res.data) < len(raw) * 0.8
    assert importlib.import_module(decode).decompress(res.data) == raw
    assert "Accept-Encoding" in res.headers["Vary"]


def test_unchanged_compressed_files_revalidate_with_304(web):
    first = web.get("/app.js", headers={"Accept-Encoding": "br"})
    again = web.get("/app.js", headers={"Accept-Encoding": "br", "If-None-Match": first.headers["ETag"]})
    assert again.status_code == 304 and again.data == b""


def test_api_json_is_never_compressed(web):
    res = web.get("/api/health", headers={"Accept-Encoding": "br, gzip"})
    assert "Content-Encoding" not in res.headers
    from backend.api import app

    assert "application/json" not in app.config["COMPRESS_MIMETYPES"]
    assert "text/event-stream" not in app.config["COMPRESS_MIMETYPES"]


def test_particle_data_loads_on_demand_and_is_skipped_for_save_data():
    mind = (ROOT / "UI and UX" / "ex" / "mind.js").read_text(encoding="utf-8")
    assert "from './mind-data.js'" not in mind and "import('./mind-data.js')" in mind
    assert "saveData" in mind


def test_removed_images_are_gone_and_not_routed(web):
    for path in ("/study-hero.jpg", "/pixel-hand.png"):
        assert web.get(path).status_code == 404, path


def test_rejected_adapters_load_only_when_benchmarking():
    script = (ROOT / "deploy" / "home-pc" / "start-models.ps1").read_text(encoding="utf-8")
    for folder in ("gemma-v3", "gemma-v4", "humex-debugger", "humex-debugger-v2"):
        lines = [ln for ln in script.splitlines() if f"LLM\\{folder}\\" in ln and "+=" in ln]
        assert lines and all("$loadCandidates" in ln for ln in lines), folder
