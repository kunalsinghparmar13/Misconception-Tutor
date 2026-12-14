"""Supabase copy of each signed-in learner's data (PostgREST).

Two kinds of call, never mixed:

* Learner calls use the learner's own access token with the public key, so Supabase's Row Level Security
  decides what they may read or change. Nothing is sent without a token: an unsigned request can never
  reach another learner's rows through this module.
* Server-authoritative writes (mastery, graded practice, notifications) use SUPABASE_SECRET_KEY. Learners
  can't write those tables themselves (see the 20261210 RLS migration), so scores can't be edited from the
  browser. These writes always carry the verified user's id, and are skipped when the key isn't set.

SQLite stays the primary store, so every function here fails soft: it logs and returns None/False.
"""

from __future__ import annotations

import logging
import os
import re
import uuid
from typing import Any, Dict, List, Optional

import requests

from backend import auth

log = logging.getLogger("misconception_tutor.supabase_db")
_TIMEOUT = 5.0


def is_configured() -> bool:
    return bool(auth.supabase_url() and auth.publishable_key())


def _is_uuid(value: Any) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, TypeError):
        return False


def _user_headers(auth_token: Optional[str]) -> Optional[Dict[str, str]]:
    if not auth_token or not is_configured():
        return None
    return {
        "apikey": auth.publishable_key(),
        "Authorization": f"Bearer {auth_token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Prefer": "return=representation",
    }


def _service_headers() -> Optional[Dict[str, str]]:
    key = os.getenv("SUPABASE_SECRET_KEY", "").strip()
    if not key or not auth.supabase_url():
        return None
    return {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Prefer": "return=minimal, resolution=merge-duplicates",
    }


def _url(table: str) -> str:
    return f"{auth.supabase_url()}/rest/v1/{table}"


def _safe_term(text: str) -> str:
    """A search term with PostgREST filter syntax removed, so it can't add filters of its own."""
    return re.sub(r"[^\w\s\-']", " ", text, flags=re.UNICODE).strip()[:80]


# ------------------------------------------------------------------------------ tutor sessions (learner token)

def sync_tutor_session(session_data: Dict[str, Any], auth_token: Optional[str] = None) -> Optional[str]:
    headers = _user_headers(auth_token)
    sid = session_data.get("id")
    if not headers or not _is_uuid(sid):
        return None
    result = session_data.get("result")
    payload: Dict[str, Any] = {
        "id": str(sid),
        "learner_id": str(session_data.get("learner_id") or ""),
        "question": str(session_data.get("question") or "")[:4000],
        "subject": str(session_data.get("subject") or "Mathematics")[:100],
        "misconception": session_data.get("misconception"),
        "result": result if isinstance(result, (dict, list)) else {"text": str(result)},
    }
    try:
        res = requests.post(_url("tutor_sessions"), json=payload, params={"on_conflict": "id"},
                            headers={**headers, "Prefer": "return=minimal, resolution=merge-duplicates"}, timeout=_TIMEOUT)
        if res.status_code in (200, 201, 204):
            return str(sid)
        log.warning("Supabase sync_tutor_session HTTP %s: %s", res.status_code, res.text[:200])
    except requests.RequestException as exc:
        log.info("Supabase sync_tutor_session failed (kept locally): %s", exc)
    return None


def fetch_tutor_sessions(learner_id: str, limit: int = 50, subject: Optional[str] = None,
                         search: Optional[str] = None, auth_token: Optional[str] = None) -> Optional[List[Dict[str, Any]]]:
    headers = _user_headers(auth_token)
    if not headers:
        return None
    params: Dict[str, str] = {
        "select": "id,learner_id,question,subject,misconception,created_at",
        "order": "created_at.desc",
        "limit": str(int(limit)),
    }
    if subject and subject.lower() != "all":
        params["subject"] = f"ilike.{_safe_term(subject)}"
    term = _safe_term(search or "")
    if term:
        params["or"] = f"(question.ilike.*{term}*,misconception.ilike.*{term}*)"
    try:
        res = requests.get(_url("tutor_sessions"), params=params, headers=headers, timeout=_TIMEOUT)
        if res.status_code == 200 and isinstance(res.json(), list):
            return res.json()
        log.warning("Supabase fetch_tutor_sessions HTTP %s: %s", res.status_code, res.text[:200])
    except (requests.RequestException, ValueError) as exc:
        log.info("Supabase fetch_tutor_sessions failed: %s", exc)
    return None


def fetch_tutor_session_by_id(session_id: str, auth_token: Optional[str] = None) -> Optional[Dict[str, Any]]:
    headers = _user_headers(auth_token)
    if not headers or not _is_uuid(session_id):
        return None
    try:
        res = requests.get(_url("tutor_sessions"), params={"id": f"eq.{session_id}", "select": "*"},
                           headers=headers, timeout=_TIMEOUT)
        rows = res.json() if res.status_code == 200 else None
        if isinstance(rows, list) and rows:
            row = rows[0]
            return {
                "id": row.get("id"), "learner_id": row.get("learner_id") or row.get("user_id"),
                "question": row.get("question"), "subject": row.get("subject"),
                "misconception": row.get("misconception"), "result": row.get("result") or {},
                "created_at": row.get("created_at"),
            }
    except (requests.RequestException, ValueError) as exc:
        log.info("Supabase fetch_tutor_session_by_id failed: %s", exc)
    return None


def delete_tutor_session(session_id: str, auth_token: Optional[str] = None) -> bool:
    """Row Level Security limits the delete to the token owner's own row."""
    headers = _user_headers(auth_token)
    if not headers or not _is_uuid(session_id):
        return False
    try:
        res = requests.delete(_url("tutor_sessions"), params={"id": f"eq.{session_id}"}, headers=headers, timeout=_TIMEOUT)
        return res.status_code == 200 and bool(res.json())
    except (requests.RequestException, ValueError) as exc:
        log.info("Supabase delete_tutor_session failed: %s", exc)
        return False


# ------------------------------------------------------------------------------ server-authoritative writes

def _server_upsert(table: str, payload: Dict[str, Any], on_conflict: Optional[str] = None) -> bool:
    headers = _service_headers()
    if not headers or not _is_uuid(payload.get("user_id")):
        return False  # anonymous development learners and unconfigured servers stay local
    try:
        params = {"on_conflict": on_conflict} if on_conflict else None
        res = requests.post(_url(table), json=payload, params=params, headers=headers, timeout=_TIMEOUT)
        if res.status_code in (200, 201, 204):
            return True
        log.warning("Supabase %s write HTTP %s: %s", table, res.status_code, res.text[:200])
    except requests.RequestException as exc:
        log.info("Supabase %s write failed (kept locally): %s", table, exc)
    return False


def sync_bkt_state(learner_id: str, misc_id: str, p_mastery: float, last_updated: Optional[str] = None,
                   auth_token: Optional[str] = None) -> bool:
    payload = {"learner_id": str(learner_id), "user_id": str(learner_id), "misc_id": misc_id,
               "p_mastery": float(p_mastery)}
    if last_updated:
        payload["last_updated"] = last_updated
    return _server_upsert("bkt_states", payload, on_conflict="learner_id,misc_id")


def sync_practice_attempt(attempt_data: Dict[str, Any], auth_token: Optional[str] = None) -> bool:
    learner = str(attempt_data.get("learner_id") or "")
    payload: Dict[str, Any] = {
        "learner_id": learner, "user_id": learner,
        "practice_id": str(attempt_data.get("practice_id") or "")[:200],
        "subject": str(attempt_data.get("subject") or "Mathematics")[:100],
        "misconception": attempt_data.get("misconception"),
        "correct": bool(attempt_data.get("correct")),
        "answer": str(attempt_data.get("answer") or "")[:4000],
    }
    if attempt_data.get("set_id"):
        payload["set_id"] = str(attempt_data["set_id"])[:100]
    if _is_uuid(attempt_data.get("session_id")):
        payload["session_id"] = str(attempt_data["session_id"])
    return _server_upsert("practice_attempts", payload)


# ------------------------------------------------------------------------------ reads with the learner's token

def fetch_bkt_masteries(learner_id: str, auth_token: Optional[str] = None) -> Optional[Dict[str, float]]:
    headers = _user_headers(auth_token)
    if not headers:
        return None
    try:
        res = requests.get(_url("bkt_states"), params={"select": "misc_id,p_mastery", "learner_id": f"eq.{learner_id}"},
                           headers=headers, timeout=_TIMEOUT)
        rows = res.json() if res.status_code == 200 else None
        if isinstance(rows, list) and rows:
            return {r["misc_id"]: float(r["p_mastery"]) for r in rows if r.get("misc_id") is not None}
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        log.info("Supabase fetch_bkt_masteries failed: %s", exc)
    return None


def fetch_practice_progress(learner_id: str, auth_token: Optional[str] = None) -> Optional[List[Dict[str, Any]]]:
    headers = _user_headers(auth_token)
    if not headers:
        return None
    try:
        res = requests.get(_url("practice_attempts"),
                           params={"select": "subject,misconception,correct", "learner_id": f"eq.{learner_id}"},
                           headers=headers, timeout=_TIMEOUT)
        if res.status_code == 200 and isinstance(res.json(), list):
            return res.json()
    except (requests.RequestException, ValueError) as exc:
        log.info("Supabase fetch_practice_progress failed: %s", exc)
    return None


def fetch_learner_notifications(learner_id: str, auth_token: Optional[str] = None) -> Optional[List[Dict[str, Any]]]:
    headers = _user_headers(auth_token)
    if not headers:
        return None
    try:
        res = requests.get(_url("learner_notifications"), params={
            "learner_id": f"eq.{learner_id}", "order": "created_at.desc", "limit": "20",
            "select": "id,title,message,icon,category,read_status,created_at",
        }, headers=headers, timeout=_TIMEOUT)
        rows = res.json() if res.status_code == 200 else None
        if isinstance(rows, list) and rows:
            return [{"id": r.get("id"), "title": r.get("title"), "message": r.get("message"),
                     "icon": r.get("icon") or "sparkles", "category": r.get("category") or "general",
                     "read": bool(r.get("read_status")), "created_at": r.get("created_at")} for r in rows]
    except (requests.RequestException, ValueError) as exc:
        log.info("Supabase fetch_learner_notifications failed: %s", exc)
    return None


def mark_notification_read(notif_id: str, learner_id: Optional[str] = None, auth_token: Optional[str] = None) -> bool:
    """Learners may flip read_status on their own notifications (RLS: update own, read_status only)."""
    headers = _user_headers(auth_token)
    if not headers or not learner_id:
        return False
    params: Dict[str, str] = {"learner_id": f"eq.{learner_id}"}
    if notif_id and notif_id != "all":
        params["id"] = f"eq.{notif_id}"
    try:
        res = requests.patch(_url("learner_notifications"), json={"read_status": True}, params=params,
                             headers=headers, timeout=_TIMEOUT)
        return res.status_code in (200, 204)
    except requests.RequestException as exc:
        log.info("Supabase mark_notification_read failed: %s", exc)
        return False
