"""Server-side answer keys for every problem the server hands out.

The browser only ever receives a problem's id and text. The expected answer, the grading rule and the
learner it was issued to stay here, so grading never trusts a value the browser sends, and one learner
can't submit against another learner's problem.

Keys live in the same SQLite database as the rest of the learner data, so they survive a restart.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

KEY_TTL = timedelta(days=7)


def init_table(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS answer_keys (
            id TEXT PRIMARY KEY,
            learner_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            solved INTEGER NOT NULL DEFAULT 0
        );
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_answer_keys_learner ON answer_keys(learner_id, created_at DESC);")


def issue(conn: sqlite3.Connection, learner_id: str, kind: str, payload: Dict[str, Any],
          key_id: Optional[str] = None) -> str:
    """Store the key for a problem issued to ``learner_id``; returns the problem id."""
    init_table(conn)
    key_id = key_id or f"{kind}_{uuid.uuid4().hex}"
    conn.execute(
        "INSERT INTO answer_keys (id, learner_id, kind, payload_json, created_at) VALUES (?, ?, ?, ?, ?)",
        (key_id, learner_id, kind, json.dumps(payload), datetime.now(timezone.utc).isoformat()),
    )
    return key_id


def fetch(conn: sqlite3.Connection, key_id: str, learner_id: str, kind: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The key, or None if it doesn't exist, expired, belongs to someone else, or is of another kind."""
    init_table(conn)
    row = conn.execute(
        "SELECT id, learner_id, kind, payload_json, created_at, attempts, solved FROM answer_keys WHERE id = ?",
        (str(key_id),),
    ).fetchone()
    if not row or row["learner_id"] != learner_id or (kind and row["kind"] != kind):
        return None
    created = datetime.fromisoformat(row["created_at"])
    if datetime.now(timezone.utc) - created > KEY_TTL:
        return None
    return {
        "id": row["id"],
        "kind": row["kind"],
        "attempts": int(row["attempts"]),
        "solved": bool(row["solved"]),
        **json.loads(row["payload_json"]),
    }


def record_attempt(conn: sqlite3.Connection, key_id: str, correct: bool) -> bool:
    """Count an attempt. Returns True only for the attempt that first solves the problem.

    The update is conditional, so two simultaneous correct submissions can't both count as first.
    """
    conn.execute("UPDATE answer_keys SET attempts = attempts + 1 WHERE id = ?", (key_id,))
    if not correct:
        return False
    cur = conn.execute("UPDATE answer_keys SET solved = 1 WHERE id = ? AND solved = 0", (key_id,))
    return cur.rowcount == 1
