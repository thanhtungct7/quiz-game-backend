"""How a learner stands on each grammar point, and practice on just one.

Only points of completed lessons appear, and practice only asks questions of
those lessons: a later lesson on the same point has not been learnt yet.
Practice answers go through `ReviewService.answer_review` like any review, so a
miss lands in the notebook and brings the point back tomorrow.
"""

from collections.abc import Awaitable, Callable, Sequence
from random import Random
from typing import Protocol

from app.core.exceptions import GrammarPointNotLearntError
from app.models.content.challenge import Challenge
from app.models.review.grammar import GrammarPoint
from app.models.review.review_item import ReviewItem
from app.repository.review.grammar_repository import LastAnswer
from app.schemas.content.lesson_guide import GrammarTip
from app.schemas.review.grammar import GrammarOverview, GrammarPointStats
from app.schemas.review.review import ReviewSession, ReviewSessionItem
from app.services.content.challenge_presenter import to_public_challenge
from app.services.review.review_keys import AskAs, Candidate, ReviewKind
from app.services.review.review_service import typing_hint

RECENT_ANSWERS = 10
PRACTICE_SIZE = 10
# Below this share of recent answers right a point is weak, once there are
# enough of them to mean anything.
WEAK_BELOW = 0.7
MIN_ANSWERS_TO_JUDGE = 3


def is_weak(right: int, total: int) -> bool:
    return total >= MIN_ANSWERS_TO_JUDGE and right / total < WEAK_BELOW


def choose_practice(
    candidates: Sequence[Candidate], last: dict[str, LastAnswer], rng: Random
) -> list[str]:
    """Missed last time first, then never asked, then right the longest ago.
    True/false, being half luck, only fills what is left."""

    def rank(candidate: Candidate) -> tuple[bool, int, float, float]:
        answer = last.get(candidate.challenge_id)
        if answer is None:
            return candidate.is_judgement, 1, 0.0, rng.random()
        order = 2 if answer.correct else 0
        return candidate.is_judgement, order, answer.answered_at.timestamp(), rng.random()

    return [c.challenge_id for c in sorted(candidates, key=rank)[:PRACTICE_SIZE]]


class GrammarService:
    def __init__(
        self,
        *,
        grammar: "_Grammar",
        candidates: "_Candidates",
        challenges: "_Challenges",
        locked_ids: Callable[[str], Awaitable[set[str]]],
        rng: Random | None = None,
    ) -> None:
        self.grammar = grammar
        self.candidates = candidates
        self.challenges = challenges
        self.locked_ids = locked_ids
        self.rng = rng or Random()  # noqa: S311 -- question order, not security

    async def overview(self, user_id: str) -> GrammarOverview:
        """Every learnt point: the weak ones first, worst at the top, then the
        rest in the order they were taught."""
        recent = await self.grammar.recent_results(user_id, RECENT_ANSWERS)
        points = []
        for point, item in await self.grammar.learnt_points(user_id):
            right, total = recent.get(point.review_key, (0, 0))
            points.append(
                GrammarPointStats(
                    review_key=point.review_key,
                    title=point.title,
                    cefr_level=point.cefr_level,
                    recent_correct=right,
                    recent_total=total,
                    weak=is_weak(right, total),
                    box=item.box,
                    mastered=item.mastered,
                    tip=GrammarTip.model_validate(point.tip) if point.tip else None,
                )
            )
        points.sort(key=lambda p: p.recent_correct / p.recent_total if p.weak else 1.0)
        return GrammarOverview(points=points)

    async def practice(self, user_id: str, review_key: str) -> ReviewSession:
        item = next(
            (
                item
                for point, item in await self.grammar.learnt_points(user_id)
                if point.review_key == review_key
            ),
            None,
        )
        if item is None:
            raise GrammarPointNotLearntError(review_key)
        locked = await self.locked_ids(user_id)
        last = await self.grammar.last_answers(user_id, review_key)
        chosen = choose_practice(
            [
                c
                for c in await self.candidates.candidates(user_id, [review_key])
                if c.challenge_id not in locked
            ],
            last,
            self.rng,
        )
        found = {c.id: c for c in await self.challenges.list_by_ids(chosen)}
        items = [
            _practice_item(found[challenge_id], item, last.get(challenge_id))
            for challenge_id in chosen
            if challenge_id in found
        ]
        return ReviewSession(due_count=len(items), items=items)


def _practice_item(
    challenge: Challenge, item: ReviewItem, last: LastAnswer | None
) -> ReviewSessionItem:
    """A question picked right last time is asked again without its options."""
    typing = typing_hint(challenge) if last is not None and last.correct else None
    return ReviewSessionItem(
        challenge=to_public_challenge(challenge),
        box=item.box,
        kind=ReviewKind.GRAMMAR,
        review_key=item.review_key,
        ask_as=AskAs.CHOICE if typing is None else AskAs.TYPE,
        typing=typing,
    )


class _Grammar(Protocol):
    async def learnt_points(self, user_id: str) -> Sequence[tuple[GrammarPoint, ReviewItem]]: ...
    async def recent_results(self, user_id: str, last: int) -> dict[str, tuple[int, int]]: ...
    async def last_answers(self, user_id: str, review_key: str) -> dict[str, LastAnswer]: ...


class _Candidates(Protocol):
    async def candidates(self, user_id: str, review_keys: list[str]) -> list[Candidate]: ...


class _Challenges(Protocol):
    async def list_by_ids(self, challenge_ids: list[str]) -> list[Challenge]: ...
