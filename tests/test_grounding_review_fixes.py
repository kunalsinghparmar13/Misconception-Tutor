"""Fixes from the external review: no false 'verified' facts, mixed numbers, and honest ambiguity."""
from fractions import Fraction

from backend import backend_code
from tutor_agents import grounding as gr


def test_of_between_fractions_is_multiplication():
    g = gr.ground("What is 1/2 of 3/4? I got 3/8")
    assert g.expression == "1/2 × 3/4" and g.verified_answer == "3/8" and g.student_correct is True


def test_word_operators_are_read():
    assert gr.ground("what is 3/5 plus 1/10").verified_answer == "7/10"
    assert gr.ground("what is 2/3 divided by 1/3").verified_answer == "2"
    assert gr.ground("what is 2/3 times 3/4").verified_answer == "1/2"
    assert gr.ground("what is 5/6 minus 1/3").verified_answer == "1/2"


def test_a_bare_fraction_is_never_reported_as_the_answer():
    assert gr.ground("what is 1/2").verified_answer is None
    assert gr.ground("what is 1/2 squared? 3/4").verified_answer is None


def test_words_that_are_not_operations_are_left_alone():
    assert gr.words_to_symbols("half of 8 students") == "half of 8 students"
    assert gr.words_to_symbols("3 over 4") == "3 over 4"
    assert gr.words_to_symbols("2 of 5 students") == "2 of 5 students"


def test_mixed_numbers():
    assert gr.parse_number("1 1/2") == Fraction(3, 2)
    assert gr.parse_number("-2 1/4") == Fraction(-9, 4)
    assert gr.parse_number("1/2") == Fraction(1, 2)
    g = gr.ground("What is 1/2 + 1/4? I got 1 1/2")
    assert g.student_answer == "3/2" and g.student_correct is False
    g = gr.ground("1 1/2 + 1/4 = 1 3/4")
    assert g.expression == "3/2 + 1/4" and g.student_correct is True


def test_an_answer_that_fits_two_rules_reports_both():
    assert backend_code.match_bugs("fraction_add", 1, 2, 1, 3, Fraction(1, 3)) == [
        "M2_tops_add_bottoms_multiply", "M3_no_scaling"]
    assert backend_code.bug_confidence(False, ["M2_tops_add_bottoms_multiply", "M3_no_scaling"]) == 0.47
    assert backend_code.bug_confidence(False, ["M1_add_across"]) == 0.95
    assert backend_code.bug_confidence(False, []) == 0.4
    assert backend_code.bug_confidence(True, []) == 1.0
    g = gr.ground("1/2 + 1/3 = 2/6")
    assert g.candidates == ["M2_tops_add_bottoms_multiply", "M3_no_scaling"]
    assert any("more than one buggy rule" in f for f in g.facts)


def test_a_single_rule_is_still_named_with_certainty():
    g = gr.ground("1/4 + 1/6, I got 2/10")
    assert g.candidates == ["M1_add_across"] and g.misconception_id == "M1_add_across"
    assert not any("more than one" in f for f in g.facts)
