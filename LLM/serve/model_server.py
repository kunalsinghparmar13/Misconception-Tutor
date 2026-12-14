"""OpenAI-compatible HTTP server for the fine-tuned adapter (Qwen3.5-4B in LLM/humex, or the earlier Gemma one).

Run this wherever a GPU is available (a free Kaggle/Colab notebook, Modal, your own machine):

    python LLM/serve/model_server.py            # loads the adapter, serves on :8001

then point the web app at it:

    LLM_BACKEND_URL=https://<your-tunnel-or-host>      LLM_BACKEND_TOKEN=<MODEL_SERVER_TOKEN>

Endpoints
    GET  /health                 liveness + whether the model is loaded
    GET  /v1/models              model list (OpenAI style)
    POST /v1/chat/completions    chat completion (non-streaming)

Environment
    MODEL_SERVER_TOKEN   if set, /v1/* require ``Authorization: Bearer <token>``
    LLM_ADAPTER_PATH     adapter folder or Hugging Face repo id (default: ``LLM/humex``, else ``LLM/``)
    LLM_THINKING=1       let Qwen think step by step before replying (slower; off by default). One request can
                         also ask for it: ``"chat_template_kwargs": {"enable_thinking": true}`` (the standard OpenAI-compatible field)
    LLM_THINK_BUDGET     most tokens Qwen may think before it must answer (default 384)
    LLM_REPETITION_PENALTY  1.0 = off (default); replies that loop are always stopped and cut anyway
    LLM_REQUIRE_GPU      1 (default): load every layer on the GPU, or refuse to start; 0 allows the CPU
    LLM_EXTRA_ADAPTERS   more adapters on the same base, chosen per request with ``"adapter": "<name>"``,
                         e.g. ``solver=LLM/humex`` next to the main LLM/humex-v6
Requests also accept the OpenAI ``stop`` field (up to 4 strings).
    LLM_GEN_BACKEND      ``unsloth`` (default, same stack as tutor-project.ipynb) or ``peft``
    MODEL_BACKEND=stub   skip loading; answer with a fixed string (to test networking only)
    PORT                 default 8001
"""

from __future__ import annotations

import hmac
import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from flask import Flask, Response, jsonify, request

LLM_DIR = Path(__file__).resolve().parents[1]
if str(LLM_DIR) not in sys.path:
    sys.path.insert(0, str(LLM_DIR))

MAX_TOKENS_CAP = 1024
KEEPALIVE_SECONDS = 15
MAX_PROMPT_CHARS = 24_000
ALLOWED_ROLES = {"system", "user", "assistant"}

app = Flask(__name__)
_state: Dict[str, Any] = {"backend": None, "error": None, "loading": False}
_state_lock = threading.Lock()
_queue_lock = threading.Lock()
# One generation at a time: model.generate is not thread-safe on one GPU. Running requests in parallel threads
# corrupted CUDA state ("illegal memory access") and hung the server with every slot taken ("Model is busy").
_gen_lock = threading.Lock()
_waiting = 0  # requests running or queued for the single GPU
MAX_WAITING = int(os.getenv("MODEL_MAX_QUEUE", "3"))


def model_name() -> str:
    if os.getenv("LLM_MODEL_NAME"):
        return os.environ["LLM_MODEL_NAME"]
    from tutor_agents.backends import default_model_name  # Qwen (LLM/humex) or Gemma, from the adapter config

    return default_model_name().replace(" (fine-tuned)", "")


class _StubBackend:
    name = "stub"

    def generate(self, messages: List[Dict[str, str]], max_new_tokens: int = 64, temperature: float = 0.0,
                 **options: Any) -> str:
        return "stub reply: the model server is reachable, but no model is loaded (MODEL_BACKEND=stub)."


def load_model() -> None:
    """Load the adapter once (blocking). Safe to call several times."""
    with _state_lock:
        if _state["backend"] is not None:
            return
        _state["loading"] = True
    try:
        if os.getenv("MODEL_BACKEND", "").lower() == "stub":
            backend: Any = _StubBackend()
        else:
            from tutor_agents.backends import load_backend

            backend = load_backend()
        with _state_lock:
            _state.update(backend=backend, error=None)
    except Exception as exc:  # noqa: BLE001 - surface the reason via /health
        with _state_lock:
            _state["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        with _state_lock:
            _state["loading"] = False


def _model_info(backend: Any) -> Dict[str, Any]:
    """Where the model runs and whether the fine-tuned LoRA is attached (cheap; safe to call on every /health)."""
    info: Dict[str, Any] = {"adapter": None, "fine_tuned": False, "lora_layers": 0, "device": None,
                            "gpu": None, "gpu_memory_gb": None}
    info["adapters"] = sorted(getattr(backend, "adapters", {}) or {})
    model = getattr(backend, "model", None)
    if model is None:
        return info
    info["base_available"] = hasattr(model, "disable_adapter")  # "adapter": "base" = LoRA off for one request
    info["adapter"] = Path(str(getattr(backend, "path", ""))).name or None
    try:
        cached = _state.get("lora_layers")
        if cached is None:
            cached = sum(1 for name, _ in model.named_modules() if name.endswith("lora_A"))
            _state["lora_layers"] = cached
        info["lora_layers"] = cached
        info["fine_tuned"] = cached > 0
        info["device"] = str(next(model.parameters()).device)
        import torch

        if torch.cuda.is_available():
            info["gpu"] = torch.cuda.get_device_name(0)
            info["gpu_memory_gb"] = round(torch.cuda.memory_allocated(0) / 1024 ** 3, 2)
    except Exception as exc:  # noqa: BLE001 - health must never fail
        info["info_error"] = f"{type(exc).__name__}: {exc}"
    return info


def _authorized() -> bool:
    token = os.getenv("MODEL_SERVER_TOKEN", "").strip()
    if not token:
        return True
    header = request.headers.get("Authorization", "")
    supplied = header[7:].strip() if header.lower().startswith("bearer ") else request.headers.get("X-Admin-Token", "")
    return hmac.compare_digest(supplied.encode(), token.encode())


def _validate(payload: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not isinstance(payload, dict):
        return None, "JSON body required."
    messages = payload.get("messages")
    if not isinstance(messages, list) or not messages:
        return None, "'messages' must be a non-empty list."
    clean: List[Dict[str, str]] = []
    total = 0
    for m in messages:
        if not isinstance(m, dict) or m.get("role") not in ALLOWED_ROLES or not isinstance(m.get("content"), str):
            return None, "Each message needs a role (system/user/assistant) and string content."
        total += len(m["content"])
        clean.append({"role": m["role"], "content": m["content"]})
    if total > MAX_PROMPT_CHARS:
        return None, f"Prompt too long ({total} > {MAX_PROMPT_CHARS} characters)."
    try:
        max_tokens = max(1, min(int(payload.get("max_tokens") or 512), MAX_TOKENS_CAP))
        temperature = max(0.0, min(float(payload.get("temperature", 0.2)), 1.5))
    except (TypeError, ValueError):
        return None, "max_tokens must be an integer and temperature a number."
    kwargs = payload.get("chat_template_kwargs")
    thinking = kwargs.get("enable_thinking") if isinstance(kwargs, dict) else payload.get("enable_thinking")
    if thinking is not None and not isinstance(thinking, bool):
        return None, "enable_thinking must be true or false."
    stop = payload.get("stop")
    if isinstance(stop, str):
        stop = [stop]
    if stop is not None and (not isinstance(stop, list) or len(stop) > 4
                             or not all(isinstance(x, str) and 0 < len(x) <= 64 for x in stop)):
        return None, "stop must be a string or a list of up to 4 strings."
    adapter = payload.get("adapter")
    if adapter is not None and (not isinstance(adapter, str) or len(adapter) > 40):
        return None, "adapter must be a short name."
    return {"messages": clean, "max_tokens": max_tokens, "temperature": temperature, "thinking": thinking,
            "stop": stop, "adapter": adapter}, None


@app.get("/health")
@app.get("/api/health")
def health():
    with _state_lock:
        backend, error, loading = _state["backend"], _state["error"], _state["loading"]
    return jsonify({
        "status": "ok" if backend is not None else ("loading" if loading else "no_model"),
        "model_loaded": backend is not None,
        "model": model_name(),
        "backend": getattr(backend, "name", None),
        "error": error,
        **_model_info(backend),
    })


@app.get("/v1/models")
def models():
    if not _authorized():
        return jsonify({"error": "Unauthorized."}), 401
    return jsonify({"object": "list", "data": [{"id": model_name(), "object": "model"}]})


@app.post("/v1/chat/completions")
def chat_completions():
    if not _authorized():
        return jsonify({"error": "Unauthorized."}), 401
    params, problem = _validate(request.get_json(silent=True))
    if problem:
        return jsonify({"error": problem}), 400
    with _state_lock:
        backend = _state["backend"]
    if backend is None:
        return jsonify({"error": _state["error"] or "Model is not loaded yet."}), 503
    started = time.time()
    global _waiting
    with _queue_lock:
        if _waiting >= MAX_WAITING:
            return jsonify({"error": "Model is busy; try again in a moment."}), 503
        _waiting += 1

    def completion(text: str) -> Dict[str, Any]:
        return {
            "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
            "object": "chat.completion",
            "created": int(started),
            "model": model_name(),
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"latency_seconds": round(time.time() - started, 2)},
        }

    def run() -> Dict[str, Any]:
        global _waiting
        try:
            with _gen_lock:  # the others wait here, in order, instead of sharing the GPU
                extra = {k: params[k] for k in ("thinking", "stop", "adapter") if params[k] is not None}
                text = backend.generate(params["messages"], max_new_tokens=params["max_tokens"],
                                        temperature=params["temperature"], **extra)
        except Exception as exc:  # noqa: BLE001
            message = f"{type(exc).__name__}: {exc}"
            if "CUDA error" in message:
                # A CUDA fault leaves the GPU context broken: every later call fails. Exit so the service manager
                # (systemd Restart=always, or the restart loop in start-models.ps1) reloads the model cleanly.
                print(f"FATAL: {message.splitlines()[0]} -- restarting the model server", flush=True)
                threading.Timer(1.0, lambda: os._exit(3)).start()
            return {"error": f"Generation failed: {message}"}
        finally:
            with _queue_lock:
                _waiting -= 1
        return completion(text)

    if request.headers.get("X-Keepalive") != "1":
        body = run()
        return jsonify(body), (500 if "error" in body else 200)

    # Keep-alive mode: free tunnels (Cloudflare quick tunnels) drop requests that send no bytes for
    # ~100 s (HTTP 524). Write a space every few seconds while generating, then the JSON body;
    # leading whitespace is valid JSON. Errors arrive as {"error": ...} with status 200.
    result: Dict[str, Any] = {}
    worker = threading.Thread(target=lambda: result.update(run()), daemon=True)
    worker.start()

    def stream():
        yield " "
        while worker.is_alive():
            worker.join(timeout=KEEPALIVE_SECONDS)
            if worker.is_alive():
                yield " "
        yield json.dumps(result)

    return Response(stream(), mimetype="application/json", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def main() -> None:
    port = int(os.getenv("PORT", "8001"))
    print("Loading the fine-tuned model (this can take a few minutes)...", flush=True)
    load_model()
    info = _model_info(_state["backend"])
    print(f"Model ready on {info['device']} ({info['gpu'] or 'no GPU'}), adapter={info['adapter']}, "
          f"LoRA layers={info['lora_layers']}. Serving on 0.0.0.0:{port}", flush=True)
    if str(info["device"]).startswith("cpu"):
        # Only reachable with LLM_REQUIRE_GPU=0: by default the loader refuses to put the model on the CPU.
        print("WARNING: the model is on the CPU. Answers will be very slow; check that torch can see the GPU.", flush=True)
    app.run(host="0.0.0.0", port=port, threaded=True)


if __name__ == "__main__":
    main()
