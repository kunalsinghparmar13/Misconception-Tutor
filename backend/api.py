"""
================================================================================
AI That Teaches: Misconception Tutor — Unified Web API & Service Engine
Connects UI/UX, Cognitive Math Engine (backend_code.py), and LLM Training Pipeline.
Theme 5 · Problem 8: A Tutor That Finds the Real Reason You're Stuck
IIT Bombay Techfest (Perceptron Hackathon 2026)
================================================================================
"""

from __future__ import annotations

# First import on purpose: in production it switches LangSmith tracing off before the tutor graph loads.
import backend.security.tracing_guard  # noqa: F401
import csv
import io
import json
import os
import uuid
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from flask_compress import Compress
from flask import Flask, Response, abort, g, jsonify, request, send_from_directory, session, stream_with_context

from backend import answer_gate, answer_keys, auth, cloud_sync, diagnosis, explain_back, study, backend_code, gamification, practice_lab, training_store, indic_tutor
from backend.llm_engine import llm_engine, llm_only
from backend.security.guard import prompt_guard
from backend.security.sanitizer import (
    sanitize_input_text,
    sanitize_math_answer,
    sanitize_learner_id,
    sanitize_search_query,
    csv_safe,
    validate_file_upload,
)
from backend.security.middleware import register_security_middleware
from backend.memory.lifecycle import memory_lifecycle
from backend.practice import classify_misconception, generate_practice_set

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "LLM") not in __import__("sys").path:  # the 4-agent package lives in LLM/tutor_agents
    __import__("sys").path.insert(0, str(ROOT / "LLM"))
UI_DIR = ROOT / "UI and UX"
DATA_DIR = ROOT / "data"

auth.check_deployment_config()

app = Flask(__name__)
# Signs the anonymous-learner cookie used only when AUTH_REQUIRED=0 (offline development).
app.secret_key = os.getenv("SECRET_KEY") or os.urandom(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=os.getenv("APP_ENV", "").lower() == "production")

# Register ECC Enterprise Security Suite (Security Headers & Rate Limiting)
register_security_middleware(app)

# Humex backend (Humo, the 3D voice tutor): /api/humex/chat and /api/humex/health, see backend/humex/
from backend.humex import register as register_humex  # noqa: E402

register_humex(app)

# Initialize database tables on startup
backend_code.init_db()


class _StaticCompressCache:
    """Compressed copies of static files, kept per process (files only change with a new deploy, which starts a new
    process). Without this every page load would re-run brotli/gzip on ~2.5 MB, which is slow on a 0.1-CPU free
    host. Only paths outside /api/ are stored; everything else is compressed on the fly and not kept."""

    def __init__(self, max_items: int = 256):
        self._items: "OrderedDict[str, bytes]" = OrderedDict()
        self._max = max_items
        self._lock = threading.Lock()

    def get(self, key: str):
        with self._lock:
            return self._items.get(key)

    def set(self, key: str, value: bytes) -> None:
        if ";nocache:" in key:
            return
        with self._lock:
            self._items[key] = value
            self._items.move_to_end(key)
            while len(self._items) > self._max:
                self._items.popitem(last=False)


def _compress_cache_key(req) -> str:
    return f"nocache:{uuid.uuid4()}" if req.path.startswith("/api/") else req.full_path


# Text assets only: pages, scripts, styles, SVG and the 3D model. API JSON and the tutor's event stream
# (text/event-stream) are left alone: no BREACH-style mixing of secrets with reflected input, and the stream
# must flush as it is written.
app.config.update(
    COMPRESS_MIMETYPES=["text/html", "text/css", "text/javascript", "application/javascript", "image/svg+xml",
                        "model/gltf-binary"],
    COMPRESS_ALGORITHM=["br", "gzip"],
    COMPRESS_BR_LEVEL=5,       # each file is compressed once per process; 5 keeps that first hit short on a small CPU
    COMPRESS_LEVEL=6,
    COMPRESS_STREAMS=True,     # files are sent as streams; the tutor's text/event-stream is not in the list above
    COMPRESS_CACHE_BACKEND=_StaticCompressCache,
    COMPRESS_CACHE_KEY=_compress_cache_key,
)
Compress(app)


@app.before_request
def _match_compressed_etags():
    """Flask-Compress tags the ETag of a compressed file with the encoding ("abc:br"). Strip that tag from
    If-None-Match so the file's own ETag still matches and unchanged files answer 304 instead of 200."""
    header = request.environ.get("HTTP_IF_NONE_MATCH")
    if header and (':br"' in header or ':gzip"' in header):
        request.environ["HTTP_IF_NONE_MATCH"] = header.replace(':br"', '"').replace(':gzip"', '"')


_LONG_CACHE_PREFIXES = ("/vendor/",)  # file names carry the version, so they never change in place
_LONG_CACHE_SUFFIXES = (".glb", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".ico", ".woff2")


@app.after_request
def add_cache_headers(response):
    """API answers are never cached. Pages, scripts and styles are revalidated on every load (a cheap 304 when
    unchanged, so updates show at once). Images and 3D models, which rarely change, are cached for a day."""
    path = request.path
    if path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    elif path.lower().endswith(_LONG_CACHE_SUFFIXES) or path.startswith(_LONG_CACHE_PREFIXES):
        response.headers["Cache-Control"] = "public, max-age=86400"
    else:
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.before_request
def require_sign_in():
    """Every learner API route runs only for a signed-in Supabase user (see backend/auth.py)."""
    g.user = None
    if request.method == "OPTIONS" or not auth.is_protected(request.path):
        return None
    if not auth.auth_required():
        g.user = {"id": _anonymous_learner_id(), "anonymous": True}
        return None
    token = auth.bearer_token(request.headers.get("Authorization"))
    user = auth.verify_token(token) if token else None
    if not user:
        return jsonify({"error": "Please sign in to use the tutor.", "status": "unauthenticated"}), 401
    g.user = user
    # After a restart on a host that wipes its disk, put this learner's saved rows back before anything reads them.
    try:
        cloud_sync.ensure_hydrated(str(user.get("id") or ""))
    except cloud_sync.RestoreUnavailable:
        return jsonify({"error": "We're loading your saved progress. Please try again in a few seconds.",
                        "status": "restoring"}), 503
    return None


@app.after_request
def push_learner_changes(response):
    """Signed-in requests may have written learner rows; the background thread sends them to Supabase."""
    user = getattr(g, "user", None)
    if user and not user.get("anonymous"):
        cloud_sync.kick()
    return response


def _anonymous_learner_id() -> str:
    """Offline development only: one learner per browser, kept in a signed cookie the browser can't forge."""
    learner = session.get("anon_learner_id")
    if not learner:
        learner = f"anon_{uuid.uuid4().hex[:16]}"
        session["anon_learner_id"] = learner
        session.permanent = True
    return learner


def _current_learner_id() -> str:
    """The learner this request acts for: the verified user. Ids sent by the browser are ignored."""
    user = getattr(g, "user", None)
    if not user or not user.get("id"):
        abort(401)
    return sanitize_learner_id(str(user["id"]))


def _current_auth_token() -> Optional[str]:
    """The learner's own access token (for Supabase calls under Row Level Security), if signed in."""
    if (getattr(g, "user", None) or {}).get("anonymous"):
        return None
    return auth.bearer_token(request.headers.get("Authorization"))


# ==============================================================================
# SECTION 1: STATIC & ASSET ROUTES (Serving the approved UI/UX)
# ==============================================================================

@app.get("/")
@app.get("/index.html")
def index():
    """Serves the Sikora AI interface (no-cache headers come from add_no_cache_headers)."""
    return send_from_directory(UI_DIR, "index.html")


@app.get("/<any('code.html','code.css','code.js','workspace-switch.js','workspace-switch.css','party-m.glb','party-m-portrait.png'):asset>")
def workspace_asset(asset):
    return send_from_directory(UI_DIR, asset)


# Third-party libraries, self-hosted so the page loads no scripts from other hosts. Each file is pinned:
# the pages load it with an integrity hash, and tests/test_vendor_scripts.py checks the hash matches.
VENDOR_FILES = ("supabase-js-2.118.0.umd.js", "model-viewer-4.0.0.min.js", "three-0.170.0.module.min.js",
                "gsap-3.12.5.min.js", "ScrollTrigger-3.12.5.min.js")


@app.get("/vendor/<any(" + ",".join(repr(f) for f in VENDOR_FILES) + "):name>")
def vendor_script(name):
    return send_from_directory(UI_DIR / "vendor", name, mimetype="text/javascript")


@app.get("/study")
def study_page():
    """Progress check: pretest, practice, posttest, results (backend/study.py grades on the server)."""
    return send_from_directory(UI_DIR, "study.html")


@app.get("/login")
def login_page():
    """Sign-in and sign-up page."""
    return send_from_directory(UI_DIR, "login.html")


@app.get("/logo.png")
def logo_image():
    return send_from_directory(UI_DIR, "logo.png")


@app.get("/favicon.png")
def favicon_image():
    return send_from_directory(UI_DIR, "favicon.png")


@app.get("/auth.js")
def auth_script():
    """Shared Supabase sign-in helpers for the pages."""
    return send_from_directory(UI_DIR, "auth.js")


@app.get("/config.js")
def config_script():
    """/config.js: auth.public_config() (Supabase URL and publishable key, both public) as a browser script."""
    config = {**auth.public_config(), "authRequired": auth.auth_required()}
    body = "window.SUPABASE_CONFIG = " + json.dumps(config) + ";\n"
    return Response(body, mimetype="application/javascript")


@app.get("/app.js")
def app_script():
    """Serves the frontend application controller."""
    return send_from_directory(UI_DIR, "app.js")


@app.get("/ex/<path:asset>")
def experience_asset(asset):
    """Styles and scripts of the interface (design system, 3D scenes, motion)."""
    return send_from_directory(UI_DIR / "ex", asset)


@app.get("/tutor.css")
def tutor_styles():
    """Serves the styles for the tutor's result cards."""
    return send_from_directory(UI_DIR, "tutor.css")


# ==============================================================================
# SECTION 2: HEALTH & SYSTEM READINESS API
# ==============================================================================

@app.get("/api/health")
def health():
    """Returns the basic application liveness status."""
    return jsonify({"status": "online"})


@app.get("/api/ready")
def ready():
    status = llm_engine.status()

    if not status["loaded"]:
        return jsonify({
            "ready": False,
            "model": status["model"],
            "error": status["error"],
        }), 503

    return jsonify({
        "ready": True,
        "model": status["model"],
    }), 200


@app.get("/api/backend-status")
def backend_status():
    llm_stat = llm_engine.status()
    # When running locally in hybrid / diagnostic mode, the tutor engine is online and ready
    model_only = llm_only()
    model_state = llm_stat.get("modelState")
    if not model_state or model_state == "offline":
        model_state = "ready" if (llm_stat.get("loaded") or not model_only) else "offline"

    return jsonify({
        "status": "online",
        "liveAiEnabled": bool(llm_stat["loaded"] or not model_only),
        "model": llm_stat["model"] if llm_stat.get("loaded") else "Sikora Cognitive Math Engine (Hybrid/Diagnostic)",
        "llmLoaded": bool(llm_stat["loaded"] or not model_only),
        "llmError": llm_stat["error"],
        "mode": llm_stat.get("mode") or "Cognitive Socratic Engine (Hybrid/Diagnostic)",
        "remoteBackend": llm_stat.get("remoteBackend"),
        "agents": llm_stat.get("agents"),
        "modelOnly": model_only,
        "modelState": model_state,
        "trainingMode": "offline_kaggle",
        "trainingSamplesCollected": (
            llm_stat["trainingSamplesCollected"]
        ),
    })


@app.post("/api/model/wake")
def wake_model():
    """Start an on-demand (AWS) model server as soon as a learner opens the tutor."""
    return jsonify(llm_engine.wake_model())


# ==============================================================================
# SECTION 3: MATHEMATICAL PROBLEM GENERATION & BENCHMARKS
# ==============================================================================

@app.get("/api/problems/base")
def get_base_problems():
    """Returns the 30 verified benchmark problems (20 addition, 10 division)."""
    return jsonify({
        "total": len(backend_code.BASE_PROBLEMS),
        "problems": backend_code.BASE_PROBLEMS,
    })


@app.get("/api/problems/next")
def get_next_problem():
    """Issues the next fraction problem, targeting the learner's weakest buggy rule (lowest BKT mastery).

    The answer stays on the server; submit with /api/diagnose and the returned problem_id.
    """
    learner_id = _current_learner_id()
    operation = "fraction_div" if request.args.get("operation") == "fraction_div" else "fraction_add"
    difficulty = min(3, max(1, int(request.args.get("difficulty", 1))))
    rules = backend_code.BUGS_ADD if operation == "fraction_add" else backend_code.BUGS_DIV
    target_misc = request.args.get("target_misc")
    strategy = "probe" if request.args.get("strategy") == "probe" else "weakest"
    masteries = backend_code.get_bkt_masteries(learner_id)
    probe_gain = None
    if strategy == "probe":
        # Ask the question whose answer best tells the likely misconceptions apart (expected information gain).
        conn = backend_code.get_connection()
        post = diagnosis.posterior(operation, diagnosis.learner_observations(conn, learner_id, operation), masteries)
        conn.close()
        problem, probe_gain = diagnosis.choose_probe(
            post, operation, backend_code.generate_candidate_batch(24, difficulty=difficulty, operation=operation))
        target_misc = diagnosis.summary(post)["most_likely"]
        if target_misc not in rules:
            target_misc = problem["target"] if problem.get("target") in rules else next(iter(rules))
    else:
        if target_misc not in rules:
            target_misc = min(rules, key=lambda b: masteries.get(b, backend_code.DEFAULT_BKT_PARAMS["p_init"]))
        problem = backend_code.generate_targeted_problem(target_misc, difficulty=difficulty)
    conn = backend_code.get_connection()
    with conn:
        problem_id = answer_keys.issue(conn, learner_id, "fraction", {
            "operation": problem["operation"], "a": problem["a"], "b": problem["b"], "c": problem["c"],
            "d": problem["d"], "correct": problem["correct_answer"], "target": target_misc,
        })
    conn.close()
    return jsonify({
        "problem": {"id": problem_id, "text": problem["text"], "operation": problem["operation"],
                    "difficulty": problem["difficulty"]},
        "adaptive_target": target_misc,
        "difficulty": difficulty,
        "strategy": strategy,
        "expected_information_gain_bits": None if probe_gain is None else round(probe_gain, 3),
    })


@app.get("/api/diagnosis/posterior")
def get_diagnosis_posterior():
    """How likely each fraction misconception is for this learner, from their recent diagnosed answers."""
    learner_id = _current_learner_id()
    operation = "fraction_div" if request.args.get("operation") == "fraction_div" else "fraction_add"
    conn = backend_code.get_connection()
    obs = diagnosis.learner_observations(conn, learner_id, operation)
    conn.close()
    post = diagnosis.posterior(operation, obs, backend_code.get_bkt_masteries(learner_id))
    return jsonify({"operation": operation, "answers_used": len(obs), **diagnosis.summary(post)})


# ==============================================================================
# SECTION 4: COGNITIVE DIAGNOSIS & REPLAY ENGINE
# ==============================================================================

def _posterior_after_answer(learner_id: str, operation: str) -> Dict[str, Any]:
    """The learner's posterior over misconceptions including the answer just logged (empty dict on any error)."""
    try:
        conn = backend_code.get_connection()
        obs = diagnosis.learner_observations(conn, learner_id, operation)
        conn.close()
        return {"answers_used": len(obs), **diagnosis.summary(
            diagnosis.posterior(operation, obs, backend_code.get_bkt_masteries(learner_id)))}
    except Exception:  # noqa: BLE001 - the diagnosis reply must not fail because of the posterior
        return {}


@app.post("/api/diagnose")
def diagnose_answer():
    """Grades an answer to a problem from /api/problems/next and names the buggy rule behind a wrong one.

    The correct answer and the operands come from the server's answer key, never from the request.
    """
    data = request.get_json(silent=True) or {}
    learner_id = _current_learner_id()
    user_answer = sanitize_math_answer(str(data.get("answer", "")).strip())
    problem_id = sanitize_input_text(str(data.get("problem_id", "")), max_length=80)
    if not user_answer:
        return jsonify({"error": "Answer cannot be empty."}), 400

    conn = backend_code.get_connection()
    key = answer_keys.fetch(conn, problem_id, learner_id, kind="fraction") if problem_id else None
    if not key:
        conn.close()
        return jsonify({"error": "This problem has expired. Ask for a new one."}), 404
    a, b, c, d, operation = key["a"], key["b"], key["c"], key["d"], key["operation"]
    correct_answer, target_misc = key["correct"], key["target"]
    is_correct, student_frac = backend_code.check_answer(user_answer, correct_answer)
    with conn:
        first_solve = answer_keys.record_attempt(conn, problem_id, is_correct)
        already_counted = key["solved"]
    conn.close()

    candidates = [] if is_correct else backend_code.match_bugs(operation, a, b, c, d, student_frac)
    detected_misc = candidates[0] if candidates else None
    confidence = backend_code.bug_confidence(is_correct, candidates)
    if not already_counted:  # evidence counts until the problem is solved; replays after that don't move mastery
        backend_code.log_attempt_db(
            learner_id=learner_id, session_id=f"diag_{problem_id}", problem_id=problem_id,
            target_misc=detected_misc or target_misc, answer=user_answer, correct=int(is_correct),
            predicted_misc=None if is_correct else (detected_misc or "unknown_misconception"), confidence=confidence,
        )
    xp = None
    if first_solve:
        xp = _award(learner_id, "practice_correct", f"diagnose:{problem_id}", True)

    sample_id = llm_engine.log_training_sample(
        subject="Mathematics",
        instruction=f"Diagnose the student's answer '{user_answer}' to '{key_text(key)}'.",
        user_input=f"Problem: {key_text(key)}\nStudent Answer: {user_answer}\nCorrect Answer: {correct_answer}",
        model_output=("Result: correct." if is_correct else
                      f"Misconception: {detected_misc or 'unknown'}. {backend_code.EXPLANATIONS.get(detected_misc or '', {}).get('fix_hint', '')}"),
        learner_id=learner_id, misconception=detected_misc, feedback="auto_verified",
        metadata={"operation": operation, "correct": is_correct, "confidence": confidence, "problem_id": problem_id},
    )
    replay, explanation_meta, follow_up = "", None, None
    if not is_correct:
        if detected_misc:
            replay = backend_code.generate_replay(detected_misc, a, b, c, d)
            explanation_meta = backend_code.EXPLANATIONS.get(detected_misc)
        else:
            replay = "Your answer doesn't match a pattern we know. Check that the pieces are the same size before combining."
        follow_up = backend_code.generate_targeted_problem(detected_misc or target_misc, difficulty=1)
        follow_up = gamification.public_problem(follow_up)

    return jsonify({
        "correct": is_correct,
        "detected_misc": detected_misc,
        "candidate_misconceptions": candidates,
        "confidence": confidence,
        "diagnosis": _posterior_after_answer(learner_id, operation),
        "explanation": explanation_meta,
        "cognitive_replay": replay,
        "correct_answer": correct_answer if (is_correct or key["attempts"] >= 1) else None,
        "student_parsed": backend_code.format_fraction(student_frac) if student_frac else user_answer,
        "masteries": backend_code.get_bkt_masteries(learner_id),
        "follow_up_problem": follow_up,
        "xp": xp,
        "training_sample_id": sample_id,
    })


def key_text(key: Dict[str, Any]) -> str:
    symbol = "+" if key["operation"] == "fraction_add" else "÷"
    return f"{key['a']}/{key['b']} {symbol} {key['c']}/{key['d']}"


def _award(learner_id: str, action: str, key: str, correct: Optional[bool] = None) -> Dict[str, Any]:
    conn = backend_code.get_connection()
    with conn:
        result = gamification.award_xp(conn, learner_id, action, is_correct=correct, idempotency_key=key)
        gamification.record_active_day(conn, learner_id)
    conn.close()
    return result


# ==============================================================================
# SECTION 5: LEARNER PROFILE & TEACHER ANALYTICS
# ==============================================================================

@app.get("/api/practice/progress")
def get_practice_progress():
    """Returns longitudinal accuracy evidence for targeted practice."""
    learner_id = _current_learner_id()
    return jsonify({
        "learner_id": learner_id,
        **backend_code.get_practice_progress(learner_id),
    })


@app.post("/api/study/test")
def start_study_test():
    """Start a pre- or posttest (6 items: 4 near, 2 transfer). Answers stay on the server."""
    learner_id = _current_learner_id()
    phase = str((request.get_json(silent=True) or {}).get("phase", "")).strip().lower()
    if phase not in study.PHASES:
        return jsonify({"error": "phase must be 'pre' or 'post'."}), 400
    conn = backend_code.get_connection()
    with conn:
        test = study.start_test(conn, learner_id, phase)
    conn.close()
    return jsonify(test)


@app.post("/api/study/answer")
def submit_study_answer():
    """Record one test answer (graded on the server; no feedback until the test is over)."""
    learner_id = _current_learner_id()
    data = request.get_json(silent=True) or {}
    item_id = sanitize_input_text(str(data.get("item_id", "")), max_length=80)
    answer = sanitize_math_answer(str(data.get("answer", "")).strip())
    if not item_id or not answer:
        return jsonify({"error": "item_id and answer are required."}), 400
    conn = backend_code.get_connection()
    with conn:
        result = study.submit_answer(conn, learner_id, item_id, answer)
    conn.close()
    return jsonify(result), (404 if "error" in result else 200)


@app.get("/api/study/me")
def get_study_result():
    """This learner's pre- and posttest scores."""
    learner_id = _current_learner_id()
    conn = backend_code.get_connection()
    result = study.learner_result(conn, learner_id)
    conn.close()
    return jsonify(result)


@app.get("/api/study/report")
def get_study_report():
    """Pre/post change across all learners (admin token required: it covers every learner)."""
    conn = backend_code.get_connection()
    result = study.report(conn)
    conn.close()
    return jsonify(result)


@app.get("/api/teacher/analytics")
def get_teacher_analytics():
    """Cohort heatmap for teachers (admin token required: it covers every learner). Real data only."""
    heatmap = backend_code.get_teacher_heatmap_data()

    return jsonify({
        "cohort_records": len(heatmap),
        "heatmap": heatmap,
    })


# ==============================================================================
# SECTION 5B: SESSIONS LIBRARY, PRACTICE LAB & DASHBOARD ENGINE
# ==============================================================================

@app.get("/api/learner/sessions")
def list_learner_sessions():
    """Returns past study sessions for the learner with search and subject filters."""
    learner_id = _current_learner_id()
    token = _current_auth_token()
    limit = min(100, max(1, int(request.args.get("limit", 50))))
    subject = sanitize_input_text(request.args.get("subject"), max_length=50) if request.args.get("subject") else None
    search = sanitize_search_query(request.args.get("search")) if request.args.get("search") else None
    sessions = backend_code.get_tutor_sessions(learner_id, limit=limit, subject=subject, search=search, auth_token=token)
    return jsonify({
        "learner_id": learner_id,
        "count": len(sessions),
        "sessions": sessions,
    })


@app.post("/api/learner/sessions")
def create_learner_session():
    """Saves (or updates, by id) one of the learner's own study sessions."""
    data = request.get_json(silent=True) or {}
    learner_id = _current_learner_id()
    question = sanitize_input_text(str(data.get("question", "")).strip())
    if not question:
        return jsonify({"error": "Question is required"}), 400
    result = data.get("result")
    saved_id = backend_code.save_tutor_session(
        learner_id=learner_id,
        question=question,
        subject=sanitize_input_text(str(data.get("subject", "Mathematics")), max_length=64) or "Mathematics",
        misconception=sanitize_input_text(str(data["misconception"]), max_length=200) if data.get("misconception") else None,
        result=result if isinstance(result, (dict, list)) else {},
        session_id=str(data.get("id") or "") or None,
        auth_token=_current_auth_token(),
    )
    return jsonify({"success": True, "id": saved_id}), 201


@app.get("/api/learner/sessions/<session_id>")
def get_learner_session(session_id: str):
    """One of the learner's own sessions in full. Someone else's id gets the same 404 as a missing one."""
    session_row = backend_code.get_tutor_session_by_id(
        sanitize_input_text(session_id, max_length=80), learner_id=_current_learner_id(), auth_token=_current_auth_token())
    if not session_row:
        return jsonify({"error": "Session not found"}), 404
    return jsonify(session_row)


@app.delete("/api/learner/sessions/<session_id>")
def remove_learner_session(session_id: str):
    """Deletes one of the learner's own sessions."""
    deleted = backend_code.delete_tutor_session(
        sanitize_input_text(session_id, max_length=80), learner_id=_current_learner_id(), auth_token=_current_auth_token())
    if not deleted:
        return jsonify({"error": "Session not found"}), 404
    return jsonify({"success": True})


@app.get("/api/learner/dashboard")
def get_learner_dashboard():
    """Returns analytics dashboard: weekly goal, active streak, BKT mastery, and slips."""
    learner_id = _current_learner_id()
    token = _current_auth_token()
    dashboard = backend_code.get_learner_dashboard_data(learner_id, auth_token=token)
    return jsonify({
        "learner_id": learner_id,
        **dashboard,
    })


@app.get("/api/notifications")
def get_learner_notifications_route():
    """Returns real-time learning notifications and recommendations from Supabase / local."""
    learner_id = _current_learner_id()
    token = _current_auth_token()
    notifs = backend_code.get_learner_notifications(learner_id, auth_token=token)
    return jsonify({
        "unread_count": sum(1 for n in notifs if not n.get("read")),
        "notifications": notifs,
    })


@app.post("/api/notifications/read")
def mark_notifications_route():
    """Marks notifications as read in Supabase and local cache."""
    data = request.get_json(silent=True) or {}
    notif_id = sanitize_input_text(str(data.get("id", "all")), max_length=80) or "all"
    changed = backend_code.mark_notification_as_read(notif_id, learner_id=_current_learner_id(),
                                                     auth_token=_current_auth_token())
    return jsonify({"success": True, "updated": changed})


@app.get("/api/indic/languages")
def get_indic_languages_route():
    """Returns catalog of supported Indic languages and scripts."""
    return jsonify({
        "languages": indic_tutor.INDIC_LANGUAGES,
        "default": "en",
    })


# ==============================================================================
# SECTION 5C: GAMIFICATION (XP, LEVELS, STREAKS, DAILY CHALLENGES & EXPLAIN-IT-BACK)
# ==============================================================================

@app.get("/api/gamification/profile")
def get_gamification_profile_route():
    """Returns XP level, streak, daily challenge status, and recent activity."""
    learner_id = _current_learner_id()
    conn = backend_code.get_connection()
    conn.row_factory = backend_code.sqlite3.Row
    xp_data = gamification.get_xp_profile(conn, learner_id)
    streak_data = gamification.get_streak(conn, learner_id)
    daily = gamification.get_or_create_daily_challenge(
        conn, learner_id,
        generate_problem_fn=backend_code.generate_targeted_problem,
        get_masteries_fn=backend_code.get_bkt_masteries,
        all_bugs=backend_code.ALL_BUGS,
    )
    conn.commit()
    conn.close()
    return jsonify({
        "learner_id": learner_id,
        "xp": xp_data,
        "streak": streak_data,
        "daily_challenge": daily,
    })


@app.get("/api/daily-challenge")
def get_daily_challenge_route():
    """Returns today's curated challenge targeting the student's weakest misconception."""
    learner_id = _current_learner_id()
    conn = backend_code.get_connection()
    conn.row_factory = backend_code.sqlite3.Row
    daily = gamification.get_or_create_daily_challenge(
        conn, learner_id,
        generate_problem_fn=backend_code.generate_targeted_problem,
        get_masteries_fn=backend_code.get_bkt_masteries,
        all_bugs=backend_code.ALL_BUGS,
    )
    conn.commit()
    conn.close()
    return jsonify(daily)


@app.post("/api/daily-challenge/submit")
def submit_daily_challenge_route():
    """Grades today's challenge against the stored problem. One submission per day; XP only when correct."""
    learner_id = _current_learner_id()
    data = request.get_json(silent=True) or {}
    user_answer = sanitize_math_answer(str(data.get("answer", "")).strip())
    if not user_answer:
        return jsonify({"error": "Answer is required."}), 400

    conn = backend_code.get_connection()
    with conn:
        gamification.get_or_create_daily_challenge(
            conn, learner_id, generate_problem_fn=backend_code.generate_targeted_problem,
            get_masteries_fn=backend_code.get_bkt_masteries, all_bugs=backend_code.ALL_BUGS)
        stored = gamification.todays_challenge_key(conn, learner_id)
    if not stored or not stored["problem"]:
        conn.close()
        return jsonify({"error": "There is no challenge today. Try again later."}), 404
    if stored["completed"]:
        conn.close()
        return jsonify({"error": "You've already answered today's challenge.", "already_completed": True}), 409

    problem = stored["problem"]
    correct, parsed = backend_code.check_answer(user_answer, problem["correct_answer"])
    with conn:
        result = gamification.complete_daily_challenge(conn, learner_id, correct=correct)
    conn.close()
    if result.get("already_completed"):
        return jsonify({"error": "You've already answered today's challenge.", "already_completed": True}), 409

    candidates = [] if correct else backend_code.match_bugs(
        problem["operation"], problem["a"], problem["b"], problem["c"], problem["d"], parsed)
    detected = candidates[0] if candidates else None
    backend_code.log_attempt_db(
        learner_id=learner_id, session_id="daily_challenge",
        problem_id=f"daily_{gamification.date.today().isoformat()}",
        target_misc=detected or stored["target_misc"], answer=user_answer, correct=int(correct),
        predicted_misc=None if correct else (detected or "unknown_misconception"),
        confidence=backend_code.bug_confidence(correct, candidates),
    )
    return jsonify({
        "correct": correct,
        "expected_answer": problem["correct_answer"],
        "detected_misc": detected,
        "candidate_misconceptions": candidates,
        "explanation": backend_code.EXPLANATIONS.get(detected) if detected else None,
        **result,
    })


@app.post("/api/explain-back")
def submit_explain_back_route():
    """Evaluates student's active-recall explanation of a misconception on a 3-star scale."""
    learner_id = _current_learner_id()
    data = request.get_json(silent=True) or {}
    misconception = sanitize_input_text(str(data.get("misconception", "")).strip(), max_length=200)
    explanation = sanitize_input_text(str(data.get("explanation", "")).strip(), max_length=4000)
    subject = sanitize_input_text(str(data.get("subject", "Mathematics")), max_length=50)
    session_id = sanitize_input_text(str(data.get("session_id", ""))) if data.get("session_id") else None

    if not explanation:
        return jsonify({"error": "Please write your explanation first."}), 400
    if not misconception:
        misconception = "Concept Understanding"

    language = indic_tutor.INDIC_LANGUAGES.get(
        sanitize_input_text(str(data.get("language", "en")), max_length=16).lower(), {}).get("name", "English")
    eval_result = explain_back.grade(misconception, explanation, subject=subject, language=language)

    conn = backend_code.get_connection()
    saved = gamification.save_explain_back(
        conn=conn,
        learner_id=learner_id,
        misconception=misconception,
        learner_explanation=explanation,
        stars=eval_result["stars"],
        feedback=eval_result["feedback"],
        session_id=session_id,
    )
    conn.commit()
    conn.close()

    return jsonify({
        **eval_result,
        **saved,
    })


@app.get("/api/explain-back/history")
def get_explain_back_history_route():
    """Returns past explain-back reflections and star achievements."""
    learner_id = _current_learner_id()
    conn = backend_code.get_connection()
    conn.row_factory = backend_code.sqlite3.Row
    history = gamification.get_explain_back_history(conn, learner_id)
    conn.close()
    return jsonify({
        "history": history,
        "count": len(history),
    })


@app.post("/api/context/upload")
def upload_context_file():
    """Accepts code/text/log file upload, extracts sanitized content, validates security boundaries, and formats as tutor context."""
    if "file" in request.files:
        f = request.files["file"]
        raw_bytes = f.read(600 * 1024)
        filename = f.filename or "snippet.txt"
        is_valid, err_msg, safe_name, content = validate_file_upload(filename, raw_bytes)
        if not is_valid:
            return jsonify({"error": err_msg or "Invalid file upload."}), 400
    elif request.is_json and "content" in request.json:
        # Pasted content goes through the same checks as a real file: extension allowlist, size, magic bytes.
        raw_text = str(request.json.get("content", ""))
        is_valid, err_msg, safe_name, content = validate_file_upload(
            str(request.json.get("filename") or "snippet.txt"), raw_text.encode("utf-8"))
        if not is_valid:
            return jsonify({"error": err_msg or "Invalid file upload."}), 400
        content = sanitize_input_text(content, max_length=20000)
    else:
        return jsonify({"error": "No file uploaded or content provided"}), 400

    # Scan uploaded content for prompt injection / jailbreak patterns
    scan = prompt_guard.scan(content)
    if not scan.is_safe:
        return jsonify({
            "error": "Security alert: The uploaded file contains instruction overrides or prompt injection patterns."
        }), 400

    ext = safe_name.rsplit(".", 1)[-1].lower() if "." in safe_name else "txt"
    lang = "python" if ext in {"py", "pyw"} else ("json" if ext == "json" else "text")

    formatted_snippet = f"\n\n[Attached File: {safe_name}]\n```{lang}\n{content}\n```"

    return jsonify({
        "status": "ok",
        "filename": safe_name,
        "extension": ext,
        "language": lang,
        "size_bytes": len(content),
        "content": content,
        "formatted_prompt": formatted_snippet,
    })


@app.get("/api/practice/catalog")
def get_practice_catalog():
    """The Practice Lab topics, grouped by subject."""
    return jsonify(practice_lab.catalog())


@app.post("/api/practice/generate")
def generate_practice_question():
    """A new problem for a topic. Only the problem goes to the browser; its answer key stays here."""
    data = request.get_json(silent=True) or {}
    learner_id = _current_learner_id()
    topic_id = str(data.get("topic_id", ""))
    if topic_id not in practice_lab.TOPIC_BY_ID:
        return jsonify({"error": "Unknown practice topic."}), 400
    weakest = None
    if topic_id in ("math_fractions", "math_fraction_division"):
        masteries = backend_code.get_bkt_masteries(learner_id)
        rules = backend_code.BUGS_ADD if topic_id == "math_fractions" else backend_code.BUGS_DIV
        weakest = min(rules, key=lambda b: masteries.get(b, backend_code.DEFAULT_BKT_PARAMS["p_init"]))
    public, key = practice_lab.generate(topic_id, weakest_bug=weakest)
    conn = backend_code.get_connection()
    with conn:
        public["id"] = answer_keys.issue(conn, learner_id, "practice", key)
    conn.close()
    return jsonify({"problem": public})


@app.post("/api/practice/verify")
def verify_practice_answer():
    """Grades a Practice Lab answer against the stored key, updates mastery, and pays XP on the first solve."""
    data = request.get_json(silent=True) or {}
    learner_id = _current_learner_id()
    problem_id = sanitize_input_text(str(data.get("problem_id", "")), max_length=80)
    answer = str(data.get("answer", "")).strip()[:4000]
    if not answer:
        return jsonify({"error": "Answer cannot be blank"}), 400

    conn = backend_code.get_connection()
    key = answer_keys.fetch(conn, problem_id, learner_id, kind="practice") if problem_id else None
    if not key:
        conn.close()
        return jsonify({"error": "This problem has expired. Generate a new one."}), 404
    graded = practice_lab.grade(key, answer)
    with conn:
        first_solve = answer_keys.record_attempt(conn, problem_id, graded["correct"])
    conn.close()

    concept = graded.get("concept")
    if concept and not key["solved"]:
        backend_code.log_attempt_db(
            learner_id=learner_id, session_id=f"lab_{problem_id}", problem_id=problem_id, target_misc=concept,
            answer=answer[:500], correct=int(graded["correct"]),
            predicted_misc=None if graded["correct"] else (graded.get("detected_bug") or concept), confidence=0.95,
        )
    xp = _award(learner_id, "practice_correct", f"lab:{problem_id}", True) if first_solve else None
    mastery = backend_code.get_bkt_masteries(learner_id).get(concept) if concept else None
    show_solution = graded["correct"] or key["attempts"] + 1 >= 2
    return jsonify({
        "correct": graded["correct"],
        "feedback": graded["feedback"],
        "details": graded.get("details"),
        "detected_bug": graded.get("detected_bug"),
        "concept": concept,
        "updated_mastery": mastery,
        "solution": key["solution"] if show_solution else None,
        "attempts": key["attempts"] + 1,
        "xp": xp,
    })


# ==============================================================================
# SECTION 6: SOCRATIC LLM CHATBOT & CONTINUOUS TRAINING HUB
# ==============================================================================

_tutor_slots = threading.BoundedSemaphore(max(1, int(os.getenv("TUTOR_MAX_CONCURRENT", "2"))))


def _prepare_tutor_request(body: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[Response, int]]]:
    """Validate + sanitize a tutoring request (shared by every tutor endpoint)."""
    raw_question = str(body.get("question", "")).strip()
    if not raw_question:
        return None, (jsonify({"error": "Enter a question before sending it."}), 400)

    # ECC Input Sanitization & OWASP Prompt Injection Detection
    question = sanitize_input_text(raw_question)
    scan_result = prompt_guard.scan(question)
    if not scan_result.is_safe:
        return None, (jsonify({
            "answer": "I am a dedicated Socratic Math Tutor designed to guide you through mathematical problem solving. I cannot process instruction override requests, system prompt inspections, or roleplay escapes. Let's focus on solving fractions and algebra!",
            "model": "ECC-Security-Guard (OWASP-Blocked)",
            "status": "refused_injection",
            "risk_level": scan_result.risk_level,
            "flagged_pattern": scan_result.flagged_pattern,
        }), 400)

    try:
        practice_count = int(body["practice_count"]) if body.get("practice_count") is not None else None
    except (TypeError, ValueError):
        return None, (jsonify({"error": "practice_count must be a number."}), 400)

    return {
        "question": question,
        "subject": sanitize_input_text(str(body.get("subject", "Mathematics")), max_length=64),
        "mode": sanitize_input_text(str(body.get("mode", "diagnostic")), max_length=64),
        "learner_id": _current_learner_id(),
        "practice_count": practice_count,
        "language": sanitize_input_text(str(body.get("language", "en")), max_length=16).lower() or "en",
    }, None


@app.post("/api/llm/answer")
def llm_answer():
    """Handles freeform Socratic questions with OWASP prompt injection defense and logs training samples."""
    prepared, error = _prepare_tutor_request(request.get_json(silent=True) or {})
    if error:
        return error
    question, subject = prepared["question"], prepared["subject"]
    mode, learner_id = prepared["mode"], prepared["learner_id"]

    # ECC Memory Lifecycle: pre-observe intent
    memory_lifecycle.pre_observe(learner_id, question)

    if not _tutor_slots.acquire(blocking=False):
        return jsonify({"error": "The tutor is busy with other learners. Please retry in a few seconds."}), 429
    try:
        result = llm_engine.answer_socratic(
            subject=subject,
            question=question,
            mode=mode,
            learner_id=learner_id,
        )
        if isinstance(result, tuple) and len(result) == 2 and result[1] == 503:
            return jsonify(result[0]), 503
        if result.get("status") == "model_unavailable":
            return jsonify(result), 503
        if "agents" not in result:  # legacy deterministic path (LLM_ONLY_MODEL=0 only)
            metadata = result.get("metadata") or {}
            misconception = classify_misconception(subject, question, metadata)
            result["misconception"] = misconception
            result["practice_set"] = result.get("practice_set") or generate_practice_set(subject, misconception, count=6)
            _register_legacy_practice(result["practice_set"], subject, learner_id)
        
        _remember_practice_owner(result.get("practice_set"), learner_id)
        # Localize Socratic response into requested Indic language
        lang = prepared.get("language", "en")
        if lang and lang != "en":
            result = indic_tutor.localize_tutor_response(result, lang)

        result["practice_set"] = _public_practice_set(result.get("practice_set"))
        result = answer_gate.gate_result(result, answer_gate.issue_for_learner(learner_id))
        return jsonify(result)
    except Exception:
        app.logger.exception("llm_answer failed")
        return jsonify({"error": "The tutor hit an unexpected error."}), 500
    finally:
        _tutor_slots.release()


@app.post("/api/tutor")
def tutor_agents_sync():
    """Run the four agents and return one JSON document (see /api/tutor/stream for live progress)."""
    return llm_answer()


@app.post("/api/tutor/attempt")
def tutor_gate_attempt():
    """The learner types the answer. A correct one releases the solution; a wrong one earns a nudge."""
    data = request.get_json(silent=True) or {}
    learner_id = _current_learner_id()
    gate_id = sanitize_input_text(str(data.get("gate_id", "")), max_length=80)
    typed = str(data.get("answer", "")).strip()[:200]
    if not typed:
        return jsonify({"error": "Type your answer first."}), 400
    conn = backend_code.get_connection()
    key = answer_keys.fetch(conn, gate_id, learner_id, kind="tutor_gate") if gate_id else None
    if not key:
        conn.close()
        return jsonify({"error": "This question has expired. Ask it again."}), 404
    verdict = answer_gate.check(key["expected"], typed, key.get("answer_kind", ""))
    if verdict is None:
        conn.close()
        return jsonify({"correct": False, "unreadable": True,
                        "message": "I could not read that as an answer. Type a number or fraction, like 5/12."})
    with conn:
        answer_keys.record_attempt(conn, gate_id, verdict)
    conn.close()
    if verdict:
        return jsonify({"correct": True, "solution": key["solution"],
                        "message": "Yes, that is it. Here is the full working."})
    wrong = key["attempts"] + 1
    return jsonify({"correct": False, "attempts": wrong,
                    "message": answer_gate.hint(key.get("expression", ""), wrong)})


@app.post("/api/tutor/stream")
def tutor_agents_stream():
    """Newline-delimited JSON events: start, grounding, agent_start, agent_result, revision, complete/error.

    The session is saved once, here, under a UUID that the ``complete`` event returns as ``session_id``;
    the browser must not save it again.
    """
    prepared, error = _prepare_tutor_request(request.get_json(silent=True) or {})
    if error:
        return error
    learner_id = prepared["learner_id"]
    memory_lifecycle.pre_observe(learner_id, prepared["question"])
    if not _tutor_slots.acquire(blocking=False):
        return jsonify({"error": "The tutor is busy with other learners. Please retry in a few seconds."}), 429

    token = _current_auth_token()
    user_id = None if (g.user or {}).get("anonymous") else (g.user or {}).get("id")
    lang = prepared.get("language", "en")
    session_id = backend_code.new_session_id()

    def generate():
        gate = answer_gate.StreamGate(answer_gate.issue_for_learner(learner_id))
        try:
            for event in llm_engine.stream_agents(
                prepared["subject"], prepared["question"], prepared["mode"], learner_id,
                practice_count=prepared["practice_count"],
            ):
                if lang != "en" and event.get("event") == "agent_result" and event.get("agent") == "explainer" \
                        and isinstance(event.get("data"), dict):
                    event["data"] = indic_tutor.localize_explanation(event["data"], lang)
                elif event.get("event") == "agent_result" and event.get("agent") == "practice":
                    event["data"] = _public_practice_set(event.get("data"))
                elif event.get("event") == "complete" and isinstance(event.get("result"), dict):
                    result = event["result"]
                    if lang != "en":
                        result = indic_tutor.localize_tutor_response(result, lang)
                    _remember_practice_owner(result.get("practice_set"), learner_id)
                    # Keep approved answers to continue fine-tuning the model on learners' questions.
                    result["training_example_id"] = training_store.save_example(
                        user_id, prepared["subject"], prepared["question"], result)
                    result = gate.result(result)  # after the training copy: that table is server-only
                    result["session_id"] = backend_code.save_tutor_session(
                        learner_id=learner_id, question=prepared["question"], subject=prepared["subject"],
                        misconception=result.get("misconception"), result=result, session_id=session_id,
                        auth_token=token,
                    )
                    event["result"] = {**result, "practice_set": _public_practice_set(result.get("practice_set"))}
                if event.get("event") != "complete":
                    event = gate.event(event)
                yield json.dumps(event, ensure_ascii=False) + "\n"
        except Exception:
            app.logger.exception("tutor stream failed")
            yield json.dumps({"event": "error", "status": "error", "message": "The tutor hit an unexpected error."}) + "\n"
        finally:
            _tutor_slots.release()

    return Response(
        stream_with_context(generate()),
        mimetype="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


# Fields of a practice item that would give the answer away. They stay in the server's practice store and are
# returned by /api/practice/submit after the learner answers.
_PRIVATE_PRACTICE_FIELDS = frozenset({"correct_answer", "correct_code", "expected_output", "explanation", "solution",
                                      "answer", "bug_answers"})


def _public_practice_set(practice_set: Any) -> Any:
    if not isinstance(practice_set, dict):
        return practice_set
    out = dict(practice_set)
    out["questions"] = [{k: v for k, v in q.items() if k not in _PRIVATE_PRACTICE_FIELDS}
                        for q in practice_set.get("questions") or [] if isinstance(q, dict)]
    return out


def _register_legacy_practice(practice_set: Dict[str, Any], subject: str, learner_id: str) -> None:
    """Deterministic-engine practice (LLM_ONLY_MODEL=0) gets the same server-side keys as the agents' practice."""
    from tutor_agents.pipeline import practice_store

    set_id = f"legacy_{uuid.uuid4().hex[:12]}"
    for i, q in enumerate(practice_set.get("questions") or [], start=1):
        q["id"], q["set_id"] = f"{set_id}_{i}", set_id
        q.setdefault("subject", subject)
        q.setdefault("misconception", q.get("target_misconception"))
    practice_set["set_id"] = set_id
    practice_store.put_many({q["id"]: dict(q) for q in practice_set.get("questions") or []})
    _remember_practice_owner(practice_set, learner_id)


# Which learner each practice round (set_id) belongs to, so nobody can answer or extend someone else's.
_practice_owners: Dict[str, str] = {}
_practice_owners_lock = threading.Lock()


def _remember_practice_owner(practice_set: Any, learner_id: str) -> None:
    if not isinstance(practice_set, dict) or not practice_set.get("set_id"):
        return
    with _practice_owners_lock:
        _practice_owners[str(practice_set["set_id"])] = learner_id
        while len(_practice_owners) > 5000:
            _practice_owners.pop(next(iter(_practice_owners)))


def _owns_practice_set(set_id: Optional[str], learner_id: str) -> bool:
    with _practice_owners_lock:
        return bool(set_id) and _practice_owners.get(str(set_id)) == learner_id


@app.post("/api/practice/submit")
def submit_practice_attempt():
    """Grades one targeted math or Python practice item and records progress."""
    from tutor_agents.pipeline import practice_store

    body = request.get_json(silent=True) or {}
    learner_id = _current_learner_id()
    session_id = sanitize_input_text(str(body.get("session_id", "")), max_length=64) or None
    practice_id = sanitize_input_text(str(body.get("practice_id", "")), max_length=128)
    subject = sanitize_input_text(str(body.get("subject", "Mathematics")), max_length=64)
    misconception = sanitize_input_text(str(body.get("misconception", "M1_add_across")), max_length=64)
    answer = str(body.get("answer", "")).strip()

    if not practice_id or not answer:
        return jsonify({"error": "Practice ID and answer are required."}), 400

    # Items written by the Practice agent are graded against the server's own record, never
    # against answers echoed back by the browser, and only for the learner the round was made for.
    stored = practice_store.get(practice_id)
    if not stored or not _owns_practice_set(stored.get("set_id"), learner_id):
        return jsonify({"error": "This practice problem has expired. Ask your question again for new ones."}), 404
    subject = stored.get("subject", subject)
    misconception = stored.get("misconception") or misconception

    if subject.lower() in {"python", "coding", "programming", "computer science", "cs"}:
        if stored.get("type") == "code":
            from backend.sandbox import run_student_code

            run = run_student_code(answer)
            expected = stored.get("expected_output")
            produced = (run.get("stdout") or "").strip()
            correct = bool(run.get("success")) and (expected is None or produced == expected)
            details = {
                "correct_code": stored.get("correct_code"),
                "explanation": stored.get("explanation") or "",
                "your_output": produced,
                "expected_output": expected,
                "error": None if run.get("success") else f"{run.get('error_type')}: {run.get('error_message')}",
            }
        else:
            from backend.python_debugger import python_debugger
            from backend.practice import _code_solution

            _, metadata = python_debugger.analyze_and_explain(answer)
            correct = metadata.get("status") == "code_executes_cleanly"
            correct_code, explanation = _code_solution(str(stored.get("code") or ""), misconception)
            details = {"metadata": metadata, "correct_code": correct_code, "explanation": explanation}
    else:
        correct_answer = sanitize_math_answer(str(stored.get("correct_answer") or ""))
        correct, parsed = backend_code.check_answer(sanitize_math_answer(answer), correct_answer)
        details = {
            "student_parsed": backend_code.format_fraction(parsed) if parsed else answer,
            "correct_answer": correct_answer,
            "explanation": stored.get("explanation") or (
                "Find a common denominator, scale each numerator by the same factor, "
                "then add the numerators and reduce the fraction."
            ),
        }

    token = _current_auth_token()
    backend_code.log_practice_attempt(
        learner_id=learner_id,
        session_id=session_id,
        practice_id=practice_id,
        subject=subject,
        misconception=misconception,
        correct=correct,
        auth_token=token,
        answer=answer,
    )
    xp = _award(learner_id, "practice_correct", f"round:{practice_id}", True) if correct else None
    round_info = None
    if stored.get("set_id"):
        from tutor_agents.pipeline import record_practice_result

        round_info = record_practice_result(stored["set_id"], practice_id, correct, answer)
    return jsonify({
        "correct": correct,
        "practice_id": practice_id,
        "misconception": misconception,
        "progress": backend_code.get_practice_progress(learner_id),
        "round": round_info,
        "xp": xp,
        **details,
    })


@app.post("/api/practice/next")
def next_practice_round():
    """After a round scored below 80%: a new round of different problems at an adjusted difficulty."""
    from tutor_agents.model_client import ModelUnavailable
    from tutor_agents.pipeline import get_pipeline

    body = request.get_json(silent=True) or {}
    set_id = sanitize_input_text(str(body.get("set_id", "")), max_length=64)
    learner_id = _current_learner_id()
    if not set_id:
        return jsonify({"error": "set_id is required."}), 400
    if not _owns_practice_set(set_id, learner_id):
        return jsonify({"error": "This practice round has expired. Ask your question again."}), 404
    if not _tutor_slots.acquire(blocking=False):
        return jsonify({"error": "The tutor is busy with other learners. Please retry in a few seconds."}), 429
    try:
        new_round = get_pipeline().next_practice(set_id)
        _remember_practice_owner(new_round, learner_id)
        return jsonify(_public_practice_set(new_round))
    except KeyError:
        return jsonify({"error": "This practice round has expired. Ask your question again."}), 404
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 409
    except ModelUnavailable as exc:
        return jsonify({"error": exc.public_message, "status": "model_unavailable"}), 503
    except Exception:
        app.logger.exception("next practice round failed")
        return jsonify({"error": "Could not create new practice problems."}), 500
    finally:
        _tutor_slots.release()


@app.post("/api/llm/feedback")
def submit_feedback():
    """Captures human rating on LLM answers to weight training data quality."""
    data = request.get_json(silent=True) or {}
    sample_id = str(data.get("sample_id", "")).strip()
    feedback = str(data.get("feedback", "helpful")).strip()
    notes = sanitize_input_text(str(data["notes"]), max_length=500) if data.get("notes") else None
    if feedback not in ("helpful", "unhelpful"):
        return jsonify({"error": "feedback must be 'helpful' or 'unhelpful'."}), 400
    if not sample_id and not data.get("training_example_id"):
        return jsonify({"error": "Sample ID is required."}), 400

    success = llm_engine.update_sample_feedback(sample_id, feedback, notes, learner_id=_current_learner_id()) \
        if sample_id else False
    example_id = str(data.get("training_example_id") or "").strip()
    signed_in = None if (g.user or {}).get("anonymous") else (g.user or {}).get("id")
    rated = training_store.rate_example(signed_in, example_id, feedback) if example_id else False
    return jsonify({"success": success, "sample_id": sample_id, "training_example_rated": rated})


@app.get("/api/llm/dataset")
def get_training_dataset():
    """Returns recent training samples and distribution metrics."""
    samples = llm_engine.get_recent_samples(limit=50)
    total_count = llm_engine.get_training_sample_count()

    # Calculate misconception distribution
    distribution: Dict[str, int] = {}
    for s in samples:
        misc = s.get("misconception") or "freeform_socratic"
        distribution[misc] = distribution.get(misc, 0) + 1

    return jsonify({
        "total_samples": total_count,
        "distribution": distribution,
        "recent_samples": samples,
    })


@app.get("/api/llm/dataset/export")
def export_dataset():
    """Exports collected dataset for hackathon judges in JSONL or CSV format."""
    export_format = request.args.get("format", "jsonl").lower()
    samples = llm_engine.get_recent_samples(limit=1000)

    if export_format == "csv":
        si = io.StringIO()
        cw = csv.writer(si)
        cw.writerow(["id", "timestamp", "learner_id", "subject", "misconception", "instruction", "input", "output", "feedback"])
        for s in samples:
            cw.writerow([csv_safe(s.get(k)) for k in (
                "id", "timestamp", "learner_id", "subject", "misconception", "instruction", "input", "output", "feedback")])
        output = si.getvalue()
        return Response(
            output,
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment;filename=misconception_training_dataset.csv"},
        )
    else:
        # JSONL format
        lines = [json.dumps(s, ensure_ascii=False) for s in samples]
        output = "\n".join(lines)
        return Response(
            output,
            mimetype="application/x-jsonlines",
            headers={"Content-Disposition": "attachment;filename=misconception_training_dataset.jsonl"},
        )


MAX_DEBUG_CODE_CHARS = 20000


@app.post("/api/python/debug")
def debug_python_code():
    """Compiles and debugs Python code, returning AST analysis, runtime errors, and Socratic fix."""
    body = request.get_json(silent=True) or {}
    raw = str(body.get("code", ""))
    if len(raw) > MAX_DEBUG_CODE_CHARS:  # reject instead of truncating: half a program would mislead the learner
        return jsonify({"error": f"Code is too long to debug here (limit {MAX_DEBUG_CODE_CHARS} characters)."}), 413
    # Keep the code byte-exact apart from NULs: sanitize_input_text would also strip "../" inside the code.
    code = raw.replace("\x00", "").strip()
    if not code:
        return jsonify({"error": "No Python code provided."}), 400
    if not prompt_guard.scan(code).is_safe:  # the code and the explanation are logged as training data
        return jsonify({"error": "Send Python code only, not instructions for the tutor."}), 400

    from backend.python_debugger import python_debugger
    explanation, meta = python_debugger.analyze_and_explain(code)

    # Log to continuous training dataset
    sample_id = llm_engine.log_training_sample(
        subject="Python",
        instruction="Debug and explain the provided Python code.",
        user_input=code,
        model_output=explanation,
        learner_id=_current_learner_id(),
        misconception=meta.get("error_category", "python_debugging"),
        metadata=meta,
    )

    return jsonify({
        "status": "success",
        "explanation": explanation,
        "metadata": meta,
        "sample_id": sample_id,
    })


@app.get("/api/llm/train/status")
def training_status():
    return jsonify({
        "status": "offline_training",
        "message": (
            "Model training is performed separately. "
            "The deployed service only handles inference."
        ),
    })


# ==============================================================================
# SECTION 7: ECC ENTERPRISE SECURITY & MEMORY AUDIT APIS
# ==============================================================================

@app.get("/api/security/audit")
def security_audit():
    """Returns ECC security guard status and threat mitigation metrics."""
    guard_metrics = prompt_guard.get_metrics()
    return jsonify({
        "status": "active",
        "owasp_guard": "ECC-OWASP-Prompt-Injection-Guard",
        "signatures_enforced": [
            "INSTRUCTION_OVERRIDE",
            "JAILBREAK_ATTEMPT",
            "SECRET_EXFILTRATION",
            "PROMPT_EXTRACTION",
            "PERSONA_HIJACK",
            "DAN_OVERRIDE",
            "XML_SYSTEM_TAG_INJECTION",
            "LLAMA_TAG_INJECTION",
            "SYSTEM_TOKEN_INJECTION",
            "CHAT_DELIMITER_INJECTION",
            "REMOTE_CODE_EXECUTION_PAYLOAD",
            "SUBPROCESS_EXECUTION_PAYLOAD",
        ],
        "sanitization": {
            "max_prompt_chars": 4000,
            "max_answer_chars": 64,
            "max_upload_kb": 512,
            "path_traversal_filtering": True,
            "unicode_null_byte_scrubbing": True,
            "file_extension_whitelist": True,
            "binary_magic_validation": True,
        },
        "rate_limiting": {
            "enabled": True,
            "window_seconds": 60,
            "max_requests_per_window": 120,
            "heavy_compute_max_per_window": 40,
        },
        "telemetry": guard_metrics,
        "defense_headers": {
            "content_security_policy": True,
            "permissions_policy": True,
            "cross_origin_opener_policy": True,
            "cross_origin_resource_policy": True,
            "hsts": True,
        },
    })


@app.get("/api/memory/sessions")
def memory_sessions():
    """Returns ECC active memory sessions and cognitive diagnostic profiles."""
    return jsonify({
        "total_active_sessions": len(memory_lifecycle.active_sessions),
        "sessions": memory_lifecycle.active_sessions,
    })


# ==============================================================================
# MAIN ENTRYPOINT
# ==============================================================================

if __name__ == "__main__":
    host = os.getenv("BACKEND_HOST", "::")
    port = int(os.getenv("PORT", os.getenv("BACKEND_PORT", "8000")))
    print(f"Starting Misconception Tutor Server on http://localhost:{port} (http://127.0.0.1:{port}) ...")
    try:
        app.run(host=host, port=port, debug=False)
    except Exception:
        app.run(host="0.0.0.0", port=port, debug=False)
