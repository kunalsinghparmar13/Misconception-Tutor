"""The model server must keep the whole model on the GPU and refuse to fall back to the CPU."""
import sys
import types

import pytest

from LLM.tutor_agents import backends


class _P:
    def __init__(self, kind):
        self.device = types.SimpleNamespace(type=kind)


class _Model:
    def __init__(self, kinds, device_map=None):
        self._kinds = kinds
        if device_map is not None:
            self.hf_device_map = device_map

    def parameters(self):
        return [_P(k) for k in self._kinds]


def test_device_map_is_gpu_zero_by_default(monkeypatch):
    monkeypatch.delenv("LLM_REQUIRE_GPU", raising=False)
    assert backends.gpu_device_map() == {"": 0}


def test_device_map_auto_only_when_gpu_not_required(monkeypatch):
    monkeypatch.setenv("LLM_REQUIRE_GPU", "0")
    monkeypatch.delenv("LLM_DEVICE_MAP", raising=False)
    assert backends.gpu_device_map() == "auto"


def test_rejects_layers_offloaded_to_cpu(monkeypatch):
    monkeypatch.delenv("LLM_REQUIRE_GPU", raising=False)
    with pytest.raises(RuntimeError, match="cpu"):
        backends.check_on_gpu(_Model(["cuda"], device_map={"layer.0": 0, "layer.30": "cpu"}))
    with pytest.raises(RuntimeError, match="cpu"):
        backends.check_on_gpu(_Model(["cuda", "cpu"]))


def test_accepts_model_fully_on_gpu(monkeypatch):
    monkeypatch.delenv("LLM_REQUIRE_GPU", raising=False)
    backends.check_on_gpu(_Model(["cuda", "cuda"], device_map={"": 0}))


def test_refuses_to_load_without_cuda(monkeypatch):
    monkeypatch.delenv("LLM_REQUIRE_GPU", raising=False)
    fake = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: False))
    monkeypatch.setitem(sys.modules, "torch", fake)
    with pytest.raises(RuntimeError, match="No CUDA GPU"):
        backends.require_cuda()
    monkeypatch.setenv("LLM_REQUIRE_GPU", "0")
    backends.require_cuda()  # allowed when explicitly switched off
