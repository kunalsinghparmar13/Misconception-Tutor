"""Humex voice: Humo's reply as speech from ElevenLabs.

    POST /api/humex/tts          {text, language, tier, previous_text?, next_text?}  ->  audio/mpeg, streamed
    GET  /api/humex/voice-health is the voice configured on this server? (public, never calls ElevenLabs)

The ElevenLabs key stays on the server: the page never sees it. Set these environment variables:

    ELEVENLABS_API_KEY          required. Without it /tts answers 503 and the page uses the browser's voice.
    ELEVENLABS_VOICE_ID         the Humex voice (default: "Humo", designed with ElevenLabs Voice Design in the project's
                                ElevenLabs account, so it needs a key from that account). Built-in voices such as "Brian"
                                (nPczCjzI2devNBz1zQrb) work with any key. Library voices such as "Mayur"
                                (9IAi5SvX5bAamiDIdLdI) need a paid ElevenLabs plan: free keys get "paid_plan_required".
    ELEVENLABS_MODEL_FAST       short replies, lowest latency (default eleven_flash_v2_5).
    ELEVENLABS_MODEL_QUALITY    long explanations (default eleven_multilingual_v2).
    HUMEX_TTS_MAX_CONCURRENT    speech requests running at once (default 3).

The page asks for tier "fast" or "quality" once per reply, so one reply is never spoken by two models.
/tts is signed-in only (see backend/auth.py) and rate limited (see backend/security/middleware.py), so it
cannot be used to spend your ElevenLabs credits anonymously.
"""

from __future__ import annotations

import os
import threading
from typing import Any, Dict, Iterator, Optional, Tuple

from flask import Response, current_app, jsonify, request, stream_with_context

from backend.humex.config import _env
from backend.humex.routes import humex_bp
from backend.security.sanitizer import sanitize_input_text

DEFAULT_VOICE_ID = "9EoH9ooaSSC2JP4JQdwi"      # "Humo": young, friendly Indian tutor, made with Voice Design (free plan).
# A designed voice belongs to one ElevenLabs account: a key from another account gets "voice_not_found" and Humo falls
# back to the browser voice. Free fallbacks for any key: built-in "Brian" nPczCjzI2devNBz1zQrb.
# Library voices ("Mayur" 9IAi5SvX5bAamiDIdLdI, "Sid") need a paid plan.
DEFAULT_MODELS = {"fast": "eleven_flash_v2_5", "quality": "eleven_multilingual_v2"}
OUTPUT_FORMAT = "mp3_44100_64"                  # small and fast to decode; the voice is speech, not music
MAX_CHARS = 1000
MAX_CONTEXT_CHARS = 300
LANGUAGE_CODE_MODELS = {"eleven_flash_v2_5", "eleven_turbo_v2_5"}   # only these accept an explicit language_code
SPEAKER_BOOST_MODELS = {"eleven_multilingual_v2"}                    # use_speaker_boost exists only on this one


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _slots() -> threading.BoundedSemaphore:
    global _SLOTS
    if _SLOTS is None:
        try:
            limit = max(1, int(os.getenv("HUMEX_TTS_MAX_CONCURRENT", "3")))
        except ValueError:
            limit = 3
        _SLOTS = threading.BoundedSemaphore(limit)
    return _SLOTS


_SLOTS: Optional[threading.BoundedSemaphore] = None


def voice_settings(model_id: str) -> Dict[str, Any]:
    """Calm, steady and warm. Starting values, tune them by ear with the ELEVENLABS_* variables below."""
    settings: Dict[str, Any] = {
        "stability": _float_env("ELEVENLABS_STABILITY", 0.5),
        "similarity_boost": _float_env("ELEVENLABS_SIMILARITY", 0.8),
        "style": _float_env("ELEVENLABS_STYLE", 0.15),
        "speed": _float_env("ELEVENLABS_SPEED", 1.0),
    }
    if model_id in SPEAKER_BOOST_MODELS:
        settings["use_speaker_boost"] = True
    return settings


def parse_tts_request(body: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[Any, int]]]:
    text = sanitize_input_text(str(body.get("text", "")).strip(), max_length=MAX_CHARS)
    if not text:
        return None, (jsonify({"error": "Nothing to speak."}), 400)
    tier = "quality" if body.get("tier") == "quality" else "fast"
    language = str(body.get("language", "auto")).lower().split("-")[0]
    if language not in ("hi", "en"):
        language = "auto"                       # "auto" and Hinglish: let the model read the words as written
    return {
        "text": text,
        "tier": tier,
        "language": language,
        "previous_text": sanitize_input_text(str(body.get("previous_text", "")), max_length=MAX_CONTEXT_CHARS) or None,
        "next_text": sanitize_input_text(str(body.get("next_text", "")), max_length=MAX_CONTEXT_CHARS) or None,
    }, None


def _client():
    from elevenlabs.client import ElevenLabs   # imported late so the backend still starts without the SDK
    return ElevenLabs(api_key=_env("ELEVENLABS_API_KEY"), timeout=60)


@humex_bp.get("/voice-health")
def voice_health():
    """Is speech configured here? Only checks the environment; it never calls ElevenLabs or spends credits."""
    return jsonify({
        "service": "humex-voice",
        "provider": "elevenlabs",
        "ready": bool(_env("ELEVENLABS_API_KEY")),
        "models": {tier: _env(f"ELEVENLABS_MODEL_{tier.upper()}") or model for tier, model in DEFAULT_MODELS.items()},
    })


@humex_bp.post("/tts")
def tts():
    """Stream one piece of Humo's reply as speech. The page plays it and falls back to the browser voice on any error."""
    if not _env("ELEVENLABS_API_KEY"):
        return jsonify({"error": "Humo's studio voice isn't set up on this server.", "status": "voice_unavailable"}), 503
    data, error = parse_tts_request(request.get_json(silent=True) or {})
    if error:
        return error

    model_id = _env(f"ELEVENLABS_MODEL_{data['tier'].upper()}") or DEFAULT_MODELS[data["tier"]]
    options: Dict[str, Any] = {
        "text": data["text"],
        "model_id": model_id,
        "output_format": OUTPUT_FORMAT,
        "voice_settings": voice_settings(model_id),
    }
    if data["language"] != "auto" and model_id in LANGUAGE_CODE_MODELS:
        options["language_code"] = data["language"]
    if data["previous_text"]:
        options["previous_text"] = data["previous_text"]
    if data["next_text"]:
        options["next_text"] = data["next_text"]

    if not _slots().acquire(blocking=False):
        return jsonify({"error": "Humo's voice is busy. Please retry in a moment.", "status": "voice_busy"}), 429
    try:
        from elevenlabs import VoiceSettings
        options["voice_settings"] = VoiceSettings(**options["voice_settings"])
        stream: Iterator[bytes] = iter(_client().text_to_speech.stream(_env("ELEVENLABS_VOICE_ID") or DEFAULT_VOICE_ID, **options))
        first = next(stream, b"")               # pull the first bytes now so a bad key or limit becomes a proper error
    except Exception as exc:  # noqa: BLE001
        _slots().release()
        status = getattr(exc, "status_code", None)
        current_app.logger.warning("humex tts failed: %s (status %s)", type(exc).__name__, status)
        if status in (401, 403):
            return jsonify({"error": "The studio voice key was rejected.", "status": "voice_unauthorized"}), 502
        if status == 429:
            return jsonify({"error": "The studio voice is rate limited right now.", "status": "voice_rate_limited"}), 429
        return jsonify({"error": "The studio voice is unavailable.", "status": "voice_unavailable"}), 502
    if not first:
        _slots().release()
        return jsonify({"error": "The studio voice returned no audio.", "status": "voice_unavailable"}), 502

    def body() -> Iterator[bytes]:
        try:
            yield first
            for chunk in stream:
                if chunk:
                    yield chunk
        finally:
            _slots().release()

    return Response(stream_with_context(body()), mimetype="audio/mpeg",
                    headers={"Cache-Control": "no-store", "X-Humex-Voice-Model": model_id})
