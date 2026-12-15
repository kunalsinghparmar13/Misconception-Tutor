"""In-process generation backends for the fine-tuned adapters.

Two adapter families are supported, detected from the adapter's ``adapter_config.json``:

* **Qwen3.5-4B** (``LLM/humex``, the Humex tutor, the default when present). Uses the chat template saved
  with the adapter and Qwen's ``enable_thinking`` switch. Thinking is off for serving (``LLM_THINKING=0``)
  because the tutor's replies are short and spoken; any ``<think>`` block is stripped from the reply.
  A request can switch thinking on (the reviewer does): it thinks for at most ``LLM_THINK_BUDGET`` tokens.
* **Gemma 4 E4B** (``LLM/``, the earlier adapter). Mirrors ``tutor-project.ipynb`` exactly
  (``FastModel.from_pretrained`` + ``get_chat_template('gemma-4')``).

``UnslothBackend`` is tried first; ``PeftBackend`` is a plain transformers + peft fallback.
These classes need a CUDA GPU and are not exercised by the unit tests (the helpers are).
"""

from __future__ import annotations

import json
import os
import re
import time
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

try:  # imported as tutor_agents.backends or as a top-level module from LLM/tutor_agents
    from .shared_tokenizer import ensure_tokenizer
except ImportError:  # pragma: no cover
    from shared_tokenizer import ensure_tokenizer  # type: ignore[no-redef]

Message = Dict[str, str]

LLM_DIR = Path(__file__).resolve().parents[1]
HUMEX_DIR = LLM_DIR / "humex"
GEMMA_HUB_ID = "kunalsinghparmar/misconception-tutor-gemma4-e4b"


def _truthy(value: Optional[str], default: str = "0") -> bool:
    return str(value if value is not None else default).strip().lower() in {"1", "true", "yes", "on"}


def gpu_only() -> bool:
    """``LLM_REQUIRE_GPU`` (default on): the model must sit entirely on the GPU. Set it to 0 only to try the server
    on a machine without a GPU; answers on the CPU take minutes, which is worse than failing clearly."""
    return _truthy(os.getenv("LLM_REQUIRE_GPU"), "1")


def gpu_device_map() -> Any:
    """Where to put the weights. GPU-only puts every layer on GPU 0 (``{"": 0}``); ``"auto"`` would quietly move
    layers that do not fit to the CPU, which keeps the server up but makes every answer many times slower."""
    if gpu_only():
        return {"": int(os.getenv("LLM_GPU_INDEX", "0"))}
    return os.getenv("LLM_DEVICE_MAP", "auto")


def require_cuda() -> None:
    """Fail before loading if torch cannot see a GPU (wrong torch build, driver problem, CUDA_VISIBLE_DEVICES)."""
    if not gpu_only():
        return
    import torch

    if not torch.cuda.is_available():
        raise RuntimeError("No CUDA GPU is visible to torch, and LLM_REQUIRE_GPU is on, so the model will not load "
                           "on the CPU. Check the NVIDIA driver and that the CUDA build of torch is installed.")


def check_on_gpu(model: Any) -> None:
    """After loading: refuse to serve if any weight landed on the CPU or disk (offloaded because the GPU was full)."""
    if not gpu_only():
        return
    placed = set(str(v) for v in (getattr(model, "hf_device_map", None) or {}).values())
    off = sorted(d for d in placed if d in {"cpu", "disk"})
    if not off:
        try:
            off = sorted({p.device.type for p in model.parameters()} - {"cuda"})
        except Exception:  # noqa: BLE001
            off = []
    if off:
        raise RuntimeError(f"Part of the model was placed on {', '.join(off)} instead of the GPU (not enough free "
                           "GPU memory?). Stop other GPU programs or the other model server and start again.")


def adapter_location() -> str:
    """Local adapter folder or Hugging Face repo id holding the LoRA weights.

    Order: LLM_ADAPTER_PATH, LLM_ADAPTER_ID, then LLM/humex (Qwen, the Humex tutor), then LLM/ (Gemma)."""
    explicit = os.getenv("LLM_ADAPTER_PATH") or os.getenv("LLM_NOTEBOOK_ADAPTER_PATH")
    if explicit:
        return explicit
    hub_id = os.getenv("LLM_ADAPTER_ID")
    if hub_id:
        return hub_id
    if (HUMEX_DIR / "adapter_config.json").exists():
        return str(HUMEX_DIR)
    if (LLM_DIR / "adapter_config.json").exists():
        return str(LLM_DIR)
    return GEMMA_HUB_ID


def adapter_config(path: Optional[str] = None) -> Dict[str, Any]:
    """The adapter's PEFT config when it is a local folder (empty for a Hub id we have not downloaded)."""
    config = Path(path or adapter_location()) / "adapter_config.json"
    try:
        return json.loads(config.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def base_model_id(path: Optional[str] = None) -> str:
    return str(adapter_config(path).get("base_model_name_or_path") or "")


def model_family(path: Optional[str] = None) -> str:
    """'qwen' or 'gemma'. LLM_MODEL_FAMILY overrides; otherwise read from the adapter's base model."""
    forced = (os.getenv("LLM_MODEL_FAMILY") or "").strip().lower()
    if forced in {"qwen", "gemma"}:
        return forced
    hint = (base_model_id(path) or path or adapter_location()).lower()
    return "qwen" if "qwen" in hint else "gemma"


def default_model_name(path: Optional[str] = None) -> str:
    return "humex-qwen35-4b (fine-tuned)" if model_family(path) == "qwen" else "misconception-tutor-gemma4-e4b (fine-tuned)"


def thinking_enabled(override: Optional[bool] = None) -> bool:
    """Qwen's step-by-step <think> mode. A request can turn it on or off (``override``); otherwise ``LLM_THINKING``
    decides, off by default because it makes spoken replies much slower."""
    return bool(override) if override is not None else _truthy(os.getenv("LLM_THINKING"), "0")


def always_thinking_adapters() -> set:
    """``LLM_THINKING_ADAPTERS="solver"``: adapters that ALWAYS think, whatever a request asks. Humex v4 ("solver")
    solves and reviews, where thinking gave about +8 points on the benchmark; Humo's spoken coach (v6) stays fast."""
    return {a.strip() for a in os.getenv("LLM_THINKING_ADAPTERS", "").split(",") if a.strip()}


def template_kwargs(family: str, thinking: Optional[bool] = None) -> Dict[str, Any]:
    """Extra arguments for apply_chat_template. Qwen always gets enable_thinking; Gemma 4 only when a request
    explicitly asks (LLM_THINKING never turns it on), so a normal Gemma request builds the same prompt as before."""
    if family == "qwen":
        return {"enable_thinking": thinking_enabled(thinking)}
    return {"enable_thinking": True} if thinking is True else {}


_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL)
# Gemma 4 writes its reasoning as <|channel>thought ... <channel|> before the reply.
_GEMMA_THOUGHT = re.compile(r"<\|channel>.*?<channel\|>", re.DOTALL)


def strip_thinking(text: str) -> str:
    """Drop <think>...</think> reasoning so the learner only sees (and hears) the reply."""
    text = _GEMMA_THOUGHT.sub("", text or "")
    if "<|channel>" in text:          # Gemma ran out of tokens while still thinking: there is no reply to show
        text = text.split("<|channel>", 1)[0]
    text = _THINK_BLOCK.sub("", text)
    if "</think>" in text:            # the template opened <think> in the prompt, so only the close tag is generated
        text = text.split("</think>", 1)[1]
    elif "<think>" in text:           # ran out of tokens while still thinking: there is no reply to show
        text = text.split("<think>", 1)[0]
    return text.strip()


# A reply that runs past its end-of-turn marker starts writing the next turns itself. With special tokens skipped in
# decoding, those show up as a bare role name on its own line ("\nuser\n", "\nassistant\n").
_RUN_ON = re.compile(r"(<\|im_end\|>|<\|im_start\|>|<end_of_turn>|<start_of_turn>|<turn\|>|<\|turn>|\n\s*(user|assistant|model|system)\s*\n)",
                     re.IGNORECASE)


def trim_run_on(text: str) -> str:
    """Keep only the model's own turn: cut at the first end-of-turn marker or invented 'user'/'assistant' turn."""
    m = _RUN_ON.search(text or "")
    return (text[:m.start()] if m else text or "").strip()


_LOOPED_PHRASE = re.compile(r"(.{12,200}?)\1{3,}", re.DOTALL)


def _repeat_start(text: str) -> Optional[int]:
    """Where a reply starts repeating itself, or None. Two kinds of loop, both seen in the benchmark (82 of 400 Gemma
    replies): the same block of lines over and over (a whole answer, or one line 3+ times in a row), and one phrase
    repeated 4+ times inside a line. Blank lines are ignored, so a loop with spacing between copies still counts."""
    lines = [(m.start(), m.group().strip()) for m in re.finditer(r"[^\n]+", text or "") if m.group().strip()]
    cut: Optional[int] = None
    n = len(lines)
    for i in range(n):
        if cut is not None and lines[i][0] >= cut:
            break
        for k in range(1, (n - i) // 2 + 1):
            block = [t for _, t in lines[i:i + k]]
            if block != [t for _, t in lines[i + k:i + 2 * k]]:
                continue
            thrice = i + 3 * k <= n and block == [t for _, t in lines[i + 2 * k:i + 3 * k]]
            # A repeated block must be long enough not to be ordinary code ("return x" twice), unless it comes 3 times.
            if sum(len(t) for t in block) >= 24 or (thrice and len("".join(block)) >= 4):
                at = lines[i + k][0]
                cut = at if cut is None else min(cut, at)
                break
    for m in _LOOPED_PHRASE.finditer(text or ""):
        if len(set(m.group(1).strip())) > 2:           # "=====" or "-----" rules are not a loop
            at = m.start() + len(m.group(1))
            cut = at if cut is None else min(cut, at)
            break
    return cut


def cut_repeat(text: str) -> str:
    """Keep the reply up to where it starts looping (the first copy stays)."""
    at = _repeat_start(text)
    return (text if at is None else text[:at]).strip()


def _repeat_guard(tokenizer: Any, prompt_len: int, every: int = 16, window: int = 768) -> Any:
    """A transformers StoppingCriteria that ends generation as soon as the reply starts looping, instead of letting
    it run on to max_new_tokens or the time limit (the loop is cut off afterwards by ``cut_repeat``)."""
    import torch
    from transformers import StoppingCriteria  # type: ignore

    class RepeatGuard(StoppingCriteria):
        def __call__(self, input_ids: Any, scores: Any, **kwargs: Any) -> Any:
            produced = input_ids.shape[1] - prompt_len
            stop = False
            if produced >= 48 and produced % every == 0:
                tail = tokenizer.decode(input_ids[0, prompt_len:][-window:], skip_special_tokens=True)
                stop = _repeat_start(tail) is not None
            return torch.full((input_ids.shape[0],), stop, dtype=torch.bool, device=input_ids.device)

    return RepeatGuard()


def _think_budget_guard(tokenizer: Any, prompt_len: int, budget: int, every: int = 16) -> Any:
    """Stops Qwen once it has thought for ``budget`` tokens without closing </think>; the caller then closes the
    thinking itself and asks for the answer, so a long think can never use up the whole reply."""
    import torch
    from transformers import StoppingCriteria  # type: ignore

    class ThinkBudget(StoppingCriteria):
        def __call__(self, input_ids: Any, scores: Any, **kwargs: Any) -> Any:
            produced = input_ids.shape[1] - prompt_len
            stop = False
            if produced >= budget and produced % every == 0:
                stop = "</think>" not in tokenizer.decode(input_ids[0, prompt_len:], skip_special_tokens=False)
            return torch.full((input_ids.shape[0],), stop, dtype=torch.bool, device=input_ids.device)

    return ThinkBudget()


def cut_at_stop(text: str, stop: Optional[List[str]]) -> str:
    """OpenAI-style ``stop``: end the reply at the first stop string (the stop string itself is not returned)."""
    cuts = [text.find(s) for s in (stop or []) if s and s in text]
    return text[:min(cuts)] if cuts else text


def _stop_guard(tokenizer: Any, prompt_len: int, stop: List[str], window: int = 48) -> Any:
    """Ends generation once the reply contains one of the ``stop`` strings (checked on the last few tokens)."""
    import torch
    from transformers import StoppingCriteria  # type: ignore

    class StopStrings(StoppingCriteria):
        def __call__(self, input_ids: Any, scores: Any, **kwargs: Any) -> Any:
            tail = tokenizer.decode(input_ids[0, prompt_len:][-window:], skip_special_tokens=True)
            hit = any(s in tail for s in stop)
            return torch.full((input_ids.shape[0],), hit, dtype=torch.bool, device=input_ids.device)

    return StopStrings()


def extra_adapters(value: Optional[str] = None) -> Dict[str, str]:
    """``LLM_EXTRA_ADAPTERS="solver=LLM/humex,coach=LLM/humex-v6"``: more LoRA adapters on the same base model,
    picked per request (``"adapter": "solver"``). One base in GPU memory, a few hundred MB per extra adapter. This is
    how Humo can keep v6's coach voice while solving and reviewing with v4, which reasons better."""
    out: Dict[str, str] = {}
    for part in (value if value is not None else os.getenv("LLM_EXTRA_ADAPTERS", "")).split(","):
        name, _, path = part.partition("=")
        if name.strip() and path.strip():
            out[name.strip()] = path.strip()
    return out


def _resolve(path: str) -> str:
    """A repo-relative adapter folder (``LLM/humex``) or an absolute path / Hugging Face id."""
    candidate = LLM_DIR.parent / path
    return str(candidate) if not Path(path).is_absolute() and candidate.exists() else path


def repetition_penalty(family: str) -> float:
    """``LLM_REPETITION_PENALTY`` (1.0 = off, the default). The repeat guard already ends loops; a penalty also stops
    them starting, but it pushes down every token already used, including the brackets and indents code needs."""
    try:
        return max(1.0, float(os.getenv("LLM_REPETITION_PENALTY", "1.0")))
    except ValueError:
        return 1.0


def stop_token_ids(tokenizer: Any) -> List[int]:
    """Token ids that end a reply: the tokenizer's EOS plus the chat end-of-turn markers (Qwen <|im_end|>, Gemma
    <end_of_turn>, Gemma 4 <turn|>). Without these the model keeps going and writes the learner's next turn itself."""
    ids: List[int] = []
    eos = getattr(tokenizer, "eos_token_id", None)
    ids += eos if isinstance(eos, list) else ([eos] if eos is not None else [])
    for marker in ("<|im_end|>", "<end_of_turn>", "<turn|>", "<|endoftext|>"):
        try:
            tid = tokenizer.convert_tokens_to_ids(marker)
        except Exception:  # noqa: BLE001 - tokenizers without that token
            continue
        unk = getattr(tokenizer, "unk_token_id", None)
        if isinstance(tid, int) and tid >= 0 and tid != unk and tid not in ids:
            ids.append(tid)
    return ids


def _has_tokenizer(path: str) -> bool:
    return (Path(path) / "tokenizer_config.json").exists()


BASE_ADAPTER = "base"  # request name that switches all LoRA adapters off for one reply (see _generate_with_guards)


class _BaseBackend:
    name = "base"

    def __init__(self) -> None:
        self._lock = threading.Lock()  # one generation at a time on a single GPU
        self.family = "gemma"

    adapters: Dict[str, str] = {}

    def _generate(self, messages: List[Message], max_new_tokens: int, temperature: float, opts: Dict[str, Any]) -> str:
        raise NotImplementedError

    def generate(self, messages: List[Message], max_new_tokens: int = 512, temperature: float = 0.2,
                 thinking: Optional[bool] = None, stop: Optional[List[str]] = None,
                 adapter: Optional[str] = None) -> str:
        """``thinking``: Qwen reasons first (None = LLM_THINKING). ``stop``: strings that end the reply.
        ``adapter``: name of an extra adapter from LLM_EXTRA_ADAPTERS (unknown names use the main adapter)."""
        opts = {"thinking": thinking, "stop": [x for x in (stop or []) if x], "adapter": adapter}
        with self._lock:
            text = self._generate(messages, max_new_tokens, temperature, opts)
        return cut_repeat(cut_at_stop(trim_run_on(strip_thinking(text)), opts["stop"]))

    # ---- extra adapters (PEFT models: Unsloth and plain transformers) ----------------------------------------
    def _load_extra_adapters(self) -> None:
        self.adapters = {}
        for name, path in extra_adapters().items():
            try:
                self.model.load_adapter(_resolve(path), adapter_name=name)  # type: ignore[attr-defined]
                self.adapters[name] = path
                print(f"[adapters] loaded extra adapter '{name}' from {path}", flush=True)
            except Exception as exc:  # noqa: BLE001 - the main adapter still works
                print(f"[adapters] could not load '{name}' from {path}: {type(exc).__name__}: {exc}", flush=True)

    def _use_adapter(self, name: Optional[str]) -> str:
        """Switch to ``name`` if it was loaded; returns the adapter now active."""
        target = name if name in self.adapters else "default"
        if self.adapters:
            try:
                self.model.set_adapter(target)  # type: ignore[attr-defined]
            except Exception as exc:  # noqa: BLE001
                print(f"[adapters] could not switch to '{target}': {exc}", flush=True)
                return "default"
        return target

    def _encode(self, messages: List[Message], thinking: Optional[bool] = None) -> Dict[str, Any]:
        return self.tokenizer.apply_chat_template(  # type: ignore[attr-defined]
            messages,
            tokenize=True,
            add_generation_prompt=True,
            return_tensors="pt",
            return_dict=True,
            **template_kwargs(self.family, thinking),
        )

    def _sampling(self, temperature: float) -> Dict[str, Any]:
        kwargs: Dict[str, Any] = {"eos_token_id": stop_token_ids(self.tokenizer)}  # type: ignore[attr-defined]
        if temperature and temperature > 0:
            kwargs.update(do_sample=True, temperature=float(temperature), top_p=0.95)
        else:
            kwargs["do_sample"] = False
        penalty = repetition_penalty(self.family)
        if penalty > 1.0:
            kwargs["repetition_penalty"] = penalty
        return kwargs

    def _run(self, inputs: Dict[str, Any], max_new_tokens: int, temperature: float, guards: List[Any],
             extra: Optional[Dict[str, Any]] = None) -> Any:
        """One model.generate call; returns only the new token ids."""
        import torch
        from transformers import StoppingCriteriaList  # type: ignore

        prompt_len = inputs["input_ids"].shape[1]
        kwargs = {**self._sampling(temperature), **(extra or {}), "max_new_tokens": int(max_new_tokens),
                  "stopping_criteria": StoppingCriteriaList(guards)}
        with torch.inference_mode():
            output = self.model.generate(**inputs, **kwargs)  # type: ignore[attr-defined]
        return output[0][prompt_len:]

    def _generate_with_guards(self, messages: List[Message], max_new_tokens: int, temperature: float,
                              opts: Dict[str, Any], extra: Optional[Dict[str, Any]] = None) -> str:
        """Generate with the repeat guard; for Qwen with thinking on, think for at most ``LLM_THINK_BUDGET`` tokens,
        then close </think> and write the answer with the full ``max_new_tokens``.

        ``"adapter": "base"`` answers this one request with every LoRA switched off (the plain base model), for
        base-vs-fine-tuned comparisons. The adapters come back on as soon as the request ends, so the app, which
        never asks for "base", is not affected."""
        if opts.get("adapter") == BASE_ADAPTER and hasattr(self.model, "disable_adapter"):  # type: ignore[attr-defined]
            self._use_adapter(None)
            with self.model.disable_adapter():  # type: ignore[attr-defined]
                return self._guarded(messages, max_new_tokens, temperature, opts, extra, BASE_ADAPTER)
        active = self._use_adapter(opts.get("adapter"))
        try:
            return self._guarded(messages, max_new_tokens, temperature, opts, extra, active)
        finally:
            if active != "default":
                self._use_adapter(None)

    def _guarded(self, messages: List[Message], max_new_tokens: int, temperature: float, opts: Dict[str, Any],
                 extra: Optional[Dict[str, Any]], active: str) -> str:
        import torch

        thinking, stop = opts.get("thinking"), opts.get("stop") or []
        if active in always_thinking_adapters():
            thinking = True

        tok = self.tokenizer  # type: ignore[attr-defined]
        device = self.model.device  # type: ignore[attr-defined]
        inputs = self._encode(messages, thinking)
        inputs = {k: v.to(device) if hasattr(v, "to") else v for k, v in inputs.items()}
        prompt_len = inputs["input_ids"].shape[1]
        think = self.family == "qwen" and thinking_enabled(thinking)
        budget = int(os.getenv("LLM_THINK_BUDGET", "384")) if think else 0
        gemma_think = self.family == "gemma" and thinking is True
        if gemma_think:   # no forced close for Gemma: give it extra room to think, an unfinished think gives ""
            budget = int(os.getenv("LLM_GEMMA_THINK_BUDGET", "1536"))
        guards = [_repeat_guard(tok, prompt_len)] + ([_think_budget_guard(tok, prompt_len, budget)] if think else [])
        if stop and not think:   # while thinking, a stop string in the reasoning must not end the reply
            guards.append(_stop_guard(tok, prompt_len, stop))
        started = time.time()
        new = self._run(inputs, max_new_tokens + budget, temperature, guards, extra)
        text = tok.decode(new, skip_special_tokens=False)
        if think and "</think>" not in text:
            # Thinking hit its budget (or looped): close it and ask for the answer from what it has so far.
            close = tok("\n</think>\n\n", add_special_tokens=False, return_tensors="pt")["input_ids"].to(device)
            ids = torch.cat([inputs["input_ids"], new.unsqueeze(0), close], dim=1)
            follow = {"input_ids": ids, "attention_mask": torch.ones_like(ids)}
            if extra and "max_time" in extra:
                extra = {**extra, "max_time": max(5.0, extra["max_time"] - (time.time() - started))}
            answer_guards = [_repeat_guard(tok, ids.shape[1])] + ([_stop_guard(tok, ids.shape[1], stop)] if stop else [])
            answer = self._run(follow, max_new_tokens, temperature, answer_guards, extra)
            new = torch.cat([new, close[0], answer])
        secs = max(time.time() - started, 1e-6)
        self.last_stats = {"prompt_tokens": int(prompt_len), "new_tokens": int(len(new)), "seconds": round(secs, 2),
                           "tokens_per_second": round(len(new) / secs, 2), "thinking": think or gemma_think,
                           "adapter": active}
        print(f"[gen] {self.last_stats}", flush=True)
        if gemma_think:
            # Gemma's thought markers are special tokens: cut on them before special tokens are dropped.
            vocab = getattr(tok, "tokenizer", tok)   # Gemma 4 loads a processor that wraps the tokenizer
            close = vocab.convert_tokens_to_ids("<channel|>")
            ids = new.tolist()
            if close in ids:
                ids = ids[len(ids) - ids[::-1].index(close):]
            elif vocab.convert_tokens_to_ids("<|channel>") in ids:
                return ""
            return tok.decode(ids, skip_special_tokens=True).strip()
        # Keep special tokens out, but <think> tags are normal text for Qwen and are stripped in generate().
        return tok.decode(new, skip_special_tokens=True).strip()


class UnslothBackend(_BaseBackend):
    name = "unsloth"

    def __init__(self, path: Optional[str] = None, max_seq_length: int = 4096) -> None:
        super().__init__()
        from unsloth import FastModel  # type: ignore

        self.path = path or adapter_location()
        self.family = model_family(self.path)
        ensure_tokenizer(self.path)  # adapters share one tokenizer.json per base model (see shared_tokenizer.py)
        require_cuda()
        # 4-bit keeps the 4B model on a small free GPU; LLM_LOAD_4BIT=0 loads 16-bit (needs ~10 GB, slightly better).
        self.model, tokenizer = FastModel.from_pretrained(
            model_name=self.path,
            max_seq_length=max_seq_length,
            load_in_4bit=_truthy(os.getenv("LLM_LOAD_4BIT"), "1"),
            token=os.getenv("HF_TOKEN") or None,
            device_map=gpu_device_map(),
        )
        check_on_gpu(self.model)
        FastModel.for_inference(self.model)
        if self.family == "gemma":
            from unsloth.chat_templates import get_chat_template  # type: ignore

            self.tokenizer = get_chat_template(tokenizer, chat_template="gemma-4")
        else:
            # Qwen3.5 is a vision-language model: Unsloth may return a processor; the text tokenizer carries the
            # chat template that was saved with the adapter.
            self.tokenizer = getattr(tokenizer, "tokenizer", tokenizer)
        self._load_extra_adapters()

    def _generate(self, messages: List[Message], max_new_tokens: int, temperature: float, opts: Dict[str, Any]) -> str:
        # Hard stop so one slow call can never hold the GPU for minutes and queue everything behind it.
        extra = {"use_cache": True, "max_time": float(os.getenv("LLM_MAX_GEN_SECONDS", "90"))}
        return self._generate_with_guards(messages, max_new_tokens, temperature, opts, extra)


class PeftBackend(_BaseBackend):
    name = "peft"

    def __init__(self, path: Optional[str] = None) -> None:
        super().__init__()
        import torch
        from transformers import AutoTokenizer  # type: ignore

        self.path = path or adapter_location()
        self.family = model_family(self.path)
        ensure_tokenizer(self.path)
        token = os.getenv("HF_TOKEN") or None
        require_cuda()
        dtype = torch.bfloat16 if torch.cuda.is_available() and torch.cuda.is_bf16_supported() else (
            torch.float16 if torch.cuda.is_available() else "auto")
        common = {"token": token, "device_map": gpu_device_map(), "torch_dtype": dtype,
                  "low_cpu_mem_usage": True}
        if self.family == "qwen":
            from peft import PeftModel  # type: ignore
            from transformers import AutoModelForCausalLM, AutoModelForImageTextToText  # type: ignore

            base_id = base_model_id(self.path) or "unsloth/Qwen3.5-4B"
            try:  # Qwen3.5 checkpoints are vision-language models
                base = AutoModelForImageTextToText.from_pretrained(base_id, **common)
            except (ValueError, KeyError):
                base = AutoModelForCausalLM.from_pretrained(base_id, **common)
            self.model = PeftModel.from_pretrained(base, self.path, token=token)
            tok_source = self.path if _has_tokenizer(self.path) else base_id
        else:
            from peft import AutoPeftModelForCausalLM  # type: ignore

            self.model = AutoPeftModelForCausalLM.from_pretrained(self.path, **common)
            tok_source = self.path
        check_on_gpu(self.model)
        self.model.eval()
        self.tokenizer = AutoTokenizer.from_pretrained(tok_source, token=token)
        self._load_extra_adapters()

    def _generate(self, messages: List[Message], max_new_tokens: int, temperature: float, opts: Dict[str, Any]) -> str:
        return self._generate_with_guards(messages, max_new_tokens, temperature, opts)


def load_backend(kind: Optional[str] = None) -> _BaseBackend:
    """Load the adapter. ``LLM_GEN_BACKEND`` = ``unsloth`` (default, tries it first) or ``peft``."""
    kind = (kind or os.getenv("LLM_GEN_BACKEND") or "auto").lower()
    errors: List[str] = []
    if kind in {"auto", "unsloth"}:
        try:
            return UnslothBackend()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"unsloth: {type(exc).__name__}: {exc}")
            if kind == "unsloth":
                raise
    if kind in {"auto", "peft"}:
        try:
            return PeftBackend()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"peft: {type(exc).__name__}: {exc}")
    raise RuntimeError("; ".join(errors) or f"Unknown LLM_GEN_BACKEND '{kind}'")
