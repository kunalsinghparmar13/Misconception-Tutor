"""check_overlap finds exact, near and same-template test cases in training data."""
from LLM.eval.check_overlap import find_overlap


def _chat(text):
    return {"messages": [{"role": "system", "content": "tutor"}, {"role": "user", "content": text},
                         {"role": "assistant", "content": "hint"}]}


TRAIN = [_chat("What is 3/6 + 1/8? I got 2/7"),
         _chat("My loop prints every item in the list twice and I do not know why it happens at all"),
         {"prompt": "Solve 4x + 7 = 31. My answer is x = 9"}]


def test_exact_ignores_case_spacing_and_punctuation():
    found = find_overlap(TRAIN, [{"id": "a", "message": "what is 3/6 + 1/8 ?  i got 2/7!"}])
    assert [c[0] for c in found["exact"]] == ["a"]


def test_one_changed_word_is_a_near_duplicate():
    msg = "My loop prints every item in the list twice and I do not know why it happens at all today"
    found = find_overlap(TRAIN, [{"id": "b", "message": msg}])
    assert [c[0] for c in found["near"]] == ["b"]


def test_other_numbers_are_only_the_same_template():
    found = find_overlap(TRAIN, [{"id": "c", "message": "Solve 5x + 2 = 22. My answer is x = 6"}])
    assert found["exact"] == [] and found["near"] == []
    assert [c[0] for c in found["template"]] == ["c"]


def test_unrelated_case_is_clean():
    found = find_overlap(TRAIN, [{"id": "d", "message": "Why does my dictionary lookup raise a KeyError?"}])
    assert found == {"exact": [], "near": [], "template": []}
