"""Posterior over misconceptions, information-gain probing, execution-based Python diagnosis, Python templates and
the pre/post study."""
import random
import re
from fractions import Fraction

import pytest

from backend import backend_code as B
from backend import diagnosis as D
from backend import practice_lab as P
from backend import python_diagnosis as PD
from backend.api import app


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


# ---------------------------------------------------------------- posterior and probing

def test_posterior_keeps_two_rules_open_when_one_answer_fits_both():
    post = D.posterior("fraction_add", [(1, 2, 1, 3, Fraction(1, 3))])
    assert post["M2_tops_add_bottoms_multiply"] == pytest.approx(post["M3_no_scaling"])
    s = D.summary(post)
    assert s["confident"] is False and s["probability"] < 0.6


def test_probe_picks_a_question_that_separates_them_and_one_answer_settles_it():
    post = D.posterior("fraction_add", [(1, 2, 1, 3, Fraction(1, 3))])
    cands = B.generate_candidate_batch(30, difficulty=1, operation="fraction_add")
    p, gain = D.choose_probe(post, "fraction_add", cands)
    m2 = B.BUGS_ADD["M2_tops_add_bottoms_multiply"](p["a"], p["b"], p["c"], p["d"])
    m3 = B.BUGS_ADD["M3_no_scaling"](p["a"], p["b"], p["c"], p["d"])
    assert Fraction(*m2) != Fraction(*m3) and gain > 0.3
    after = D.update(post, "fraction_add", p["a"], p["b"], p["c"], p["d"], Fraction(*m3))
    assert D.summary(after)["most_likely"] == "M3_no_scaling" and D.summary(after)["confident"]


def test_correct_answers_point_to_correct_and_one_slip_does_not_rule_it_out():
    post = D.posterior("fraction_add", [(1, 4, 1, 6, Fraction(5, 12)), (2, 3, 1, 4, Fraction(11, 12))])
    assert D.summary(post)["most_likely"] == D.CORRECT
    slip = D.update(post, "fraction_add", 1, 5, 1, 10, Fraction(2, 15))   # matches M1 once
    assert slip[D.CORRECT] > 0.05


def test_information_gain_is_never_negative_and_zero_when_certain():
    certain = {h: 0.0 for h in D.hypotheses("fraction_add")}
    certain["M1_add_across"] = 1.0
    assert D.expected_information_gain(certain, "fraction_add", 1, 2, 1, 3) == pytest.approx(0.0)
    flat = D.prior("fraction_add")
    for p in B.generate_candidate_batch(10, operation="fraction_add"):
        assert D.expected_information_gain(flat, "fraction_add", p["a"], p["b"], p["c"], p["d"]) >= 0


def test_posterior_api_and_probe_strategy(client):
    issued = client.get("/api/problems/next?operation=fraction_add&target_misc=M1_add_across").json["problem"]
    a, b, c, d = (int(n) for n in re.findall(r"\d+", issued["text"]))
    diag = client.post("/api/diagnose", json={"problem_id": issued["id"], "answer": f"{a + c}/{b + d}"}).json
    assert diag["candidate_misconceptions"][0] == "M1_add_across"
    assert "posterior" in diag["diagnosis"]
    post = client.get("/api/diagnosis/posterior?operation=fraction_add").json
    assert post["answers_used"] >= 1 and post["most_likely"] in post["posterior"]
    probe = client.get("/api/problems/next?operation=fraction_add&strategy=probe").json
    assert probe["strategy"] == "probe" and probe["expected_information_gain_bits"] >= 0
    assert set(probe["problem"]) == {"id", "text", "operation", "difficulty"}   # still no answer sent


# ---------------------------------------------------------------- execution-based Python diagnosis

@pytest.mark.parametrize("code,run,expected,concept", [
    ("def f(n):\n    return f(n-1)", {"success": False, "error_type": "RecursionError", "error_message": "max"}, None, "py_base_case"),
    ("x=[1]\nprint(x[1])", {"success": False, "error_type": "IndexError", "error_message": "out of range", "line": 2}, None, "py_index_bounds"),
    ("def f(x, a=[]):\n    a.append(x)\n    return a", {"success": True, "stdout": "[1]\n[1, 2]"}, "[1]\n[2]", "py_mutable_default"),
    ("def f(x):\n    y = x * 2\nprint(f(2) + 1)", {"success": False, "error_type": "TypeError",
     "error_message": "unsupported operand type(s) for +: 'NoneType' and 'int'"}, None, "py_missing_return"),
    ("print(totl)", {"success": False, "error_type": "NameError", "error_message": "name 'totl' is not defined"}, None, "py_undefined_name"),
    ("print('a' + 1)", {"success": False, "error_type": "TypeError", "error_message": "can only concatenate str"}, None, "py_type_mix"),
])
def test_python_diagnosis_from_the_run(code, run, expected, concept):
    assert PD.diagnose(code, run, expected)["concept"] == concept


def test_python_diagnosis_says_nothing_when_the_output_matches():
    assert PD.diagnose("print(1)", {"success": True, "stdout": "1"}, "1") is None


# ---------------------------------------------------------------- Python templates

@pytest.mark.parametrize("topic", ["py_recursion", "py_indexing", "py_mutability"])
def test_templates_are_solvable_and_their_starter_shows_the_target_mistake(topic):
    for seed in range(6):
        t = P.python_from_template(topic, random.Random(seed))
        assert t is not None
        key = {"grader": "python", "tests": t["tests"], "expected": t["expected"], "topic_id": topic}
        assert P.grade(key, t["solution"])["correct"] is True
        r = P.grade(key, t["starter_code"])
        assert r["correct"] is False and r["detected_bug"] == P.TOPIC_CONCEPT[topic]


# ---------------------------------------------------------------- pre/post study

def _answer(item_text: str, mode: str) -> str:
    nums = [int(n) for n in re.findall(r"\d+", item_text)][:4]
    a, b, c, d = nums
    sub = " - " in item_text
    if mode == "across":
        return f"{a - c}/{b - d}" if sub and b != d else f"{a + c}/{b + d}"
    x = Fraction(a, b) - Fraction(c, d) if sub else Fraction(a, b) + Fraction(c, d)
    return f"{x.numerator}/{x.denominator}"


def test_study_flow_and_report(client):
    pre = client.post("/api/study/test", json={"phase": "pre"}).json
    assert len(pre["items"]) == 6 and all(set(i) == {"id", "number", "text"} for i in pre["items"])
    for item in pre["items"]:
        r = client.post("/api/study/answer", json={"item_id": item["id"], "answer": _answer(item["text"], "across")})
        assert r.json == {"recorded": True}
    again = client.post("/api/study/answer", json={"item_id": pre["items"][0]["id"], "answer": "1/2"}).json
    assert again["recorded"] is False   # only the first answer counts
    post = client.post("/api/study/test", json={"phase": "post"}).json
    for item in post["items"]:
        client.post("/api/study/answer", json={"item_id": item["id"], "answer": _answer(item["text"], "right")})
    me = client.get("/api/study/me").json
    assert me["post"]["accuracy"] == 1.0 and me["pre"]["accuracy"] < me["post"]["accuracy"]
    assert me["pre"]["misconception_error_rate"] > 0 and me["post"]["misconception_error_rate"] == 0
    assert me["pre"]["transfer_accuracy"] is not None
    rep = client.get("/api/study/report").json
    assert rep["learners_with_both_tests"] >= 1 and rep["caveats"]


def test_study_rejects_a_bad_phase(client):
    assert client.post("/api/study/test", json={"phase": "mid"}).status_code == 400


def test_study_page_is_served_and_carries_no_answers(client):
    r = client.get("/study")
    assert r.status_code == 200 and b"/ex/study.js" in r.data
    js = client.get("/ex/study.js").data.decode()
    assert "/api/study/test" in js and "correct" not in js.replace("correctly", "")   # grading stays on the server
