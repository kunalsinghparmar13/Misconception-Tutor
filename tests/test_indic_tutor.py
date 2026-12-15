"""
Tests for the Indic multilingual tutor and the maths/code protection used during translation.
"""

from backend.indic_tutor import (
    INDIC_LANGUAGES,
    localize_tutor_response,
    protect,
    restore,
)


def test_maths_and_code_survive_translation_round_trip():
    """protect()/restore() is what translate_sections uses (the old SymbolicEntityShield duplicate is gone)."""
    raw = "Adding $\\frac{1}{4} + \\frac{1}{6}$ using Python `def add(a, b):` should give 5/12."
    masked, spans = protect(raw)
    assert spans and "5/12" not in masked and "`def add(a, b):`" not in masked
    assert restore(masked, spans) == raw
    # A translation that drops or duplicates a marker is rejected rather than corrupting the maths.
    assert restore(masked.replace("\u27e60\u27e7", ""), spans) is None
    assert restore(masked + " \u27e60\u27e7", spans) is None


def test_supported_indic_languages():
    assert "en" in INDIC_LANGUAGES
    assert "hi" in INDIC_LANGUAGES
    assert "hinglish" in INDIC_LANGUAGES
    assert "ta" in INDIC_LANGUAGES
    assert "te" in INDIC_LANGUAGES
    assert "bn" in INDIC_LANGUAGES
    assert "mr" in INDIC_LANGUAGES
    assert "gu" in INDIC_LANGUAGES
    assert "kn" in INDIC_LANGUAGES
    assert "ml" in INDIC_LANGUAGES
    assert "pa" in INDIC_LANGUAGES
    assert "or" in INDIC_LANGUAGES
    assert "ur" in INDIC_LANGUAGES


class FakeTranslator:
    """Stands in for the tutor model: 'translates' by tagging each line, keeping or breaking the maths markers."""

    configured = True

    def __init__(self, break_maths=False):
        self.break_maths = break_maths
        self.calls = []

    def chat(self, messages, **kw):
        from types import SimpleNamespace

        self.calls.append(messages)
        text = messages[-1]["content"]
        out = "\n".join(line if (not line.strip() or line.startswith("[[")) else f"हिन्दी: {line}" for line in text.split("\n"))
        if self.break_maths:
            out = out.replace("⟦0⟧", "1/5")
        return SimpleNamespace(text=out)


def test_without_a_model_the_english_answer_is_kept_and_marked():
    result = {"misconception": "", "answer": "Solve 3x + 5 = 20: subtract 5 first."}
    out = localize_tutor_response(result, lang="hi", client=None)
    assert out["answer"] == result["answer"]  # never replaced by an unrelated stock lesson
    assert out["localized"] is False and out["language"] == "en" and out["requested_language"] == "hi"


def test_model_translation_keeps_maths_exactly():
    fake = FakeTranslator()
    out = localize_tutor_response({"misconception": "M1_add_across", "answer": "You wrote 1/4 + 1/6 = 2/10.\nThe answer is 5/12."},
                                  lang="hi", client=fake)
    assert out["localized"] is True and out["language"] == "hi"
    assert "हिन्दी:" in out["answer"]
    for maths in ("1/4", "1/6", "2/10", "5/12"):
        assert maths in out["answer"]
    assert "⟦" not in out["answer"]
    assert out["localized_hint"]  # the hand-checked hint for exactly this misconception


def test_translation_that_changes_the_maths_is_rejected():
    out = localize_tutor_response({"misconception": "", "answer": "The answer is 5/12."}, lang="hi",
                                  client=FakeTranslator(break_maths=True))
    assert out["answer"] == "The answer is 5/12." and out["localized"] is False


def test_explainer_sections_are_translated_together():
    from backend.indic_tutor import localize_explanation

    fake = FakeTranslator()
    data = {"text": "full", "sections": {"what_went_wrong": "You added 1/4 and 1/6 across.", "check_yourself": "Is 2/10 bigger?"}}
    out = localize_explanation(data, "ta", client=fake)
    assert len(fake.calls) == 1
    assert out["localized"] is True
    assert out["sections"]["what_went_wrong"].startswith("हिन्दी:") and "1/4" in out["sections"]["what_went_wrong"]
    assert "2/10" in out["sections"]["check_yourself"]


def test_english_is_untouched():
    result = {"answer": "x"}
    assert localize_tutor_response(result, lang="en") is result
