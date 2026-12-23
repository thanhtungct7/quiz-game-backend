"""Which grammar and phrase questions can be answered by typing, and with what hint.

A typed answer is graded against one stored word, so a question qualifies only
when its hint leaves that word as the one sensible answer. Three hints do:

* **fix** -- a wrong form of the same word ("writes"), for points about forms.
  The verb is given, the form is what has to be remembered.
* **letters only** -- for "be", "do" and "have", where the point's title says
  the tense and the length tells "is" from "isn't".
* **first letter** -- for the missing word of a set phrase.

Points where several words fit a gap whatever the hint (modals, relative
pronouns, linkers, prepositions of place, possessives...) are left out.
"""

import re
from collections.abc import Sequence

MAX_WORDS = 3
MIN_STEM = 3

_GAP = re.compile(r"_{2,}|\.{3,}|…")
_ANSWER = re.compile(r"[A-Za-z][A-Za-z' ]*")

_FORM_POINTS = frozenset(
    """adj_adv comparison_basic conditional_1 conditional_2 conditional_3 ed_ing
    future_advanced future_time_clause irregular_verb noun_advanced passive_advanced
    passive_other passive_simple past_continuous past_mixed past_perfect past_perfect_cont
    past_simple perfect_continuous perfect_simple plural_irregular plural_regular
    present_continuous present_mixed present_simple spelling subjunctive
    sva_basic sva_special verb_pattern verb_pattern_adv verb_pattern_basic wish
    word_form""".split()
)
_AUXILIARY_POINTS = frozenset(
    "be_present perfect_simple present_simple sva_basic sva_past_be past_simple".split()
)

_FAMILIES = {
    "be": "am is are was were be been being isn't aren't wasn't weren't",
    "have": "have has had having haven't hasn't hadn't",
    "do": "do does did don't doesn't didn't",
}
_FAMILY_OF = {form: name for name, forms in _FAMILIES.items() for form in forms.split()}
# Words that carry tense or voice around the one being tested.
_HELPERS = frozenset(_FAMILY_OF) | {"will", "won't", "would", "wouldn't", "to", "not", "going"}


def typing_hint(
    question: str, right: str, wrong: Sequence[str], *, point: str | None, title: str
) -> dict[str, str] | None:
    """The stored `Challenge.typing_hint`, or None when typing would be unfair.

    `point` is the grammar point, or None for a set phrase.
    """
    if len(_GAP.findall(question)) != 1:
        return None
    answer = right.replace("’", "'").strip()
    if not _ANSWER.fullmatch(answer) or len(answer.split()) > MAX_WORDS:
        return None
    if point is None:
        return {"pattern": letters(answer, first=True)}

    hint = {"topic": title, "pattern": letters(answer)}
    words = answer.lower().split()
    if all(word in _FAMILY_OF for word in words):
        clear = point in _AUXILIARY_POINTS and len(words) == 1
        # "He ___ a car": without a tense, "had" fits as well and is as long.
        if point == "sva_basic" and words[0] in {"has", "hasn't"}:
            clear = False
        return hint if clear else None
    if point not in _FORM_POINTS:
        return None
    given = _same_word(words, wrong)
    return None if given is None else {**hint, "fix": given}


def letters(text: str, *, first: bool = False) -> str:
    """One underscore per letter, keeping the first letter if asked to."""
    blank = "".join("_" if char.isalpha() else char for char in text)
    return text[:1] + blank[1:] if first else blank


def _same_word(answer: Sequence[str], wrong: Sequence[str]) -> str | None:
    """The shortest wrong option made of the same words in other forms."""
    tested = [word for word in answer if word not in _HELPERS]
    if not tested:
        return None
    fits = [
        option.strip()
        for option in wrong
        if _ANSWER.fullmatch(option.replace("’", "'").strip())
        and all(any(_related(word, other) for other in option.lower().split()) for word in tested)
    ]
    return min(fits, key=lambda option: (len(option.split()), len(option)), default=None)


def _related(one: str, other: str) -> bool:
    shared = 0
    for a, b in zip(one, other, strict=False):
        if a != b:
            break
        shared += 1
    return shared >= min(MIN_STEM, len(one), len(other)) and shared >= 2
