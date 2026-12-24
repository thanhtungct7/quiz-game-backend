"""Which questions may be typed: only those with one sensible answer."""

import pytest

from scripts.typing_hints import typing_hint

TITLE = "Điểm ngữ pháp"


def _hint(point: str | None, question: str, right: str, *wrong: str) -> dict[str, str] | None:
    return typing_hint(question, right, wrong, point=point, title=TITLE)


def test_a_form_is_typed_from_a_wrong_form_of_the_same_word() -> None:
    assert _hint(
        "past_continuous", "I ___ home at 7 yesterday.", "was driving", "drove", "driven", "drive"
    ) == {"topic": TITLE, "pattern": "___ _______", "fix": "drive"}


def test_be_do_and_have_are_told_apart_by_length() -> None:
    assert _hint("be_present", "We ... late.", "aren't", "isn't", "am not") == {
        "topic": TITLE,
        "pattern": "____'_",
    }


def test_a_phrase_gives_its_first_letter() -> None:
    assert _hint(None, "She burst ___ tears.", "into", "out") == {"pattern": "i___"}


@pytest.mark.parametrize(
    ("point", "question", "right", "wrong"),
    [
        # "that" would be right too.
        ("relative_basic", "The man ___ lives here.", "who", "which"),
        ("modal_basic", "You ___ stop.", "must", "mustn't"),
        # "had" fits as well and is as long.
        ("sva_basic", "She ... a car.", "has", "have"),
        # The other verb gives no idea which verb is wanted.
        ("past_simple", "He ___ home.", "went", "came"),
        ("past_simple", "He ___ and ___ home.", "walked", "walk"),
        ("past_simple", "Which is right?", "walked", "walk"),
        ("word_form", "It was ___.", "attractive - very", "attract"),
        (None, "It is ...", "a piece of old cake", "cake"),
    ],
)
def test_nothing_ambiguous_is_typed(
    point: str | None, question: str, right: str, wrong: str
) -> None:
    assert _hint(point, question, right, wrong) is None
