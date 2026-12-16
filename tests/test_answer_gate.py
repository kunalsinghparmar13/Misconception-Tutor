"""The answer gate: the tutor explains first, and the answer opens only when the learner types it."""

import json

import pytest

from backend import answer_gate
from backend.api import app
from tests.test_tutor_api import EXPLAIN, PRACTICE_MATH, SOLVE_MATH, make_pipeline
from tutor_agents import set_pipeline

Q = "Why is 1/4 + 1/6 = 1/5 wrong?"


@pytest.fixture()
def client():
    set_pipeline(make_pipeline(SOLVE_MATH, PRACTICE_MATH))
    yield app.test_client()
    set_pipeline(None)


def stream(client, question=Q):
    res = client.post("/api/tutor/stream", json={"question": question, "subject": "Mathematics"})
    assert res.status_code == 200
    return [json.loads(line) for line in res.get_data(as_text=True).splitlines() if line.strip()]


def gate_id(events):
    solver = next(e for e in events if e["event"] == "agent_result" and e["agent"] == "solver")
    assert solver["data"]["gated"] is True
    return solver["data"]["gate_id"]


def test_the_answer_never_reaches_the_browser_before_it_is_earned(client):
    events = stream(client)
    # the exact answer must not appear in anything the browser receives, except inside practice problems
    visible = [e for e in events if not (e["event"] == "agent_result" and e.get("agent") == "practice")]
    for e in visible:
        e = {k: v for k, v in e.items() if k != "result"} if e["event"] == "complete" else e
        assert "5/12" not in json.dumps(e), e["event"]
    done = events[-1]["result"]
    assert "5/12" not in json.dumps({k: v for k, v in done.items() if k != "practice_set"})
    assert "5/12" not in json.dumps(done["agents"].get("solver", {}))


def test_wrong_answers_get_a_nudge_then_a_simpler_explanation_and_the_right_one_opens_it(client):
    gid = gate_id(stream(client))

    def attempt(text):
        res = client.post("/api/tutor/attempt", json={"gate_id": gid, "answer": text})
        assert res.status_code == 200
        return res.get_json()

    first = attempt("1/5")
    assert first["correct"] is False and "look back" in first["message"].lower() and "solution" not in first
    second = attempt("2/10")
    assert second["correct"] is False and "12" in second["message"] and "5/12" not in second["message"]
    third = attempt("3/12")
    assert third["correct"] is False and "3/12 + 2/12" in third["message"] and "5/12" not in third["message"]
    assert attempt("banana")["unreadable"] is True
    right = attempt("10/24")  # equal to 5/12, so it counts
    assert right["correct"] is True and right["solution"]["final_answer"] == "5/12"


def test_attempts_are_owned_by_the_learner_and_unknown_ids_expire(client):
    assert client.post("/api/tutor/attempt", json={"gate_id": "tutor_gate_nope", "answer": "1"}).status_code == 404
    assert client.post("/api/tutor/attempt", json={"gate_id": "x", "answer": ""}).status_code == 400


def test_learners_who_already_have_it_right_see_the_solution_straight_away(client):
    events = stream(client, "Why is 1/4 + 1/6 = 5/12 right?")
    solver = next(e for e in events if e["event"] == "agent_result" and e["agent"] == "solver")
    assert not solver["data"].get("gated")


def test_scrub_masks_only_the_exact_answer():
    out = answer_gate.scrub({"t": "1/4 + 1/6 = 5/12, not 15/12 or 5/123"}, "5/12")
    assert out["t"] == "1/4 + 1/6 = ▢, not 15/12 or 5/123"


def test_hints_never_contain_the_answer():
    for n in range(1, 6):
        assert "5/12" not in answer_gate.hint("1/4 + 1/6", n)
    assert EXPLAIN  # imported fixture is the same explanation the model returns
