"""The training dataset is runtime data in data/ (git-ignored), seeded once from the tracked LLM/data copy."""
from __future__ import annotations

import subprocess
from pathlib import Path

import backend.llm_engine as eng

ROOT = Path(__file__).resolve().parents[1]


def test_runtime_dataset_lives_outside_tracked_files():
    assert eng.TRAINING_DATASET_PATH.parent == eng.DATA_DIR or "TUTOR_TRAINING_DIR" in __import__("os").environ
    rel = (eng.DATA_DIR / "continuous_training_dataset.jsonl").relative_to(ROOT).as_posix()
    assert subprocess.run(["git", "check-ignore", "-q", rel], cwd=ROOT).returncode == 0


def test_first_start_copies_the_legacy_history(tmp_path, monkeypatch):
    legacy = tmp_path / "legacy.jsonl"
    legacy.write_text('{"id": "old_1"}\n', encoding="utf-8")
    runtime = tmp_path / "data" / "continuous_training_dataset.jsonl"
    monkeypatch.setattr(eng, "TRAINING_DATA_DIR", runtime.parent)
    monkeypatch.setattr(eng, "TRAINING_DATASET_PATH", runtime)
    monkeypatch.setattr(eng, "LEGACY_DATASET_PATH", legacy)
    monkeypatch.setattr(eng, "DATA_DIR", tmp_path / "data")
    eng.llm_engine._init_storage()
    assert runtime.read_text(encoding="utf-8") == '{"id": "old_1"}\n'


def _dataset(tmp_path, monkeypatch):
    path = tmp_path / "continuous_training_dataset.jsonl"
    path.write_text('{"id": "a", "feedback": null}\n{"id": "b", "feedback": null}\nnot json\n', encoding="utf-8")
    monkeypatch.setattr(eng, "TRAINING_DATASET_PATH", path)
    return path


def test_feedback_update_rewrites_atomically_and_keeps_other_lines(tmp_path, monkeypatch):
    path = _dataset(tmp_path, monkeypatch)
    assert eng.llm_engine.update_sample_feedback("b", "helpful")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == '{"id": "a", "feedback": null}' and lines[2] == "not json"
    assert '"feedback": "helpful"' in lines[1]
    assert not list(tmp_path.glob("*.tmp"))


def test_a_crash_while_writing_leaves_the_old_dataset(tmp_path, monkeypatch):
    path = _dataset(tmp_path, monkeypatch)
    before = path.read_bytes()

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(eng.os, "fsync", boom)
    import pytest
    with pytest.raises(OSError):
        eng.llm_engine.update_sample_feedback("a", "unhelpful")
    assert path.read_bytes() == before
    assert not list(tmp_path.glob(".*.tmp"))
