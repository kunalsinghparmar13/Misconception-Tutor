"""RAG: BM25 search over the misconception library, and the Explainer prompt it feeds."""
from LLM.tutor_agents import retrieval as R


def _lib():
    return R.load_library(include_eedi=False)  # built-in entries only, so the test needs no Kaggle data


def test_fraction_bug_is_found_from_a_learner_message():
    top = _lib().search("I added the fractions 1/2 + 1/3 and got 2/5, adding numerators and denominators", 3)
    assert top[0].id == "M1_add_across"


def test_python_error_message_finds_its_bug():
    top = _lib().search("my code says TypeError: can only concatenate str (not int) to str", 2)
    assert top[0].id == "PY_str_int_concat"


def test_rare_words_count_more_than_common_ones():
    bm = R.BM25([["fraction", "add"], ["fraction", "divide", "flip"], ["fraction", "multiply"]])
    s = bm.scores(["fraction", "flip"])
    assert s[1] > s[0] and s[1] > s[2]


def test_held_out_split_is_fixed_and_about_a_fifth():
    picked = [R.held_out(str(i)) for i in range(5000)]
    assert picked == [R.held_out(str(i)) for i in range(5000)]
    assert 0.15 < sum(picked) / 5000 < 0.25


def test_context_block_lists_matches_and_can_be_switched_off(monkeypatch):
    monkeypatch.setattr(R, "library", _lib)
    block = R.context_block("1/2 ÷ 1/3, I multiplied straight across without flipping")
    assert block.startswith("Known misconceptions") and "without flipping" in block
    monkeypatch.setenv("TUTOR_RAG", "0")
    assert R.context_block("anything") == ""


def _capture():
    from LLM.tutor_agents import ModelClient
    seen = []

    def transport(messages, max_tokens, temperature):
        seen.append(messages[-1]["content"])
        return "Misconception: Adds across\nWhat went wrong: x\nWhy you made this mistake: y\nHow to think about it correctly: z\nCheck yourself: q?"
    return ModelClient(transport=transport), seen


def test_explainer_gets_library_matches_for_a_wrong_answer(monkeypatch):
    from LLM.tutor_agents import grounding as gr
    from LLM.tutor_agents.agents import ExplainerAgent
    monkeypatch.setattr(R, "library", _lib)
    c, seen = _capture()
    ExplainerAgent(c).run("1/2 + 1/3 = 2/5", gr.ground("1/2 + 1/3 = 2/5", "Mathematics"))
    assert "Known misconceptions" in seen[0] and "adds the denominators" in seen[0]


def test_explainer_gets_no_library_when_the_learner_is_right(monkeypatch):
    from LLM.tutor_agents import grounding as gr
    from LLM.tutor_agents.agents import ExplainerAgent
    monkeypatch.setattr(R, "library", _lib)
    c, seen = _capture()
    ExplainerAgent(c).run("1/2 + 1/3 = 5/6", gr.ground("1/2 + 1/3 = 5/6", "Mathematics"))
    assert "Known misconceptions" not in seen[0]
