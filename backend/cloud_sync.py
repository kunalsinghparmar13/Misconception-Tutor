"""Keep signed-in learners' data when the server's disk is wiped (free hosts restart with an empty SQLite file).

SQLite stays the store every route reads and writes. On top of it:

* **Capture.** Triggers on each learner table write the rowid of every inserted or updated row (and the key of
  every deleted one) to ``cloud_outbox``, but only for signed-in learners (UUID ids). Nothing in the route code
  changes, so no write can be forgotten.
* **Push.** A background thread sends the outbox to Supabase ``learner_records`` with the secret key, in batches,
  and deletes the entries that were stored. A failed push leaves them for the next try.
* **Restore.** On a learner's first request after the file was wiped (no ``cloud_hydrated`` row for them), their
  records are read back from Supabase and inserted into SQLite inside one transaction, with capture muted so
  restored rows are not sent back.

``learner_records`` is server-only (see the 20261216 migration): it holds handed-out answer keys, so learners
can never read it. Without ``SUPABASE_SECRET_KEY`` nothing is sent and the outbox is simply emptied.
"""
from __future__ import annotations

import atexit
import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

import requests

from backend import supabase_db

log = logging.getLogger("misconception_tutor.cloud_sync")

# table -> key columns. None = append-only table with an AUTOINCREMENT id (key: "<instance>:<rowid>").
TABLES: Dict[str, Optional[Tuple[str, ...]]] = {
    "attempts": None,
    "practice_attempts": None,
    "xp_log": None,
    "explain_back": None,
    "bkt_states": ("misc_id",),
    "tutor_sessions": ("id",),
    "learner_notifications": ("id",),
    "learner_xp": ("learner_id",),
    "xp_awards_seen": ("idem_key",),
    "streak_data": ("learner_id",),
    "streak_calendar": ("active_date",),
    "daily_challenges": ("challenge_date",),
    "answer_keys": ("id",),
}
REMOTE_TABLE = "learner_records"
BATCH = 200
PAGE = 1000
_TIMEOUT = 10.0
_RETRY_HYDRATE_AFTER = 5.0
_SIGNED_IN = "length(NEW.learner_id) = 36 AND NEW.learner_id GLOB '[0-9a-fA-F]*-*-*-*-*'"
_SIGNED_IN_OLD = _SIGNED_IN.replace("NEW.", "OLD.")
_NOT_MUTED = "NOT EXISTS (SELECT 1 FROM cloud_sync_mute)"


# --------------------------------------------------------------------------------------------- local schema

def install(conn: sqlite3.Connection) -> None:
    """Create the outbox and the capture triggers (idempotent). Call after the learner tables exist."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS cloud_outbox (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            tbl TEXT NOT NULL,
            row_id INTEGER,
            key_json TEXT,
            op TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cloud_sync_mute (on_flag INTEGER);
        CREATE TABLE IF NOT EXISTS cloud_hydrated (learner_id TEXT PRIMARY KEY, ts TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS cloud_sync_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
    """)
    conn.execute("INSERT OR IGNORE INTO cloud_sync_meta (k, v) VALUES ('instance', ?)", (uuid.uuid4().hex[:12],))
    existing = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not conn.execute("SELECT 1 FROM cloud_sync_meta WHERE k = 'backfilled'").fetchone():
        # A database that already had learners before this feature: queue their rows once. (A fresh disk is empty.)
        for table in TABLES:
            if table in existing:
                conn.execute(f"INSERT INTO cloud_outbox (tbl, row_id, op) SELECT '{table}', rowid, 'upsert' "
                             f"FROM {table} WHERE {_SIGNED_IN.replace('NEW.', '')}")
        conn.execute("INSERT INTO cloud_sync_meta (k, v) VALUES ('backfilled', '1')")
    for table, keys in TABLES.items():
        if table not in existing:
            continue
        for event in ("INSERT", "UPDATE"):
            conn.execute(f"""
                CREATE TRIGGER IF NOT EXISTS cloud_{table}_{event.lower()} AFTER {event} ON {table}
                WHEN {_SIGNED_IN} AND {_NOT_MUTED}
                BEGIN INSERT INTO cloud_outbox (tbl, row_id, op) VALUES ('{table}', NEW.rowid, 'upsert'); END;
            """)
        cols = ("learner_id",) + tuple(k for k in (keys or ()) if k != "learner_id")
        key_json = "json_object(" + ", ".join(f"'{c}', OLD.{c}" for c in cols) + ")"
        conn.execute(f"""
            CREATE TRIGGER IF NOT EXISTS cloud_{table}_delete AFTER DELETE ON {table}
            WHEN {_SIGNED_IN_OLD} AND {_NOT_MUTED}
            BEGIN INSERT INTO cloud_outbox (tbl, row_id, key_json, op)
                  VALUES ('{table}', OLD.rowid, {key_json}, 'delete'); END;
        """)
    conn.commit()


def _connect(db_path: Optional[str]) -> sqlite3.Connection:
    from backend import backend_code

    return backend_code.get_connection(db_path)


def _instance(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT v FROM cloud_sync_meta WHERE k = 'instance'").fetchone()
    return row[0] if row else "local"


def _record_key(table: str, row: Dict[str, Any], rowid: int, instance: str) -> str:
    keys = TABLES[table]
    if keys is None:
        return f"{instance}:{rowid}"
    return "|".join(str(row.get(k, "")) for k in keys)


def configured() -> bool:
    return supabase_db._service_headers() is not None


# --------------------------------------------------------------------------------------------- push

def flush(db_path: Optional[str] = None, max_batches: int = 50) -> int:
    """Send pending changes to Supabase. Returns how many records were stored."""
    conn = _connect(db_path)
    try:
        install(conn)
        if not configured():
            conn.execute("DELETE FROM cloud_outbox")  # nowhere to send them; don't let the table grow
            conn.commit()
            return 0
        headers = dict(supabase_db._service_headers() or {})
        headers["Prefer"] = "resolution=merge-duplicates,return=minimal"
        instance, sent = _instance(conn), 0
        for _ in range(max_batches):
            entries = conn.execute(
                "SELECT seq, tbl, row_id, key_json, op FROM cloud_outbox ORDER BY seq LIMIT ?", (BATCH,)).fetchall()
            if not entries:
                break
            records: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
            for seq, table, rowid, key_json, op in entries:
                if table not in TABLES:
                    continue
                if op == "delete":
                    row = json.loads(key_json or "{}")
                    payload: Dict[str, Any] = {}
                    deleted = True
                else:
                    found = conn.execute(f"SELECT * FROM {table} WHERE rowid = ?", (rowid,)).fetchone()
                    if found is None:
                        continue  # deleted since; its delete entry follows
                    row = dict(found)
                    payload, deleted = row, False
                user = str(row.get("learner_id") or "")
                if not supabase_db._is_uuid(user):
                    continue
                key = _record_key(table, row, rowid, instance)
                records[(user, table, key)] = {"user_id": user, "kind": table, "record_key": key,
                                               "payload": payload, "deleted": deleted,
                                               "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            if records:
                res = requests.post(supabase_db._url(REMOTE_TABLE), params={"on_conflict": "user_id,kind,record_key"},
                                    json=list(records.values()), headers=headers, timeout=_TIMEOUT)
                if res.status_code not in (200, 201, 204):
                    log.warning("Learner data push failed (HTTP %s): %s", res.status_code, res.text[:200])
                    return sent
                sent += len(records)
            conn.execute("DELETE FROM cloud_outbox WHERE seq <= ?", (entries[-1][0],))
            conn.commit()
        return sent
    except requests.RequestException as exc:
        log.info("Learner data push will be retried: %s", exc)
        return 0
    finally:
        conn.close()


# --------------------------------------------------------------------------------------------- restore

_hydrated: set = set()
_failed_at: Dict[str, float] = {}
_locks: Dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _fetch(user_id: str) -> List[Dict[str, Any]]:
    headers = supabase_db._service_headers() or {}
    rows: List[Dict[str, Any]] = []
    while True:
        res = requests.get(supabase_db._url(REMOTE_TABLE), headers=headers, timeout=_TIMEOUT, params={
            "select": "kind,record_key,payload", "user_id": f"eq.{user_id}", "deleted": "eq.false",
            "order": "kind,record_key", "limit": str(PAGE), "offset": str(len(rows))})
        if res.status_code != 200:
            raise RuntimeError(f"HTTP {res.status_code}: {res.text[:200]}")
        page = res.json()
        rows.extend(page)
        if len(page) < PAGE:
            return rows


def _restore(conn: sqlite3.Connection, user_id: str, records: Iterable[Dict[str, Any]]) -> int:
    columns = {t: [r[1] for r in conn.execute(f"PRAGMA table_info({t})")] for t in TABLES}
    restored = 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("INSERT INTO cloud_sync_mute (on_flag) VALUES (1)")
        for rec in records:
            table, payload = rec.get("kind"), rec.get("payload") or {}
            if table not in TABLES or not columns.get(table) or not isinstance(payload, dict):
                continue
            payload = {**payload, "learner_id": user_id}  # never trust the stored id over the verified one
            keep = [c for c in columns[table] if c in payload and not (TABLES[table] is None and c == "id")]
            placeholders = ", ".join("?" for _ in keep)
            conn.execute(f"INSERT OR IGNORE INTO {table} ({', '.join(keep)}) VALUES ({placeholders})",
                         [payload[c] for c in keep])
            restored += 1
        conn.execute("DELETE FROM cloud_sync_mute")
        conn.execute("INSERT OR REPLACE INTO cloud_hydrated (learner_id, ts) VALUES (?, ?)",
                     (user_id, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return restored


class RestoreUnavailable(RuntimeError):
    """The learner's saved data could not be read back yet. Serving the request would build new progress on an
    empty file and, once pushed, overwrite what was saved (XP totals, streaks), so the caller should refuse it."""


def ensure_hydrated(user_id: str, db_path: Optional[str] = None) -> Optional[int]:
    """Reload a signed-in learner's records into a wiped SQLite file, once. Returns rows restored, or None when
    nothing had to be done. Raises RestoreUnavailable when Supabase could not be read."""
    if not supabase_db._is_uuid(user_id) or not configured():
        return None
    cache_key = f"{db_path or ''}|{user_id}"
    if cache_key in _hydrated:
        return None
    if time.time() - _failed_at.get(cache_key, 0.0) < _RETRY_HYDRATE_AFTER:
        raise RestoreUnavailable("waiting before the next try")
    with _locks_guard:
        lock = _locks.setdefault(cache_key, threading.Lock())
    with lock:
        if cache_key in _hydrated:
            return None
        conn = _connect(db_path)
        try:
            install(conn)
            if conn.execute("SELECT 1 FROM cloud_hydrated WHERE learner_id = ?", (user_id,)).fetchone():
                _hydrated.add(cache_key)
                return None
            records = _fetch(user_id)
            restored = _restore(conn, user_id, records)
            _hydrated.add(cache_key)
            if restored:
                log.info("Restored %d saved rows for a learner after a fresh start", restored)
            return restored
        except Exception as exc:
            _failed_at[cache_key] = time.time()
            log.warning("Could not restore a learner's saved data yet: %s", exc)
            raise RestoreUnavailable(str(exc)) from exc
        finally:
            conn.close()


# --------------------------------------------------------------------------------------------- background push

_wake = threading.Event()
_worker: Optional[threading.Thread] = None
_worker_guard = threading.Lock()


def background_enabled() -> bool:
    return os.getenv("CLOUD_SYNC_BACKGROUND", "1") != "0"


def _run() -> None:
    delay = 2.0
    while True:
        _wake.wait(timeout=30.0)
        _wake.clear()
        time.sleep(1.0)  # let a burst of writes from one request land in one batch
        try:
            flush()
            delay = 2.0
        except Exception as exc:  # never let the worker die
            log.warning("Learner data push error: %s", exc)
            time.sleep(delay)
            delay = min(delay * 2, 300.0)


def kick() -> None:
    """Ask the background thread to push soon (called after each request that could have written)."""
    global _worker
    if not background_enabled() or not configured():
        return
    if _worker is None:
        with _worker_guard:
            if _worker is None:
                _worker = threading.Thread(target=_run, name="cloud-sync", daemon=True)
                _worker.start()
                atexit.register(lambda: flush())
    _wake.set()
