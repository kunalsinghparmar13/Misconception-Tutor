# Security Policy — Misconception Tutor

## Enterprise Security Architecture (OWASP for LLM Applications)

This project integrates the enterprise-grade **ECC Agentic Security Suite** to ensure robust defense across all untrusted user interactions, cognitive diagnosis requests, and fine-tuning pipelines.

---

### 1. OWASP Top 10 for LLM Applications & Agents Compliance

| Vulnerability Category | Mitigation in Misconception Tutor | Implementation |
|---|---|---|
| **LLM01: Prompt Injection** | Multi-layer pattern matching and canary tokens | `backend/security/guard.py` (`PromptGuard`) |
| **LLM02: Sensitive Information Disclosure** | Secret, system prompt, and API key leak filters | `PromptGuard` (`SECRET_EXFILTRATION` signature) |
| **LLM04: Model Denial of Service** | Bounded length enforcement (`MAX_PROMPT_CHARS = 4000`, `MAX_ANSWER_CHARS = 64`) & rate limiting | `backend/security/sanitizer.py`, `backend/security/middleware.py` |
| **LLM06: Excessive Agency / Unbounded Tools** | Strictly typed tool registry with explicit JSON schema and input validation | `backend/tools.py`, `src/llm/tools/executor.py` |
| **LLM07: System Instruction Override** | Instruction override filters blocking `[INST]`, `<system>`, and DAN overrides | `PromptGuard` (`INSTRUCTION_OVERRIDE`, `DAN_OVERRIDE`) |
| **LLM08: Data & Output Sanitization** | HTML/script tag stripping, path traversal stripping (`../`), null-byte scrubbing | `backend/security/sanitizer.py` |

---

### 1a. Access control and grading (December 2026 hardening)

| Rule | Where it is enforced | Test |
|---|---|---|
| Every `/api/` route needs a signed-in Supabase user, except the public list in `PUBLIC_API_PATHS`; admin routes need `ADMIN_TOKEN` | `backend/auth.py`, `require_sign_in` in `backend/api.py` | `tests/test_security_access.py::test_every_learner_api_route_needs_sign_in` |
| The learner a request acts for is the verified user; a `learner_id` sent by the browser is ignored | `_current_learner_id` in `backend/api.py` | `test_learner_id_sent_by_the_browser_is_ignored` |
| Sessions, notifications, practice problems and practice rounds are read, answered or deleted only by their owner | `backend/backend_code.py`, `backend/answer_keys.py`, `_owns_practice_set` | `test_one_learner_cannot_*`, `test_practice_problems_belong_to_*` |
| `APP_ENV=production` with `AUTH_REQUIRED=0` refuses to start | `auth.check_deployment_config` | `test_production_refuses_to_start_with_sign_in_off` |
| Answers are graded only against keys stored on the server; the browser never receives an answer before submitting | `backend/answer_keys.py`, `backend/practice_lab.py`, `_public_practice_set` | `test_daily_challenge_ignores_*`, `test_tutor_practice_answers_never_reach_the_browser` |
| XP is paid at most once per event (idempotency keys) | `gamification.award_xp(idempotency_key=...)` | `test_xp_awards_are_idempotent_under_retries` |
| Learners can only **read** scores in Supabase; the server writes them with the secret key after grading | `supabase/migrations/20261210120000_server_authoritative_scores.sql`, `backend/supabase_db.py` | `tests/test_rls_migrations.py` (real PostgreSQL) |
| Learner requests never use `SUPABASE_SECRET_KEY` | `backend/supabase_db.py` (`_user_headers` vs `_service_headers`) | `test_learner_requests_never_use_the_server_secret_key` |

### 1a-bis. Browser scripts

Pages load scripts only from this server: third-party libraries are self-hosted in `UI and UX/vendor/` and loaded
with `integrity` hashes, and the CSP `script-src` lists no other host. There is no in-browser Python runtime;
learner code is run and graded only by the server sandbox. Checked by `tests/test_vendor_scripts.py`.

### 1b. The code sandbox

Learner code runs in `backend/sandbox.py` with four layers: a static check that rejects underscore names,
introspection builtins and frame/code attributes; a separate `python -I` process with an empty environment and
CPU, memory, file and process limits; a PEP 578 audit hook inside that process that refuses file opens, new
imports, sockets, subprocesses and ctypes; and a non-dumpable parent so `/proc/<pid>/environ` can't be read.
`tests/test_security_access.py` runs escape attempts against each layer, including with the static check
switched off. For a public deployment, also run the app container without outbound network access.

---

### 2. Security Middleware & Defense-in-Depth

All HTTP endpoints are protected by standard defensive headers registered on Flask startup:
- `X-Content-Type-Options: nosniff` (Prevents MIME-type sniffing attacks)
- `X-Frame-Options: SAMEORIGIN` (Mitigates clickjacking)
- `X-XSS-Protection: 1; mode=block` (Enforces browser XSS filtering)
- `IP-based Rate Limiter`: Default 120 requests / 60 seconds per IP to mitigate denial-of-service attempts.

---

### 3. Continuous Learning Dataset Integrity

All user queries and responses logged to `LLM/data/continuous_training_dataset.jsonl` are:
- Pre-scanned for prompt injection payloads (flagged payloads are blocked and never reach the training corpus).
- Memory-tracked through `backend/memory/lifecycle.py` for auditability.
- Validated with arithmetic verification tools before labeling as auto-verified.

---

### 4. Security Audit & Monitoring APIs

Maintainers and evaluators can verify real-time security status via:
- `GET /api/security/audit`: Active OWASP guard signatures, sanitization limits, and rate-limiting configuration.
- `GET /api/memory/sessions`: Active learner sessions, memory bounds, and observed cognitive bug profiles.

---

### 5. Reporting Security Vulnerabilities

If you identify a security issue or unexpected behavior:
1. Do **not** post security bugs in public issues.
2. Open a confidential report via GitHub Private Vulnerability Reporting or contact the project maintainers.
