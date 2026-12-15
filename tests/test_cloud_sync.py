"""Learner data survives a wiped disk: SQLite changes are pushed to Supabase learner_records and restored on the
learner's first request after a fresh start (backend/cloud_sync.py). Supabase is an in-memory fake here."""
from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any, Dict, List

import pytest
import requests

from backend import answer_keys, auth, backend_code, cloud_sync, gamification

ALICE = str(uuid.uuid4())
BOB = str(uuid.uuid4())


class FakeSupabase:
    """Just enough PostgREST for learner_records: upsert on (user_id, kind, record_key), filtered paged reads."""

    def __init__(self):
        self.rows: Dict[tuple, Dict[str, Any]] = {}
        self.posts: List[Dict[str, Any]] = []
        self.fail = False

    class _Res:
        def __init__(self, code, body=None):
            self.status_code, self._body, self.text = code, body, json.dumps(body)

        def json(self):
            return self._body

    def post(self, url, json=None, params=None, headers=None, timeout=None, **_):
        if not url.endswith("/learner_records"):
            return self._Res(201, [])  # other server writes (bkt_states, practice_attempts): not under test
        if self.fail:
            return self._Res(503, {"message": "down"})
        assert headers["apikey"] == "sb_secret_test" and "merge-duplicates" in headers["Prefer"]
        assert params == {"on_conflict": "user_id,kind,record_key"}
        self.posts.append({"count": len(json)})
        for rec in json:
            self.rows[(rec["user_id"], rec["kind"], rec["record_key"])] = rec
        return self._Res(201)

    def get(self, url, params=None, headers=None, timeout=None, **_):
        if not url.endswith("/learner_records"):
            return self._Res(200, [])
        if self.fail:
            return self._Res(503, {"message": "down"})
        user = params["user_id"].removeprefix("eq.")
        live = sorted((r for r in self.rows.values() if r["user_id"] == user and not r["deleted"]),
                      key=lambda r: (r["kind"], r["record_key"]))
        start, size = int(params["offset"]), int(params["limit"])
        return self._Res(200, [{k: r[k] for k in ("kind", "record_key", "payload")} for r in live[start:start + size]])


@pytest.fixture()
def cloud(monkeypatch, tmp_path):
    fake = FakeSupabase()
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_test")
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setattr(requests, "post", fake.post)
    monkeypatch.setattr(requests, "get", fake.get)
    monkeypatch.setattr(cloud_sync, "_hydrated", set())
    monkeypatch.setattr(cloud_sync, "_failed_at", {})
    state = {"n": 0}

    def fresh_disk():
        """A restart on a free host: a brand-new SQLite file and a new process (empty in-memory caches)."""
        state["n"] += 1
        path = str(tmp_path / f"disk{state['n']}.db")
        monkeypatch.setattr(backend_code, "DEFAULT_DB_PATH", path)
        cloud_sync._hydrated.clear()
        backend_code.init_db()
        return path

    fake.fresh_disk = fresh_disk
    fresh_disk()
    return fake


def _activity(learner: str) -> Dict[str, Any]:
    """Real writes through the app's own functions: graded answers, practice, XP, streak, challenge, explain-back,
    sessions (one deleted), notifications and an issued answer key."""
    backend_code.log_attempt_db(learner, "s1", "p1", "M1_add_across", "2/7", 0, "M1_add_across", 0.9)
    backend_code.log_attempt_db(learner, "s1", "p2", "M1_add_across", "5/6", 1, None, 0.9)
    backend_code.log_practice_attempt(learner, "s1", "pr1", "Mathematics", "M1_add_across", True)
    keep = backend_code.save_tutor_session(learner, "What is 1/2 + 1/3?", result={"answer": "5/6"})
    gone = backend_code.save_tutor_session(learner, "delete me", result={})
    backend_code.delete_tutor_session(gone, learner)
    backend_code.add_notification(learner, "Welcome", "Hi", notif_id=f"welcome-{learner}")
    conn = backend_code.get_connection()
    with conn:
        gamification.award_xp(conn, learner, "practice_correct", is_correct=True, idempotency_key="k1")
        gamification.record_active_day(conn, learner)
        gamification.save_explain_back(conn, learner, "M1_add_across", "I added the bottoms.", 2, "Close")
        key = answer_keys.issue(conn, learner, "practice", {"answer": "5/6"})
    conn.close()
    return {"session": keep, "deleted_session": gone, "key": key}


def _snapshot(learner: str) -> Dict[str, Any]:
    conn = backend_code.get_connection()
    try:
        out = {"xp": gamification.get_xp_profile(conn, learner)["total_xp"],
               "streak": gamification.get_streak(conn, learner)["current_streak"],
               "explain": [(r["misconception"], r["stars"]) for r in gamification.get_explain_back_history(conn, learner)]}
        for table in cloud_sync.TABLES:
            out[table] = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE learner_id = ?", (learner,)).fetchone()[0]
    finally:
        conn.close()
    out["mastery"] = backend_code.get_bkt_masteries(learner)
    return out


def test_everything_a_learner_did_survives_a_wiped_disk(cloud):
    ids = _activity(ALICE)
    before = _snapshot(ALICE)
    assert before["xp"] > 0 and before["attempts"] == 2 and before["tutor_sessions"] == 1
    assert cloud_sync.flush() > 0

    cloud.fresh_disk()
    assert _snapshot(ALICE)["attempts"] == 0  # the restart lost everything locally
    restored = cloud_sync.ensure_hydrated(ALICE)
    assert restored and _snapshot(ALICE) == before

    conn = backend_code.get_connection()
    assert answer_keys.fetch(conn, ids["key"], ALICE)["answer"] == "5/6"  # grading still works after a restart
    sessions = {r[0] for r in conn.execute("SELECT id FROM tutor_sessions WHERE learner_id = ?", (ALICE,))}
    conn.close()
    assert sessions == {ids["session"]}  # the deleted session stays deleted


def test_restored_rows_are_not_sent_back_and_new_work_is(cloud):
    _activity(ALICE)
    cloud_sync.flush()
    stored = dict(cloud.rows)
    cloud.fresh_disk()
    cloud_sync.ensure_hydrated(ALICE)
    assert cloud_sync.flush() == 0  # restoring queued nothing

    backend_code.log_attempt_db(ALICE, "s2", "p9", "M1_add_across", "1/2", 1, None, 0.9)
    assert cloud_sync.flush() >= 2  # the new attempt and the mastery it changed
    new_attempts = [k for k in cloud.rows if k[1] == "attempts" and k not in stored]
    assert len(new_attempts) == 1 and all(v == cloud.rows[k] for k, v in stored.items() if k[1] == "attempts")

    # A second restart brings back old and new work together, with no duplicates.
    cloud.fresh_disk()
    cloud_sync.ensure_hydrated(ALICE)
    assert _snapshot(ALICE)["attempts"] == 3


def test_learners_are_restored_separately(cloud):
    _activity(ALICE)
    _activity(BOB)
    cloud_sync.flush()
    cloud.fresh_disk()
    cloud_sync.ensure_hydrated(BOB)
    assert _snapshot(BOB)["attempts"] == 2 and _snapshot(ALICE)["attempts"] == 0
    assert cloud_sync.ensure_hydrated(BOB) is None  # only once per fresh disk


def test_anonymous_learners_never_leave_the_server(cloud):
    backend_code.log_attempt_db("anon_1234abcd", "s1", "p1", "M1_add_across", "1/2", 1, None, 0.9)
    conn = backend_code.get_connection()
    assert conn.execute("SELECT COUNT(*) FROM cloud_outbox").fetchone()[0] == 0
    conn.close()
    assert cloud_sync.flush() == 0 and cloud.rows == {}
    assert cloud_sync.ensure_hydrated("anon_1234abcd") is None


def test_a_failed_push_is_retried_and_nothing_is_lost(cloud):
    _activity(ALICE)
    cloud.fail = True
    assert cloud_sync.flush() == 0 and cloud.rows == {}
    cloud.fail = False
    assert cloud_sync.flush() > 0
    cloud.fresh_disk()
    cloud_sync.ensure_hydrated(ALICE)
    assert _snapshot(ALICE)["attempts"] == 2


def test_restore_failure_refuses_the_request_instead_of_overwriting_saved_progress(cloud, monkeypatch):
    from backend.api import app

    _activity(ALICE)
    cloud_sync.flush()
    saved_xp = next(r for k, r in cloud.rows.items() if k[1] == "learner_xp")["payload"]["total_xp"]
    cloud.fresh_disk()
    cloud.fail = True
    monkeypatch.setenv("AUTH_REQUIRED", "1")
    monkeypatch.setattr(auth, "verify_token", lambda t: {"id": ALICE} if t == "alice" else None)
    app.config["TESTING"] = True
    with app.test_client() as c:
        res = c.get("/api/gamification/profile", headers={"Authorization": "Bearer alice"})
        assert res.status_code == 503 and res.get_json()["status"] == "restoring"
        conn = backend_code.get_connection()
        assert conn.execute("SELECT COUNT(*) FROM learner_xp").fetchone()[0] == 0  # nothing new was built
        conn.close()
        cloud.fail = False
        with pytest.raises(cloud_sync.RestoreUnavailable):
            cloud_sync.ensure_hydrated(ALICE)  # a short wait before retrying, so Supabase is not hammered
        monkeypatch.setattr(cloud_sync, "_failed_at", {})
        res = c.get("/api/gamification/profile", headers={"Authorization": "Bearer alice"})
    assert res.status_code == 200 and res.get_json()["xp"]["total_xp"] == saved_xp


def test_rows_from_before_the_feature_are_sent_once(cloud, tmp_path, monkeypatch):
    path = str(tmp_path / "old.db")
    monkeypatch.setattr(backend_code, "DEFAULT_DB_PATH", path)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE xp_log (id INTEGER PRIMARY KEY AUTOINCREMENT, learner_id TEXT NOT NULL, action TEXT "
                 "NOT NULL, xp_earned INTEGER NOT NULL, bonus_xp INTEGER NOT NULL DEFAULT 0, detail TEXT, ts TEXT NOT NULL)")
    conn.execute("INSERT INTO xp_log (learner_id, action, xp_earned, ts) VALUES (?, 'old', 5, '2026-12-01')", (ALICE,))
    conn.execute("INSERT INTO xp_log (learner_id, action, xp_earned, ts) VALUES ('anon_x', 'old', 5, '2026-12-01')")
    conn.commit()
    conn.close()
    backend_code.init_db()  # installs capture and queues the existing signed-in rows
    backend_code.init_db()  # ...only once
    assert cloud_sync.flush() == 1 and [k[1] for k in cloud.rows] == ["xp_log"]


def test_restore_pages_through_large_histories(cloud, monkeypatch):
    monkeypatch.setattr(cloud_sync, "PAGE", 3)
    for i in range(10):
        backend_code.log_attempt_db(ALICE, "s1", f"p{i}", "M1_add_across", "1/2", i % 2, None, 0.9)
    cloud_sync.flush()
    cloud.fresh_disk()
    cloud_sync.ensure_hydrated(ALICE)
    assert _snapshot(ALICE)["attempts"] == 10


def test_restore_uses_the_verified_learner_id_not_the_stored_one(cloud):
    cloud.rows[(ALICE, "learner_xp", ALICE)] = {
        "user_id": ALICE, "kind": "learner_xp", "record_key": ALICE, "deleted": False,
        "payload": {"learner_id": BOB, "total_xp": 999, "combo_count": 0, "total_actions": 1}}
    cloud_sync.ensure_hydrated(ALICE)
    conn = backend_code.get_connection()
    rows = conn.execute("SELECT learner_id, total_xp FROM learner_xp").fetchall()
    conn.close()
    assert [tuple(r) for r in rows] == [(ALICE, 999)]


def test_without_the_secret_key_nothing_is_sent_and_the_outbox_stays_empty(cloud, monkeypatch):
    monkeypatch.delenv("SUPABASE_SECRET_KEY")
    _activity(ALICE)
    assert cloud_sync.flush() == 0 and cloud.rows == {}
    conn = backend_code.get_connection()
    assert conn.execute("SELECT COUNT(*) FROM cloud_outbox").fetchone()[0] == 0
    conn.close()


def test_first_signed_in_request_restores_before_the_route_reads(cloud, monkeypatch):
    from backend.api import app

    _activity(ALICE)
    cloud_sync.flush()
    cloud.fresh_disk()
    monkeypatch.setenv("AUTH_REQUIRED", "1")
    monkeypatch.setattr(auth, "verify_token", lambda t: {"id": ALICE} if t == "alice" else None)
    app.config["TESTING"] = True
    with app.test_client() as c:
        res = c.get("/api/gamification/profile", headers={"Authorization": "Bearer alice"})
    assert res.status_code == 200, res.get_data(as_text=True)[:200]
    profile = res.get_json()
    assert profile["xp"]["total_xp"] > 0 and profile["streak"]["current_streak"] >= 1


def test_capture_triggers_cover_every_synced_table(cloud):
    conn = sqlite3.connect(backend_code.DEFAULT_DB_PATH)
    triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")}
    conn.close()
    for table in cloud_sync.TABLES:
        assert {f"cloud_{table}_insert", f"cloud_{table}_update", f"cloud_{table}_delete"} <= triggers, table
