"""Which questions may be typed: only those with one sensible answer."""

import pytest

from scripts.typing_hints import typing_hint

TITLE = "Điểm ngữ pháp"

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
