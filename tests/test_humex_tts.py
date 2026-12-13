"""Humex studio voice route (backend/humex/tts.py), with ElevenLabs replaced by a fake client.

These tests check OUR route: validation, model/tier choice, language codes, error mapping, auth and that the key
never leaves the server. They do not call ElevenLabs, so they say nothing about how the real voice sounds.
"""

import pytest

from backend.api import app
from backend.humex import tts


class FakeApiError(Exception):
    def __init__(self, status_code):
        super().__init__(f"status {status_code}")
        self.status_code = status_code


class FakeTTS:
    def __init__(self, chunks=(b"ID3", b"audio", b"bytes"), error=None):
        self.chunks, self.error, self.calls = list(chunks), error, []

    def stream(self, voice_id, **options):
        self.calls.append((voice_id, options))
        if self.error:
            raise self.error
        return iter(self.chunks)


class FakeClient:
    def __init__(self, fake):
        self.text_to_speech = fake


@pytest.fixture
def client():
    app.config["TESTING"] = True
    return app.test_client()


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for name in ("ELEVENLABS_API_KEY", "ELEVENLABS_VOICE_ID", "ELEVENLABS_MODEL_FAST", "ELEVENLABS_MODEL_QUALITY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AUTH_REQUIRED", "0")                    # sign-in is on by default; one test turns it back on
    monkeypatch.setattr(tts, "_SLOTS", None)
    # The rate limiter is process-wide and /tts shares the heavy-endpoint budget with chat: give every test its own
    # empty history (restored afterwards) so these tests cannot use up the budget of tests that run after them.
    from backend.security.middleware import rate_limiter
    monkeypatch.setattr(rate_limiter, "_heavy_history", {})
    monkeypatch.setattr(rate_limiter, "_history", {})


def configured(monkeypatch, fake):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk_test_secret_value")
    monkeypatch.setattr(tts, "_client", lambda: FakeClient(fake))
    return fake


def test_without_a_key_speech_is_unavailable_and_health_says_so(client):
    assert client.get("/api/humex/voice-health").get_json()["ready"] is False
    reply = client.post("/api/humex/tts", json={"text": "Namaste"})
    assert reply.status_code == 503 and reply.get_json()["status"] == "voice_unavailable"


def test_health_is_public_and_never_contains_the_key(client, monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk_test_secret_value")
    monkeypatch.setenv("AUTH_REQUIRED", "1")
    reply = client.get("/api/humex/voice-health")
    assert reply.status_code == 200 and reply.get_json()["ready"] is True
    assert "sk_test_secret_value" not in reply.get_data(as_text=True)


def test_speech_requires_sign_in_when_auth_is_on(client, monkeypatch):
    configured(monkeypatch, FakeTTS())
    monkeypatch.setenv("AUTH_REQUIRED", "1")
    assert client.post("/api/humex/tts", json={"text": "hi"}).status_code == 401


def test_streams_audio_with_the_humex_voice_and_fast_model(client, monkeypatch):
    fake = configured(monkeypatch, FakeTTS())
    reply = client.post("/api/humex/tts", json={"text": "Namaste! Main Humex hoon.", "tier": "fast", "language": "hi-IN"})
    assert reply.status_code == 200 and reply.mimetype == "audio/mpeg"
    assert reply.get_data() == b"ID3audiobytes"
    voice_id, options = fake.calls[0]
    assert voice_id == tts.DEFAULT_VOICE_ID
    assert options["model_id"] == "eleven_flash_v2_5" and options["language_code"] == "hi"
    assert options["voice_settings"].stability == 0.5 and options["output_format"] == tts.OUTPUT_FORMAT
    assert "sk_test_secret_value" not in reply.get_data(as_text=True)


def test_quality_tier_uses_multilingual_v2_without_language_code(client, monkeypatch):
    fake = configured(monkeypatch, FakeTTS())
    client.post("/api/humex/tts", json={"text": "A long explanation. " * 20, "tier": "quality", "language": "hi"})
    _, options = fake.calls[0]
    assert options["model_id"] == "eleven_multilingual_v2"
    assert "language_code" not in options                      # multilingual_v2 rejects it
    assert options["voice_settings"].use_speaker_boost is True


@pytest.mark.parametrize("language", ["auto", "hinglish", "", "xx"])
def test_auto_and_hinglish_send_no_language_code(client, monkeypatch, language):
    fake = configured(monkeypatch, FakeTTS())
    client.post("/api/humex/tts", json={"text": "Achha, samajhte hain.", "tier": "fast", "language": language})
    assert "language_code" not in fake.calls[0][1]


def test_voice_and_models_can_be_set_from_the_environment(client, monkeypatch):
    fake = configured(monkeypatch, FakeTTS())
    monkeypatch.setenv("ELEVENLABS_VOICE_ID", "voice_from_env")
    monkeypatch.setenv("ELEVENLABS_MODEL_FAST", "eleven_turbo_v2_5")
    client.post("/api/humex/tts", json={"text": "hello", "tier": "fast", "language": "en"})
    voice_id, options = fake.calls[0]
    assert voice_id == "voice_from_env" and options["model_id"] == "eleven_turbo_v2_5" and options["language_code"] == "en"


def test_neighbouring_text_is_passed_for_a_steady_voice_between_chunks(client, monkeypatch):
    fake = configured(monkeypatch, FakeTTS())
    client.post("/api/humex/tts", json={"text": "Second.", "previous_text": "First.", "next_text": "Third."})
    options = fake.calls[0][1]
    assert options["previous_text"] == "First." and options["next_text"] == "Third."


def test_empty_or_oversized_text(client, monkeypatch):
    fake = configured(monkeypatch, FakeTTS())
    assert client.post("/api/humex/tts", json={"text": "   "}).status_code == 400
    client.post("/api/humex/tts", json={"text": "a" * 5000})
    assert len(fake.calls[0][1]["text"]) <= tts.MAX_CHARS


@pytest.mark.parametrize("upstream,status,label", [(401, 502, "voice_unauthorized"), (403, 502, "voice_unauthorized"),
                                                   (429, 429, "voice_rate_limited"), (500, 502, "voice_unavailable")])
def test_elevenlabs_errors_become_clear_statuses(client, monkeypatch, upstream, status, label):
    configured(monkeypatch, FakeTTS(error=FakeApiError(upstream)))
    reply = client.post("/api/humex/tts", json={"text": "hello"})
    assert reply.status_code == status and reply.get_json()["status"] == label
    assert "sk_test_secret_value" not in reply.get_data(as_text=True)


def test_empty_audio_is_an_error_and_the_slot_is_released(client, monkeypatch):
    configured(monkeypatch, FakeTTS(chunks=()))
    assert client.post("/api/humex/tts", json={"text": "hello"}).status_code == 502
    monkeypatch.setattr(tts, "_client", lambda: FakeClient(FakeTTS()))
    for _ in range(6):                                          # more requests than slots: none may be stuck
        assert client.post("/api/humex/tts", json={"text": "again"}).status_code == 200
