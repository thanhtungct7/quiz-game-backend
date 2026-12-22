"""Where a learner stands on each grammar point, and what practice asks."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from random import Random

import pytest

from app.core.exceptions import GrammarPointNotLearntError
from app.models.content.challenge import Challenge, ChallengeDifficulty, ChallengeType
from app.models.review.grammar import GrammarPoint
from app.models.review.review_item import ReviewItem
from app.repository.review.grammar_repository import LastAnswer
from app.services.review.grammar_service import (
    PRACTICE_SIZE,
    GrammarService,
    _practice_item,
    choose_practice,
    is_weak,
)
from app.services.review.review_keys import AskAs, Candidate, ReviewKind

NOW = datetime(2026, 12, 24, 8, 0, tzinfo=UTC)
CAN = "grammar:can"


class FakeGrammar:
    def __init__(self, recent: dict[str, tuple[int, int]]) -> None:
        self.recent = recent

    async def learnt_points(self, user_id: str) -> Sequence[tuple[GrammarPoint, ReviewItem]]:
        return [
            (
                GrammarPoint(review_key=key, title=key, cefr_level="A1", order_index=i, tip=None),
                ReviewItem(user_id=user_id, review_key=key, box=2, mastered=False),
            )
            for i, key in enumerate(self.recent)
        ]

    async def recent_results(self, user_id: str, last: int) -> dict[str, tuple[int, int]]:
        return {key: result for key, result in self.recent.items() if result[1]}

    async def last_answers(self, user_id: str, review_key: str) -> dict[str, LastAnswer]:
        return {}


class FakeQuestions:
    async def candidates(self, user_id: str, review_keys: list[str]) -> list[Candidate]:
        return [Candidate(f"c{n}", CAN, False) for n in range(3)]

    async def list_by_ids(self, challenge_ids: list[str]) -> list[Challenge]:
        return [
            Challenge(
                id=cid,
                lesson_id="l",
                type=ChallengeType.SELECT,
                question=cid,
                difficulty=ChallengeDifficulty.EASY,
                order_index=1,
                options=[],
            )
            for cid in challenge_ids
        ]


def _service(recent: dict[str, tuple[int, int]], locked: set[str] | None = None) -> GrammarService:
    async def locked_ids(_user_id: str) -> set[str]:
        return locked or set()

    questions = FakeQuestions()
    return GrammarService(
        grammar=FakeGrammar(recent),
        candidates=questions,
        challenges=questions,
        locked_ids=locked_ids,
        rng=Random(1),  # noqa: S311
    )


def test_a_point_is_weak_only_on_enough_answers() -> None:
    assert not is_weak(0, 2)
    assert is_weak(1, 3)
    assert is_weak(6, 10)
    assert not is_weak(7, 10)


async def test_weak_points_come_first_then_the_order_they_were_taught() -> None:
    view = await _service({"a": (9, 10), "b": (5, 10), "c": (0, 0), "d": (1, 10)}).overview("u")

    assert [p.review_key for p in view.points] == ["d", "b", "a", "c"]
    assert [p.weak for p in view.points] == [True, True, False, False]


async def test_practice_asks_about_that_point_and_skips_the_open_exam_paper() -> None:
    session = await _service({CAN: (0, 0)}, locked={"c1"}).practice("u", CAN)

    assert {i.challenge.id for i in session.items} == {"c0", "c2"}
    assert {(i.kind, i.review_key) for i in session.items} == {(ReviewKind.GRAMMAR, CAN)}


async def test_a_point_not_learnt_yet_cannot_be_practised() -> None:
    with pytest.raises(GrammarPointNotLearntError):
        await _service({CAN: (0, 0)}).practice("u", "grammar:passive_simple")


def test_practice_takes_missed_then_new_then_the_longest_ago() -> None:
    last = {
        "recent": LastAnswer(True, NOW),
        "old": LastAnswer(True, NOW - timedelta(days=9)),
        "missed": LastAnswer(False, NOW),
        "judge": LastAnswer(False, NOW),
    }
    pool = [
        Candidate(cid, CAN, cid == "judge") for cid in ("judge", "recent", "old", "new", "missed")
    ]

    chosen = choose_practice(pool, last, Random(1))  # noqa: S311

    assert chosen == ["missed", "new", "old", "recent", "judge"]
    many = [Candidate(str(n), CAN, False) for n in range(30)]
    assert len(choose_practice(many, {}, Random(1))) == PRACTICE_SIZE  # noqa: S311


async def test_a_question_picked_right_before_is_asked_without_its_options() -> None:
    challenge = Challenge(
        id="c", lesson_id="l", type=ChallengeType.SELECT, question="She ... late.",
        difficulty=ChallengeDifficulty.EASY, order_index=1, options=[],
        typing_hint={"pattern": "__", "topic": "To be"},
    )
    item = ReviewItem(user_id="u", review_key=CAN, box=2, mastered=False)

    def asked(last: LastAnswer | None) -> AskAs:
        return _practice_item(challenge, item, last).ask_as

    assert asked(None) is AskAs.CHOICE
    assert asked(LastAnswer(correct=False, answered_at=NOW)) is AskAs.CHOICE
    assert asked(LastAnswer(correct=True, answered_at=NOW)) is AskAs.TYPE
