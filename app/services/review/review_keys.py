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


@dataclass(frozen=True)
class Candidate:
    """A question that could be asked for a review key."""

    challenge_id: str
    review_key: str
    # True/false is half luck, so it is only asked when nothing else can be.
    is_judgement: bool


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
    there is nothing else to ask.
    """
    seen = {missed_id, asked_id or missed_id}
    return pick([c for c in candidates if c.challenge_id not in seen], asked_id, taken) or missed_id
