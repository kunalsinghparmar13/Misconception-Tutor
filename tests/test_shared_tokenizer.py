"""Adapters share one tokenizer.json per base model; loaders restore it from tokenizer.shared.json."""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from tutor_agents.shared_tokenizer import POINTER, ensure_tokenizer, shared_source

ROOT = Path(__file__).resolve().parents[1]


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_every_pointer_names_a_tracked_tokenizer_with_the_right_hash():
    pointers = sorted((ROOT / "LLM").glob("**/" + POINTER))
    assert {p.parent.name for p in pointers} >= {"LLM", "gemma-v3", "humex-v6"}
    for p in pointers:
        src = shared_source(p.parent)
        assert src and src.exists(), p
        assert _sha(src) == json.loads(p.read_text())["sha256"], p


def test_restored_copies_are_ignored_by_git():
    for p in (ROOT / "LLM").glob("**/" + POINTER):
        rel = (p.parent / "tokenizer.json").relative_to(ROOT).as_posix()
        out = subprocess.run(["git", "check-ignore", "-q", rel], cwd=ROOT)
        assert out.returncode == 0, f"{rel} is not in .gitignore"


def _adapter(tmp_path: Path, data: bytes = b'{"version": "1.0"}') -> tuple[Path, Path]:
    shared = tmp_path / "base" / "tokenizer.json"
    shared.parent.mkdir()
    shared.write_bytes(data)
    folder = tmp_path / "adapter"
    folder.mkdir()
    (folder / POINTER).write_text(json.dumps({"file": "../base/tokenizer.json", "sha256": _sha(shared)}))
    return shared, folder


def test_ensure_tokenizer_restores_the_shared_file(tmp_path):
    shared, folder = _adapter(tmp_path)
    assert ensure_tokenizer(folder)
    assert (folder / "tokenizer.json").read_bytes() == shared.read_bytes()
    assert ensure_tokenizer(folder)  # second call is a no-op


def test_ensure_tokenizer_refuses_a_different_file(tmp_path):
    shared, folder = _adapter(tmp_path)
    shared.write_bytes(b"something else")
    with pytest.raises(ValueError):
        ensure_tokenizer(folder)
    assert not (folder / "tokenizer.json").exists()


def test_folder_without_pointer_is_left_alone(tmp_path):
    assert ensure_tokenizer(tmp_path) is False
