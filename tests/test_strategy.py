"""strategy: question types, format normalising, checks that only use the question, retry and voting."""
from LLM.tutor_agents import strategy as S

PROGRAM = ("Read N and print N*2.\n\nSample Input 1\n\n3\n\nSample Output 1\n\n6\n\n"
           "Write a complete Python 3 program that reads from standard input and prints the answer. "
           "Put the whole program in one ```python code block.")
CHOICE = "Which is larger?\nA. 1\nB. 2\n\nThink it through briefly, then write the final line exactly as 'Answer: <letter>'."
COMPLETE = 'Complete this function.\n```python\ndef double(x):\n    """\n    >>> double(2)\n    4\n    """\n```'


def test_types_are_read_from_the_requested_format():
    assert S.question_type(PROGRAM) == "code_program"
    assert S.question_type(CHOICE) == "choice"
    assert S.question_type(COMPLETE) == "code_complete"
    assert S.question_type("Learner: help\n\nYour next message:") == "socratic"
    assert S.question_type("x. Write the final line exactly as 'Answer: valid', 'Answer: invalid' or 'Answer: unknown'.") == "label"
    assert S.question_type("What is 2+2?\n\nSolve it step by step, then write 'Answer: <answer>'.") == "math"


def test_unfenced_code_is_put_in_a_fence():
    reply = "Here it is:\nn = int(input())\nprint(n * 2)"
    assert S.normalise("code_program", reply).startswith("```python\nn = int(input())")


def test_program_is_checked_on_the_sample_written_in_the_task():
    assert S.check("code_program", PROGRAM, "```python\nprint(int(input()) * 2)\n```") is None
    problem = S.check("code_program", PROGRAM, "```python\nprint(int(input()) + 2)\n```")
    assert "sample input 1" in problem and "'5'" in problem


def test_docstring_examples_are_used_for_function_completion():
    assert S.check("code_complete", COMPLETE, "```python\n    return x * 2\n```") is None
    assert "should give 4" in S.check("code_complete", COMPLETE, "```python\n    return x + 3\n```")


def test_socratic_reply_must_ask_and_not_give_the_fix():
    assert S.check("socratic", "", "What does line 2 compare?") is None
    assert S.check("socratic", "", "You should be using == instead of =.") is not None


def test_retry_replaces_a_failing_answer_with_a_passing_one():
    replies = iter(["```python\nprint(int(input()) + 2)\n```", "```python\nprint(int(input()) * 2)\n```"])
    out = S.solve(PROGRAM, lambda m, msgs, t: next(replies), "sys")
    assert out.model == "humex" and out.problems and "* 2" in out.final


def test_vote_needs_a_majority_to_replace_the_first_answer():
    answers = iter(["Answer: A", "Answer: B", "Answer: B"])
    assert S.solve(CHOICE, lambda m, msgs, t: next(answers), "sys").final == "Answer: B"
    answers = iter(["Answer: A", "Answer: B", "Answer: C"])
    assert S.solve(CHOICE, lambda m, msgs, t: next(answers), "sys").final == "Answer: A"
