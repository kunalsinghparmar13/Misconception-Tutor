"""End-to-end tests in a real browser (Playwright + Chromium) against the real Flask app.

The app runs in-process on a free port with sign-in off (each browser context is a new anonymous learner)
and a scripted stand-in for the tutor model, so no GPU or network is needed. Requests to other hosts
(fonts, the Supabase CDN) are blocked.

Skipped when Playwright or its Chromium build is not installed:
    pip install playwright && python -m playwright install chromium
"""

from __future__ import annotations

import os
import threading

import pytest

playwright_api = pytest.importorskip("playwright.sync_api")

from werkzeug.serving import make_server  # noqa: E402

from backend import answer_keys, backend_code  # noqa: E402
from backend.api import app  # noqa: E402

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def server():
    os.environ["AUTH_REQUIRED"] = "0"
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture(scope="module")
def browser():
    with playwright_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as exc:  # noqa: BLE001 - browser binary missing
            pytest.skip(f"Chromium not available: {exc}")
        yield b
        b.close()


@pytest.fixture()
def page(browser, server):
    # bypass_csp only lets Playwright evaluate its own wait conditions; the app's CSP is tested elsewhere.
    # Reduced motion: the flows check data, and the progress view's count-up animation (ex/alive.js) can restart
    # when the dashboard re-renders, which made the accuracy check flaky.
    context = browser.new_context(viewport={"width": 1366, "height": 900}, bypass_csp=True, reduced_motion="reduce")
    pg = context.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.route(lambda url: not url.startswith(server), lambda route: route.abort())
    pg.goto(server + "/", wait_until="domcontentloaded")
    pg.wait_for_selector("#composer-input")
    pg.errors = errors
    yield pg
    context.close()


def _open_view(page, name):
    page.click(f'[data-view="{name}"]')
    page.wait_for_timeout(300)


def _answer_for(problem_id):
    conn = backend_code.get_connection()
    row = conn.execute("SELECT learner_id FROM answer_keys WHERE id = ?", (problem_id,)).fetchone()
    key = answer_keys.fetch(conn, problem_id, row["learner_id"])
    conn.close()
    return key["correct"]


def test_new_learner_sees_no_invented_progress(page):
    _open_view(page, "progress")
    page.wait_for_function("document.querySelector('#stat-accuracy').textContent.trim() !== ''")
    page.wait_for_timeout(500)
    assert page.inner_text("#stat-accuracy").strip() in {"–", "-"}
    assert page.inner_text("#stat-slips").strip() == "0"
    assert page.inner_text("#stat-weekly-goal").strip() == "0 / 6"
    assert "No concept mastery recorded yet" in page.inner_text("#progress-graph")
    body = page.inner_text("body")
    assert page.locator("#rhythm-week i.done").count() == 0
    for invented in ("84%", "Quadratic equations", "Yesterday · 12 min", "Python recursion", "3 study days"):
        assert invented not in body, invented
    assert not page.errors


def test_practice_lab_generates_and_grades(page):
    _open_view(page, "practice")
    page.wait_for_selector(".practice-pill")
    page.get_by_role("button", name="Adding fractions").click()
    page.wait_for_function("window.document.querySelector('#practice-prompt').textContent.includes('Work out')")
    prompt = page.inner_text("#practice-prompt")
    assert "/" in prompt

    page.fill("#practice-solution-input", "999/1000")
    page.click("#practice-submit-btn")
    page.wait_for_selector("#practice-feedback-wrap:not([hidden])")
    assert "Not yet" in page.inner_text("#practice-feedback-wrap")

    # The page only ever has the problem id; the test reads the answer from the server's own store.
    last = backend_code.get_connection().execute(
        "SELECT id FROM answer_keys WHERE kind = 'practice' ORDER BY created_at DESC LIMIT 1").fetchone()["id"]
    page.fill("#practice-solution-input", _answer_for(last))
    page.click("#practice-submit-btn")
    page.wait_for_function("document.querySelector('#practice-feedback-wrap').textContent.includes('Correct')")
    _open_view(page, "progress")
    page.wait_for_function("document.querySelector('#stat-accuracy').textContent.trim() === '50%'", timeout=5000)
    assert page.inner_text("#stat-accuracy").strip() == "50%"
    assert not page.errors


def test_python_practice_runs_hidden_tests(page):
    _open_view(page, "practice")
    page.wait_for_selector(".practice-pill")
    page.get_by_role("button", name="Mutable default arguments").click()
    page.wait_for_function("document.querySelector('#practice-solution-input').value.includes('def ')")
    page.click("#practice-submit-btn")  # the unchanged starter code is the bug
    page.wait_for_selector("#practice-feedback-wrap:not([hidden])")
    assert "Not yet" in page.inner_text("#practice-feedback-wrap")


def test_question_is_saved_once_and_filed_under_the_right_subject(page):
    from tests.test_tutor_api import PRACTICE_MATH, SOLVE_MATH, make_pipeline
    from tutor_agents import set_pipeline

    set_pipeline(make_pipeline(SOLVE_MATH, PRACTICE_MATH))
    try:
        page.fill("#composer-input", "Why is 1/4 + 1/6 = 1/5 wrong?")
        page.click('button[aria-label="Send"]')
        page.wait_for_function("document.querySelector('#compose-hint').textContent.startsWith('Done')", timeout=20000)
    finally:
        set_pipeline(None)
    practice_cards = page.locator(".t-practice")
    assert practice_cards.count() >= 1
    _open_view(page, "library")
    page.wait_for_selector(".lib-card")
    cards = page.locator(".lib-card")
    assert cards.count() == 1, "the question was saved more than once"
    assert "MATHEMATICS" in cards.first.inner_text().upper()
    assert "Why is 1/4 + 1/6" in page.inner_text("#recent-questions-list")
    assert not page.errors


def test_daily_challenge_is_graded_on_the_server(page):
    page.wait_for_function("!document.querySelector('#daily-challenge-prompt').textContent.includes('Loading')")
    page.fill("#daily-challenge-input", "999/1000")
    page.click("#daily-challenge-submit-btn")
    page.wait_for_function("document.body.innerText.includes('the answer was')", timeout=8000)


def test_library_fits_on_a_phone(browser, server):
    context = browser.new_context(viewport={"width": 390, "height": 844}, bypass_csp=True)
    pg = context.new_page()
    pg.route(lambda url: not url.startswith(server), lambda route: route.abort())
    pg.goto(server + "/", wait_until="domcontentloaded")
    pg.evaluate("""async () => { await fetch('/api/learner/sessions', {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({question: 'A very long question '.repeat(20), subject: 'Mathematics'})}); }""")
    pg.click('[data-view="library"]')
    pg.wait_for_selector(".lib-card")
    overflow = pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 1
    context.close()


def test_pages_run_under_the_real_csp_without_inline_script(browser, server):
    """No bypass_csp: every page script must load from a file, and buttons must work without inline onclick."""
    context = browser.new_context(viewport={"width": 1366, "height": 900}, reduced_motion="reduce")
    context.add_init_script(
        "window.__cspViolations=[];document.addEventListener('securitypolicyviolation',"
        "e=>window.__cspViolations.push(e.violatedDirective+' '+e.blockedURI))"
    )
    pg = context.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.route(lambda url: not url.startswith(server), lambda route: route.abort())
    pg.goto(server + "/login", wait_until="load")
    assert pg.evaluate("window.__cspViolations") == []
    pg.wait_for_timeout(300)
    assert errors == [], errors  # no sign-in client (local dev, Supabase unset) must not throw on /login
    pg.goto(server + "/", wait_until="load")
    pg.wait_for_selector("#composer-input")
    assert pg.evaluate("window.__cspViolations") == []
    csp = pg.evaluate("fetch('/').then(r => r.headers.get('content-security-policy'))")
    assert "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]

    # Starter prompt button: switches subject and fills the composer (was onclick="setSubject(..); stagePrompt(..)").
    pg.locator("[data-set-subject='math'][data-stage]").first.click()
    assert "middle term" in pg.input_value("#composer-input")
    assert pg.get_attribute(".subject[data-subject='math']", "aria-pressed") == "true"
    pg.locator(".subject[data-subject='python']").click()
    assert pg.get_attribute(".subject[data-subject='python']", "aria-pressed") == "true"

    # An injected inline script must be blocked by the policy.
    pg.evaluate("""() => { const s = document.createElement('script'); s.textContent = 'window.__pwned = 1';
                           document.body.append(s); }""")
    assert pg.evaluate("window.__pwned") is None
    for _ in range(40):  # the violation event is dispatched asynchronously
        violations = pg.evaluate("window.__cspViolations")
        if violations:
            break
        pg.wait_for_timeout(50)
    assert violations and all(v.startswith("script-src") for v in violations), violations  # only our injected one
    assert not errors, errors
    context.close()


def test_answer_gate_hides_the_solution_until_the_learner_types_it(page):
    from tests.test_tutor_api import PRACTICE_MATH, SOLVE_MATH, make_pipeline
    from tutor_agents import set_pipeline

    set_pipeline(make_pipeline(SOLVE_MATH, PRACTICE_MATH))
    try:
        page.fill("#composer-input", "Why is 1/4 + 1/6 = 1/5 wrong?")
        page.press("#composer-input", "Enter")
        page.wait_for_selector(".t-gate-input", timeout=20000)
        body = page.inner_text("main")
        assert page.query_selector(".t-final-value") is None
        assert "5/12" not in body.split("Practice for you")[0]
        page.fill(".t-gate-input", "1/5")
        page.click(".t-gate-btn")
        page.wait_for_function("document.querySelector('.t-gate-note').textContent.length > 0")
        assert "look back" in page.inner_text(".t-gate-note").lower()
        page.fill(".t-gate-input", "5/12")
        page.click(".t-gate-btn")
        page.wait_for_selector(".t-final-value", timeout=10000)
        assert page.inner_text(".t-final-value") == "5/12"
    finally:
        set_pipeline(None)
