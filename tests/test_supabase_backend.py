"""Supabase copy of learner data: who may call it with which key, payload shapes, and failing soft."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock, patch

import pytest

from backend import supabase_db
from backend.api import app

USER = str(uuid.uuid4())


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def _resp(status=200, body=None):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = body if body is not None else []
    r.text = ""
    return r


def test_supabase_configured():
    assert supabase_db.is_configured() is True


def test_learner_headers_need_a_token_and_never_use_the_secret_key(monkeypatch):
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "server-secret")
    assert supabase_db._user_headers(None) is None
    headers = supabase_db._user_headers("jwt-token-123")
    assert headers["Authorization"] == "Bearer jwt-token-123"
    assert "server-secret" not in str(headers)


def test_nothing_is_sent_without_a_learner_token(monkeypatch):
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "server-secret")
    with patch("requests.get") as get, patch("requests.delete") as delete, patch("requests.patch") as patch_:
        assert supabase_db.fetch_tutor_sessions(USER) is None
        assert supabase_db.fetch_tutor_session_by_id(USER) is None
        assert supabase_db.delete_tutor_session(USER) is False
        assert supabase_db.fetch_learner_notifications(USER) is None
        assert supabase_db.mark_notification_read("all", learner_id=USER) is False
    assert not get.called and not delete.called and not patch_.called


def test_sync_tutor_session_uses_the_learner_token():
    sid = str(uuid.uuid4())
    with patch("requests.post", return_value=_resp(201)) as post:
        res = supabase_db.sync_tutor_session({
            "id": sid, "learner_id": USER, "question": "Why is 1/2 + 1/3 not 2/5?", "subject": "Mathematics",
            "misconception": "Adding across", "result": {"explanation": "Find common denominator."},
        }, auth_token="fake_token")
    assert res == sid
    assert post.call_args[0][0].endswith("/rest/v1/tutor_sessions")
    assert post.call_args[1]["json"]["learner_id"] == USER
    assert post.call_args[1]["headers"]["Authorization"] == "Bearer fake_token"


def test_non_uuid_session_ids_are_not_sent():
    with patch("requests.post") as post:
        assert supabase_db.sync_tutor_session({"id": "sess_abc", "question": "q"}, auth_token="t") is None
    assert not post.called


def test_fetch_tutor_sessions_filters_cannot_be_injected():
    with patch("requests.get", return_value=_resp(200, [{"id": "s1"}])) as get:
        sessions = supabase_db.fetch_tutor_sessions(USER, limit=10, subject="Python",
                                                    search="x),learner_id.neq.(y", auth_token="tok")
    assert sessions == [{"id": "s1"}]
    or_filter = get.call_args[1]["params"]["or"]
    assert or_filter.count("(") == 1 and or_filter.count(")") == 1 and "," in or_filter
    assert "learner_id" not in or_filter.split(",")[0].split(".")[0]


def test_score_writes_need_the_server_key_and_a_real_user(monkeypatch):
    monkeypatch.delenv("SUPABASE_SECRET_KEY", raising=False)
    with patch("requests.post") as post:
        assert supabase_db.sync_bkt_state(USER, "M1_add_across", 0.85) is False
    assert not post.called

    monkeypatch.setenv("SUPABASE_SECRET_KEY", "server-secret")
    with patch("requests.post") as post:
        assert supabase_db.sync_bkt_state("anon_123", "M1_add_across", 0.85) is False  # dev learners stay local
    assert not post.called

    with patch("requests.post", return_value=_resp(201)) as post:
        assert supabase_db.sync_bkt_state(USER, "M1_add_across", 0.85) is True
        assert supabase_db.sync_practice_attempt({"learner_id": USER, "practice_id": "p", "correct": True,
                                                  "session_id": "not-a-uuid"}) is True
    bkt_payload, attempt_payload = (c[1]["json"] for c in post.call_args_list)
    assert bkt_payload["user_id"] == USER and bkt_payload["p_mastery"] == 0.85
    assert "session_id" not in attempt_payload  # the column is a uuid foreign key


def test_fetch_bkt_and_notifications_with_token():
    with patch("requests.get", return_value=_resp(200, [{"misc_id": "M1_add_across", "p_mastery": 0.85}])):
        assert supabase_db.fetch_bkt_masteries(USER, auth_token="tok") == {"M1_add_across": 0.85}
    notif = [{"id": "n1", "title": "t", "message": "m", "icon": "zap", "category": "practice",
              "read_status": False, "created_at": "2026-11-18T10:00:00Z"}]
    with patch("requests.get", return_value=_resp(200, notif)):
        out = supabase_db.fetch_learner_notifications(USER, auth_token="tok")
    assert out[0]["id"] == "n1" and out[0]["read"] is False
    with patch("requests.patch", return_value=_resp(204)) as patch_:
        assert supabase_db.mark_notification_read("n1", learner_id=USER, auth_token="tok") is True
    assert patch_.call_args[1]["params"] == {"learner_id": f"eq.{USER}", "id": "eq.n1"}


def test_network_failures_fall_back_to_local_data(client):
    """Supabase being down never breaks the app."""
    import requests

    boom = requests.ConnectionError("Network unreachable")
    with patch("requests.get", side_effect=boom), patch("requests.post", side_effect=boom):
        assert client.post("/api/learner/sessions", json={"question": "q?"}).status_code == 201
        res = client.get("/api/learner/sessions")
        assert res.status_code == 200 and len(res.get_json()["sessions"]) == 1
        assert client.get("/api/learner/dashboard").status_code == 200
        assert client.get("/api/notifications").status_code == 200
