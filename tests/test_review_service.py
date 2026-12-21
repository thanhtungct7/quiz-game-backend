"""The remediation gate, the mistake notebook and the spaced review, against
in-memory fakes of the repositories."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest

from app.core.exceptions import (
    ChallengeLockedByExamError,
    ChallengeNotInRemediationError,
    MistakeNotFoundError,
    RemediationNotFoundError,
)
from app.models.content.challenge import Challenge, ChallengeDifficulty, ChallengeType
from app.models.content.challenge_option import ChallengeOption
from app.models.content.lesson import Lesson
from app.models.review.lesson_remediation import (
    LessonRemediation,
    LessonRemediationItem,
    RemediationStatus,
)
from app.models.review.user_mistake import UserMistake
from app.schemas.review.review import MistakeFilter, ReviewAnswerRequest
from app.services.review.review_service import ReviewService

USER = "alice"
LESSON = "lesson-1"
NOW = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)


def _challenge(challenge_id: str, lesson_id: str = LESSON) -> Challenge:
    challenge = Challenge(
        id=challenge_id,
        lesson_id=lesson_id,
        type=ChallengeType.SELECT,
        question=f"Question {challenge_id}",
        explanation=f"because {challenge_id}",
        difficulty=ChallengeDifficulty.EASY,
        order_index=1,
        options=[
            ChallengeOption(id=f"{challenge_id}-a", text="A", correct=True, order_index=1),
            ChallengeOption(id=f"{challenge_id}-b", text="B", correct=False, order_index=2),
        ],
    )
    challenge.lesson = Lesson(id=lesson_id, title="Present simple", unit_id="u", order_index=1)
    return challenge


def _right(challenge_id: str) -> ReviewAnswerRequest:
    return ReviewAnswerRequest(challenge_id=challenge_id, selected_option_id=f"{challenge_id}-a")


def _wrong(challenge_id: str) -> ReviewAnswerRequest:
    return ReviewAnswerRequest(challenge_id=challenge_id, selected_option_id=f"{challenge_id}-b")


class FakeChallenges:
    def __init__(self, challenges: list[Challenge]) -> None:
        self.by_id = {c.id: c for c in challenges}

    async def get_by_id(self, challenge_id: str) -> Challenge | None:
        return self.by_id.get(challenge_id)

    async def list_by_ids(self, challenge_ids: list[str]) -> list[Challenge]:
        return [self.by_id[cid] for cid in challenge_ids if cid in self.by_id]


@dataclass
class FakeLessonRow:
    completed_at: datetime | None


class FakeProgress:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], FakeLessonRow] = {}

    async def get_lesson_progress(self, user_id: str, lesson_id: str) -> FakeLessonRow | None:
        return self.rows.get((user_id, lesson_id))


class FakeStore:
    def __init__(self) -> None:
        self.mistakes: list[UserMistake] = []
        self.gates: list[LessonRemediation] = []
        self.commits = 0

    async def commit(self) -> None:
        self.commits += 1

    def add(self, row: object) -> None:
        if isinstance(row, UserMistake):
            self.mistakes.append(row)
        elif isinstance(row, LessonRemediation):
            self.gates.append(row)

    async def list_mistakes_for(self, user_id: str, challenge_ids: list[str]) -> list[UserMistake]:
        return [
            m for m in self.mistakes if m.user_id == user_id and m.challenge_id in challenge_ids
        ]

    async def get_mistake(self, user_id: str, challenge_id: str) -> UserMistake | None:
        return next(
            (m for m in self.mistakes if m.user_id == user_id and m.challenge_id == challenge_id),
            None,
        )

    async def page_mistakes(
        self, user_id: str, *, mastered: bool | None, limit: int, offset: int
    ) -> tuple[list[tuple[UserMistake, Challenge]], int]:
        rows = [
            m
            for m in self.mistakes
            if m.user_id == user_id and (mastered is None or m.mastered is mastered)
        ]
        rows.sort(key=lambda m: m.last_wrong_at, reverse=True)
        page = rows[offset : offset + limit]
        return [(m, _challenge(m.challenge_id, m.lesson_id)) for m in page], len(rows)

    async def list_due(
        self, user_id: str, now: datetime, *, limit: int, exclude: set[str]
    ) -> list[UserMistake]:
        due = [
            m
            for m in self.mistakes
            if m.user_id == user_id
            and not m.mastered
            and m.due_at is not None
            and m.due_at <= now
            and m.challenge_id not in exclude
        ]
        due.sort(key=lambda m: m.due_at or now)
        return due[:limit]

    async def counts(self, user_id: str, now: datetime) -> tuple[int, int, int]:
        mine = [m for m in self.mistakes if m.user_id == user_id]
        due = sum(1 for m in mine if not m.mastered and m.due_at is not None and m.due_at <= now)
        return due, sum(1 for m in mine if not m.mastered), sum(1 for m in mine if m.mastered)

    async def get_open_remediation(self, user_id: str, lesson_id: str) -> LessonRemediation | None:
        return next(
            (
                g
                for g in self.gates
                if g.user_id == user_id
                and g.lesson_id == lesson_id
                and g.status is RemediationStatus.OPEN
            ),
            None,
        )

    async def list_open_remediations(self, user_id: str) -> list[LessonRemediation]:
        return [
            g for g in self.gates if g.user_id == user_id and g.status is RemediationStatus.OPEN
        ]

    async def count_open_remediations(self, user_id: str) -> int:
        return len(await self.list_open_remediations(user_id))


class Harness:
    def __init__(self, challenge_ids: list[str], locked: set[str] | None = None) -> None:
        self.now = NOW
        self.store = FakeStore()
        self.progress = FakeProgress()
        self.completed: list[tuple[str, str]] = []
        self.locked = locked or set()

        async def complete(user_id: str, lesson_id: str) -> None:
            self.completed.append((user_id, lesson_id))
            self.progress.rows[(user_id, lesson_id)] = FakeLessonRow(completed_at=self.now)

        async def locked_ids(_user_id: str) -> set[str]:
            return self.locked

        self.service = ReviewService(
            review=self.store,
            challenges=FakeChallenges([_challenge(cid) for cid in challenge_ids]),
            progress=self.progress,
            complete_lesson=complete,
            locked_ids=locked_ids,
            clock=lambda: self.now,
        )

    def mistake(self, challenge_id: str) -> UserMistake:
        found = next(m for m in self.store.mistakes if m.challenge_id == challenge_id)
        return found


# --- the gate -------------------------------------------------------------------


async def test_a_win_with_misses_opens_a_gate_and_does_not_complete() -> None:
    h = Harness(["q1", "q2", "q3"])

    gate = await h.service.settle_battle(USER, LESSON, "b1", ["q1", "q3"], won=True)

    assert gate is not None
    assert (gate.total, gate.remaining) == (2, 2)
    assert h.completed == []
    assert [m.challenge_id for m in h.store.mistakes] == ["q1", "q3"]


async def test_a_clean_win_needs_no_gate() -> None:
    h = Harness(["q1"])
    assert await h.service.settle_battle(USER, LESSON, "b1", [], won=True) is None
    assert h.store.gates == []


async def test_a_lost_battle_only_fills_the_notebook() -> None:
    h = Harness(["q1"])
    assert await h.service.settle_battle(USER, LESSON, "b1", ["q1"], won=False) is None
    assert h.store.gates == []
    assert h.mistake("q1").wrong_count == 1


async def test_a_lesson_completed_before_is_never_gated() -> None:
    h = Harness(["q1"])
    h.progress.rows[(USER, LESSON)] = FakeLessonRow(completed_at=NOW - timedelta(days=1))

    assert await h.service.settle_battle(USER, LESSON, "b1", ["q1"], won=True) is None
    assert h.store.gates == []
    assert h.mistake("q1").wrong_count == 1


async def test_a_second_win_grows_the_open_gate_instead_of_opening_another() -> None:
    h = Harness(["q1", "q2"])
    await h.service.settle_battle(USER, LESSON, "b1", ["q1"], won=True)

    gate = await h.service.settle_battle(USER, LESSON, "b2", ["q1", "q2"], won=True)

    assert len(h.store.gates) == 1
    assert gate is not None and gate.total == 2
    assert h.mistake("q1").wrong_count == 2


async def test_a_clean_win_does_not_skip_an_open_gate() -> None:
    h = Harness(["q1"])
    await h.service.settle_battle(USER, LESSON, "b1", ["q1"], won=True)

    gate = await h.service.settle_battle(USER, LESSON, "b2", [], won=True)

    assert gate is not None and gate.remaining == 1


async def test_a_wrong_fix_keeps_the_question_and_shows_the_answer() -> None:
    h = Harness(["q1", "q2"])
    await h.service.settle_battle(USER, LESSON, "b1", ["q1", "q2"], won=True)

    result = await h.service.answer_remediation(USER, LESSON, _wrong("q1"))

    assert result.correct is False
    assert result.correct_option_ids == ["q1-a"]
    assert result.explanation == "because q1"
    assert (result.remaining, result.completed) == (2, False)
    assert h.mistake("q1").wrong_count == 2
    assert h.completed == []


async def test_fixing_the_last_question_completes_the_lesson_once() -> None:
    h = Harness(["q1", "q2"])
    await h.service.settle_battle(USER, LESSON, "b1", ["q1", "q2"], won=True)

    first = await h.service.answer_remediation(USER, LESSON, _right("q1"))
    again = await h.service.answer_remediation(USER, LESSON, _right("q1"))
    last = await h.service.answer_remediation(USER, LESSON, _right("q2"))

    assert (first.remaining, again.remaining) == (1, 1)
    assert last.completed is True and last.remaining == 0
    assert h.completed == [(USER, LESSON)]
    assert h.store.gates[0].status is RemediationStatus.COMPLETED
    with pytest.raises(RemediationNotFoundError):
        await h.service.answer_remediation(USER, LESSON, _right("q2"))


async def test_fixing_does_not_promote_the_review_box() -> None:
    h = Harness(["q1"])
    await h.service.settle_battle(USER, LESSON, "b1", ["q1"], won=True)
    await h.service.answer_remediation(USER, LESSON, _right("q1"))

    assert h.mistake("q1").box == 1
    assert h.mistake("q1").mastered is False


async def test_progress_in_a_gate_survives_leaving_it() -> None:
    h = Harness(["q1", "q2"])
    await h.service.settle_battle(USER, LESSON, "b1", ["q1", "q2"], won=True)
    await h.service.answer_remediation(USER, LESSON, _right("q1"))

    gate = await h.service.get_remediation(USER, LESSON)

    assert gate.remaining == 1
    assert [(i.challenge.id, i.cleared) for i in gate.items] == [("q1", True), ("q2", False)]
    # The public view never carries the answer.
    assert "correct" not in gate.items[0].challenge.options[0].model_dump()
    [brief] = await h.service.list_open_remediations(USER)
    assert (brief.lesson_id, brief.remaining) == (LESSON, 1)


async def test_answering_a_question_outside_the_gate_is_refused() -> None:
    h = Harness(["q1", "q2"])
    await h.service.settle_battle(USER, LESSON, "b1", ["q1"], won=True)
    with pytest.raises(ChallengeNotInRemediationError):
        await h.service.answer_remediation(USER, LESSON, _right("q2"))


async def test_a_question_on_an_open_exam_paper_is_refused() -> None:
    h = Harness(["q1"], locked={"q1"})
    await h.service.settle_battle(USER, LESSON, "b1", ["q1"], won=True)

    with pytest.raises(ChallengeLockedByExamError):
        await h.service.answer_remediation(USER, LESSON, _right("q1"))
    gate = await h.service.get_remediation(USER, LESSON)
    assert gate.items == [] and gate.remaining == 1


async def test_a_gate_whose_questions_were_all_deleted_completes() -> None:
    h = Harness(["q1"])
    await h.service.settle_battle(USER, LESSON, "b1", ["q1"], won=True)
    h.store.gates[0].items.clear()

    gate = await h.service.get_remediation(USER, LESSON)

    assert gate.remaining == 0
    assert h.completed == [(USER, LESSON)]


# --- the notebook ----------------------------------------------------------------


async def test_the_notebook_shows_the_answer_and_counts_each_question_once() -> None:
    h = Harness(["q1", "q2"])
    await h.service.settle_battle(USER, LESSON, "b1", ["q1"], won=False)
    h.now = NOW + timedelta(hours=1)
    await h.service.settle_battle(USER, LESSON, "b2", ["q2", "q1"], won=False)

    page = await h.service.list_mistakes(USER, MistakeFilter.ALL, 20, 0)

    assert page.total == 2
    by_id = {item.challenge_id: item for item in page.items}
    assert by_id["q1"].wrong_count == 2
    assert by_id["q1"].explanation == "because q1"
    assert [o.correct for o in by_id["q1"].options] == [True, False]
    assert by_id["q1"].lesson_title == "Present simple"


async def test_the_notebook_hides_answers_on_an_open_exam_paper() -> None:
    h = Harness(["q1"], locked={"q1"})
    await h.service.settle_battle(USER, LESSON, "b1", ["q1"], won=False)

    [item] = (await h.service.list_mistakes(USER, MistakeFilter.ALL, 20, 0)).items

    assert [o.correct for o in item.options] == [None, None]
    assert item.explanation is None


async def test_the_notebook_filters_by_status() -> None:
    h = Harness(["q1", "q2"])
    await h.service.settle_battle(USER, LESSON, "b1", ["q1", "q2"], won=False)
    h.mistake("q2").mastered = True

    active = await h.service.list_mistakes(USER, MistakeFilter.ACTIVE, 20, 0)
    learnt = await h.service.list_mistakes(USER, MistakeFilter.MASTERED, 20, 0)

    assert [i.challenge_id for i in active.items] == ["q1"]
    assert [i.challenge_id for i in learnt.items] == ["q2"]


# --- spaced review ---------------------------------------------------------------


async def test_a_mistake_is_due_the_next_day() -> None:
    h = Harness(["q1"])
    await h.service.settle_battle(USER, LESSON, "b1", ["q1"], won=False)

    assert (await h.service.summary(USER)).due_count == 0
    h.now = NOW + timedelta(days=1)
    summary = await h.service.summary(USER)
    session = await h.service.due_session(USER)

    assert (summary.due_count, summary.active_count) == (1, 1)
    assert [i.challenge.id for i in session.items] == ["q1"]


async def test_a_right_review_moves_the_question_up_a_box() -> None:
    h = Harness(["q1"])
    await h.service.settle_battle(USER, LESSON, "b1", ["q1"], won=False)
    h.now = NOW + timedelta(days=1)

    result = await h.service.answer_review(USER, _right("q1"))

    assert (result.correct, result.box, result.mastered) == (True, 2, False)
    assert result.next_due_at == h.now + timedelta(days=3)


async def test_a_wrong_review_drops_the_question_to_box_one() -> None:
    h = Harness(["q1"])
    await h.service.settle_battle(USER, LESSON, "b1", ["q1"], won=False)
    h.mistake("q1").box = 4

    result = await h.service.answer_review(USER, _wrong("q1"))

    assert (result.correct, result.box) == (False, 1)
    assert result.next_due_at == h.now + timedelta(days=1)
    assert h.mistake("q1").wrong_count == 2
    assert result.explanation == "because q1"


async def test_a_right_review_in_the_last_box_masters_the_question() -> None:
    h = Harness(["q1"])
    await h.service.settle_battle(USER, LESSON, "b1", ["q1"], won=False)
    h.mistake("q1").box = 5
    h.now = NOW + timedelta(days=40)

    result = await h.service.answer_review(USER, _right("q1"))

    assert result.mastered is True and result.next_due_at is None
    assert (await h.service.due_session(USER)).items == []
    assert (await h.service.summary(USER)).mastered_count == 1


async def test_the_session_takes_the_longest_overdue_first_and_skips_locked() -> None:
    h = Harness(["q1", "q2", "q3"], locked={"q2"})
    for offset, cid in enumerate(["q3", "q2", "q1"]):
        h.now = NOW + timedelta(hours=offset)
        await h.service.settle_battle(USER, LESSON, f"b{offset}", [cid], won=False)
    h.now = NOW + timedelta(days=2)

    session = await h.service.due_session(USER, limit=20)

    assert [i.challenge.id for i in session.items] == ["q3", "q1"]


async def test_reviewing_a_question_never_missed_is_refused() -> None:
    h = Harness(["q1"])
    with pytest.raises(MistakeNotFoundError):
        await h.service.answer_review(USER, _right("q1"))


async def test_the_gate_items_keep_their_order() -> None:
    h = Harness(["q1", "q2", "q3"])
    await h.service.settle_battle(USER, LESSON, "b1", ["q3", "q1", "q2"], won=True)
    gate = h.store.gates[0]
    assert [(i.challenge_id, i.position) for i in gate.items] == [("q3", 0), ("q1", 1), ("q2", 2)]
    assert all(isinstance(i, LessonRemediationItem) for i in gate.items)
