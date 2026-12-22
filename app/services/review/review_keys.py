"""What a question is about, as stored in `Challenge.review_key`.

`word:<deck id>`, `phrase:<phrase>` or `grammar:<topic>`. Questions about
nothing that can be asked again another way (reading, most word-choice) have no
key and are only ever reviewed as mistakes.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

GRAMMAR_PREFIX = "grammar:"
JUDGEMENT_TAG = "true_false"
PICTURE_TAG = "picture"


class ReviewKind(StrEnum):
    WORD = "WORD"
    PHRASE = "PHRASE"
    GRAMMAR = "GRAMMAR"
    # One missed question, asked again exactly as it was.
    MISTAKE = "MISTAKE"


def kind_of(review_key: str) -> ReviewKind:
    return ReviewKind(review_key.split(":", 1)[0].upper())


def is_grammar(review_key: str | None) -> bool:
    return review_key is not None and review_key.startswith(GRAMMAR_PREFIX)


class AskAs(StrEnum):
    """How a session puts a question to the learner."""

    CHOICE = "CHOICE"
    # The word is heard, not shown, and its picture is chosen.
    LISTEN = "LISTEN"
    # The answer is typed, from the question's `TypingHint`.
    TYPE = "TYPE"


# An item gets harder to answer as it is remembered better: recognised at first,
# then (words only) heard, then written.
LISTEN_BOX = 3
TYPE_FROM_BOX = 4


@dataclass(frozen=True)
class Candidate:
    """A question that could be asked for a review key."""

    challenge_id: str
    review_key: str
    # True/false is half luck, so it is only asked when nothing else can be.
    is_judgement: bool
    # It has a `Challenge.typing_hint`.
    is_typable: bool = False
    # A word to match with its picture.
    is_picture: bool = False


def pick(
    candidates: Sequence[Candidate], last_challenge_id: str | None, taken: set[str]
) -> str | None:
    """The question after the last one asked, round and round, so every way of
    asking comes up before any repeats."""
    free = [c for c in candidates if c.challenge_id not in taken]
    usable = [c for c in free if not c.is_judgement] or free
    ids = sorted(c.challenge_id for c in usable)
    if not ids:
        return None
    return next((cid for cid in ids if last_challenge_id and cid > last_challenge_id), ids[0])


def choose_retry(
    candidates: Sequence[Candidate], missed_id: str, asked_id: str | None, taken: set[str]
) -> str:
    """What to ask about a missed question, given what was `asked` last.

    The learner has seen the answers to both, so either comes back only when
    there is nothing else to ask -- except typed: a word or phrase is spelled
    out again until it is right rather than picked from a list.
    """
    seen = {missed_id, asked_id or missed_id}
    unseen = [c for c in candidates if c.challenge_id not in seen]
    typable = [c for c in candidates if c.is_typable and not is_grammar(c.review_key)]
    return (
        pick([c for c in unseen if c.is_typable], asked_id, taken)
        or pick(typable, asked_id, taken)
        or pick(unseen, asked_id, taken)
        or missed_id
    )


def choose_question(
    candidates: Sequence[Candidate], box: int, last_challenge_id: str | None, taken: set[str]
) -> tuple[str, AskAs] | None:
    """The question to ask about an item in `box`, and how to ask it."""
    if box == LISTEN_BOX:
        heard = pick([c for c in candidates if c.is_picture], last_challenge_id, taken)
        if heard is not None:
            return heard, AskAs.LISTEN
    if box >= TYPE_FROM_BOX:
        typed = pick([c for c in candidates if c.is_typable], last_challenge_id, taken)
        if typed is not None:
            return typed, AskAs.TYPE
    picked = pick(candidates, last_challenge_id, taken)
    return None if picked is None else (picked, AskAs.CHOICE)
