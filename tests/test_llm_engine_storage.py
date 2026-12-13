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
