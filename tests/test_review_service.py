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
from app.models.review.grammar import GrammarAnswer
from app.models.review.lesson_remediation import (
    LessonRemediation,
    LessonRemediationItem,
    RemediationStatus,
)
from app.models.review.review_item import ReviewItem
from app.models.review.user_mistake import UserMistake
from app.schemas.review.review import MistakeFilter, ReviewAnswerRequest
from app.services.game.daily_quests import QuestEvent
from app.services.review.review_keys import (
    AskAs,
    Candidate,
    ReviewKind,
    choose_question,
    choose_retry,
    pick,
)
from app.services.review.review_service import ReviewService

USER = "alice"
LESSON = "lesson-1"
HINT = {"meaning_vi": "nghĩa của a", "pattern": "A"}
NOW = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)


def _morning(now: datetime, days: int) -> datetime:
    """Midnight in Vietnam (17:00 UTC), `days` after the day of `now`, for a
    `now` earlier than that in UTC -- as every one here is."""
    return now.replace(hour=17, minute=0) + timedelta(days=days - 1)


def _challenge(
    challenge_id: str, lesson_id: str = LESSON, review_key: str | None = None
) -> Challenge:
    challenge = Challenge(
        id=challenge_id,
        lesson_id=lesson_id,
        type=ChallengeType.SELECT,
        question=f"Question {challenge_id}",
        explanation=f"because {challenge_id}",
        difficulty=ChallengeDifficulty.EASY,
        order_index=1,
        review_key=review_key,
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
    def __init__(self, keys: dict[str, str] | None = None) -> None:
        self.keys = keys or {}
        self.items: list[ReviewItem] = []
        self.mistakes: list[UserMistake] = []
        self.gates: list[LessonRemediation] = []
        self.commits = 0
        self.grammar: list[tuple[str, bool]] = []
        self.typable: set[str] = set()
        self.pictures: set[str] = set()

    async def commit(self) -> None:
        self.commits += 1

    def add(self, row: object) -> None:
        if isinstance(row, UserMistake):
            self.mistakes.append(row)
        elif isinstance(row, LessonRemediation):
            self.gates.append(row)
        elif isinstance(row, ReviewItem):
            self.items.append(row)
        elif isinstance(row, GrammarAnswer):
            self.grammar.append((row.challenge_id, row.correct))

    async def lesson_keys(self, lesson_id: str) -> list[tuple[str, str]]:
        return list(self.keys.items())

    async def list_items(self, user_id: str, review_keys: list[str]) -> list[ReviewItem]:
        return [i for i in self.items if i.review_key in review_keys]

    async def list_due_items(
        self, user_id: str, now: datetime, *, limit: int
    ) -> list[ReviewItem]:
        return [i for i in self.items if i.due_at is not None and i.due_at <= now][:limit]

    async def count_due_items(self, user_id: str, now: datetime) -> int:
        return len(await self.list_due_items(user_id, now, limit=1000))

    async def candidates(
        self, user_id: str, review_keys: list[str], lesson_id: str | None = None
    ) -> list[Candidate]:
        return [
            Candidate(c, k, False, c in self.typable, c in self.pictures)
            for c, k in self.keys.items()
            if k in review_keys
        ]

    async def list_mistakes_about(
        self, user_id: str, review_keys: list[str]
    ) -> list[tuple[UserMistake, str]]:
        return [
            (m, self.keys[m.challenge_id])
            for m in self.mistakes
            if self.keys.get(m.challenge_id) in review_keys
        ]

    def followed(self, mistake: UserMistake) -> bool:
        key = self.keys.get(mistake.challenge_id, "grammar:")
        return not key.startswith("grammar:") and any(i.review_key == key for i in self.items)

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
            and not self.followed(m)
        ]
        due.sort(key=lambda m: m.due_at or now)
        return due[:limit]

    async def counts(self, user_id: str, now: datetime) -> tuple[int, int, int]:
        mine = [m for m in self.mistakes if m.user_id == user_id]
        due = sum(
            1
            for m in mine
            if not m.mastered
            and m.due_at is not None
            and m.due_at <= now
            and not self.followed(m)
        )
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


class FakeTracker:
    def __init__(self) -> None:
        self.reviews = 0

    async def track_quietly(self, user_id: str, event: QuestEvent, now: datetime) -> list[object]:
        self.reviews += event.reviews
        return []


class Harness:
    def __init__(
        self,
        challenge_ids: list[str],
        locked: set[str] | None = None,
        keys: dict[str, str] | None = None,
    ) -> None:
        self.now = NOW
        self.store = FakeStore(keys)
        self.progress = FakeProgress()
        self.completed: list[tuple[str, str]] = []
        self.locked = locked or set()

        async def complete(user_id: str, lesson_id: str) -> None:
            self.completed.append((user_id, lesson_id))
            self.progress.rows[(user_id, lesson_id)] = FakeLessonRow(completed_at=self.now)

        async def locked_ids(_user_id: str) -> set[str]:
            return self.locked

        self.quests = FakeTracker()
        self.service = ReviewService(
            review=self.store,
            challenges=FakeChallenges(
                [_challenge(cid, review_key=self.store.keys.get(cid)) for cid in challenge_ids]
            ),
            progress=self.progress,
            complete_lesson=complete,
            locked_ids=locked_ids,
            clock=lambda: self.now,
            quests=self.quests,
        )

    def make_typable(self, challenge_id: str) -> None:
        self.store.typable.add(challenge_id)
        self.service.challenges.by_id[challenge_id].typing_hint = HINT  # type: ignore[attr-defined]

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
    assert result.next_due_at == _morning(h.now, 3)


async def test_a_wrong_review_drops_the_question_to_box_one() -> None:
    h = Harness(["q1"])
    await h.service.settle_battle(USER, LESSON, "b1", ["q1"], won=False)
    h.mistake("q1").box = 4

    result = await h.service.answer_review(USER, _wrong("q1"))

    assert (result.correct, result.box) == (False, 1)
    assert result.next_due_at == _morning(h.now, 1)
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
        h.now = NOW + timedelta(days=offset)
        await h.service.settle_battle(USER, LESSON, f"b{offset}", [cid], won=False)
    h.now = NOW + timedelta(days=4)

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


# --- reviewing what was learnt ----------------------------------------------------

WORDS = {"w1-pic": "word:1", "w1-def": "word:1", "w2-pic": "word:2"}
GRAMMAR = {"g1": "grammar:can", "g2": "grammar:can"}


def _items(harness: Harness) -> dict[str, tuple[int, datetime | None]]:
    return {i.review_key: (i.box, i.due_at) for i in harness.store.items}


async def test_a_clean_win_schedules_everything_the_lesson_taught() -> None:
    harness = Harness(list(WORDS), keys=WORDS)
    await harness.service.settle_battle(USER, LESSON, "b", [], won=True)
    in_three_days = _morning(NOW, 3)
    assert _items(harness) == {"word:1": (2, in_three_days), "word:2": (2, in_three_days)}


async def test_a_lost_battle_teaches_nothing_yet() -> None:
    harness = Harness(list(WORDS), keys=WORDS)
    await harness.service.settle_battle(USER, LESSON, "b", ["w1-pic"], won=False)
    assert harness.store.items == []


async def test_what_was_missed_comes_back_sooner_once_the_gate_is_passed() -> None:
    harness = Harness(list(WORDS), keys=WORDS)
    await harness.service.settle_battle(USER, LESSON, "b", ["w1-pic"], won=True)
    assert harness.store.items == []
    await harness.service.answer_remediation(USER, LESSON, _right("w1-def"))
    assert _items(harness) == {
        "word:1": (1, _morning(NOW, 1)),
        "word:2": (2, _morning(NOW, 3)),
    }


async def test_a_word_is_asked_another_way_and_only_once() -> None:
    harness = Harness(list(WORDS), keys=WORDS)
    await harness.service.settle_battle(USER, LESSON, "b", ["w1-pic"], won=True)
    await harness.service.answer_remediation(USER, LESSON, _right("w1-def"))
    harness.now = NOW + timedelta(days=1)

    session = await harness.service.due_session(USER)
    assert [(i.challenge.id, i.kind) for i in session.items] == [("w1-def", ReviewKind.WORD)]
    assert session.due_count == 1 == (await harness.service.summary(USER)).due_count

    result = await harness.service.answer_review(USER, _right("w1-def"))
    assert (result.box, result.next_due_at) == (2, _morning(harness.now, 3))
    # The notebook entry follows the word instead of staying behind in box 1.
    assert harness.mistake("w1-pic").box == 2


async def test_answering_an_item_again_before_it_is_due_does_not_promote_it() -> None:
    harness = Harness(list(WORDS), keys=WORDS)
    await harness.service.settle_battle(USER, LESSON, "b", [], won=True)
    result = await harness.service.answer_review(USER, _right("w1-def"))
    assert (result.correct, result.box) == (True, 2)


async def test_forgetting_an_item_sends_it_back_and_into_the_notebook() -> None:
    harness = Harness(list(WORDS), keys=WORDS)
    await harness.service.settle_battle(USER, LESSON, "b", [], won=True)
    harness.now = NOW + timedelta(days=3)
    result = await harness.service.answer_review(USER, _wrong("w1-def"))
    assert (result.box, result.next_due_at) == (1, _morning(harness.now, 1))
    assert harness.mistake("w1-def").wrong_count == 1


async def test_a_learnt_word_met_again_keeps_its_schedule() -> None:
    harness = Harness(list(WORDS), keys=WORDS)
    await harness.service.settle_battle(USER, LESSON, "b", [], won=True)
    harness.now = NOW + timedelta(hours=1)
    await harness.service.settle_battle(USER, "lesson-2", "b2", [], won=True)
    assert _items(harness)["word:1"] == (2, _morning(NOW, 3))


async def test_a_grammar_mistake_and_its_point_are_reviewed_separately() -> None:
    harness = Harness(list(GRAMMAR), keys=GRAMMAR)
    await harness.service.settle_battle(USER, LESSON, "b", ["g1"], won=True)
    await harness.service.answer_remediation(USER, LESSON, _right("g2"))
    harness.now = NOW + timedelta(days=1)

    session = await harness.service.due_session(USER)
    assert [(i.challenge.id, i.kind) for i in session.items] == [
        ("g1", ReviewKind.MISTAKE),
        ("g2", ReviewKind.GRAMMAR),
    ]
    await harness.service.answer_review(USER, _right("g1"))
    assert harness.mistake("g1").box == 2
    assert _items(harness)["grammar:can"][0] == 1
    answer = _right("g2").model_copy(update={"review_key": "grammar:can"})
    await harness.service.answer_review(USER, answer)
    assert _items(harness)["grammar:can"][0] == 2


def test_pick_goes_round_every_question_before_repeating() -> None:
    pool = [Candidate(c, "k", False) for c in "bca"] + [Candidate("d", "k", True)]
    asked: list[str | None] = [None]
    for _ in range(4):
        asked.append(pick(pool, asked[-1], set()))
    assert asked[1:] == ["a", "b", "c", "a"]
    assert pick(pool, None, {"a", "b", "c"}) == "d"
    assert pick([], None, set()) is None


async def test_only_what_was_due_counts_toward_the_review_quest() -> None:
    harness = Harness(list(WORDS), keys=WORDS)
    await harness.service.settle_battle(USER, LESSON, "b", [], won=True)
    await harness.service.answer_review(USER, _right("w1-def"))
    assert harness.quests.reviews == 0
    harness.now = NOW + timedelta(days=3)
    await harness.service.answer_review(USER, _right("w1-def"))
    await harness.service.answer_review(USER, _right("w1-def"))
    assert harness.quests.reviews == 1
    # A forgotten word was still reviewed.
    await harness.service.answer_review(USER, _wrong("w2-pic"))
    assert harness.quests.reviews == 2


async def test_reviewing_grammar_is_logged_but_fixing_it_after_a_battle_is_not() -> None:
    harness = Harness(list(GRAMMAR), keys=GRAMMAR)
    await harness.service.settle_battle(USER, LESSON, "b", ["g1"], won=True)
    await harness.service.answer_remediation(USER, LESSON, _right("g2"))
    assert harness.store.grammar == []
    answer = _wrong("g2").model_copy(update={"review_key": "grammar:can"})
    await harness.service.answer_review(USER, answer)
    assert harness.store.grammar == [("g2", False)]


def test_a_word_is_recognised_then_heard_then_written() -> None:
    pool = [
        Candidate("def", "word:1", False, is_typable=True),
        Candidate("ex", "word:1", False),
        Candidate("pic", "word:1", False, is_picture=True),
    ]
    asked = [choose_question(pool, box, None, set()) for box in range(1, 6)]
    assert asked == [
        ("def", AskAs.CHOICE),
        ("def", AskAs.CHOICE),
        ("pic", AskAs.LISTEN),
        ("def", AskAs.TYPE),
        ("def", AskAs.TYPE),
    ]
    # The one it needs is on an open exam paper: any other question will do.
    assert choose_question(pool, 3, None, {"pic"}) == ("def", AskAs.CHOICE)
    grammar = [Candidate(c, "grammar:can", False, c != "a") for c in "abc"]
    assert choose_question(grammar, 3, None, set()) == ("a", AskAs.CHOICE)
    # Written, and still a different one each time.
    assert choose_question(grammar, 4, "b", set()) == ("c", AskAs.TYPE)
    # Nothing about it can be typed without guessing.
    assert choose_question(grammar[:1], 5, None, set()) == ("a", AskAs.CHOICE)


async def _word_in_box(box: int) -> Harness:
    h = Harness(["pic", "def"], keys={"pic": "word:1", "def": "word:1"})
    h.make_typable("def")
    h.store.pictures.add("pic")
    h.store.items.append(
        ReviewItem(
            user_id=USER,
            review_key="word:1",
            box=box,
            due_at=NOW,
            mastered=False,
            correct_count=0,
            wrong_count=0,
        )
    )
    return h


@pytest.mark.asyncio
async def test_a_heard_word_is_sent_to_be_spoken() -> None:
    h = await _word_in_box(3)
    [item] = (await h.service.due_session(USER)).items
    assert (item.challenge.id, item.ask_as, item.spoken, item.typing) == (
        "pic",
        AskAs.LISTEN,
        "A",
        None,
    )


@pytest.mark.asyncio
async def test_a_written_word_comes_with_its_meaning_and_is_graded_by_spelling() -> None:
    h = await _word_in_box(4)
    [item] = (await h.service.due_session(USER)).items
    assert item.ask_as is AskAs.TYPE
    assert item.spoken is None
    assert item.typing is not None
    assert (item.typing.meaning_vi, item.typing.pattern) == ("nghĩa của a", "A")

    right = await h.service.answer_review(
        USER, ReviewAnswerRequest(challenge_id="def", typed_text=" a ")
    )
    assert (right.correct, right.box) == (True, 5)


@pytest.mark.asyncio
async def test_a_misspelled_word_goes_back_to_being_recognised() -> None:
    h = await _word_in_box(4)
    result = await h.service.answer_review(
        USER, ReviewAnswerRequest(challenge_id="def", typed_text="b")
    )
    assert (result.correct, result.box, result.correct_option_ids) == (False, 1, ["def-a"])


def test_a_missed_question_is_not_asked_again_while_there_is_another() -> None:
    pool = [Candidate(c, "grammar:can", False) for c in "abc"]
    assert choose_retry(pool, "a", None, set()) == "b"
    # Wrong again: neither the missed one nor the one just answered.
    assert choose_retry(pool, "a", "b", set()) == "c"
    # The others are asked for other mistakes, so the missed one it is.
    assert choose_retry(pool, "a", None, {"b", "c"}) == "a"
    assert choose_retry([], "a", None, set()) == "a"


def test_a_retry_is_typed_where_it_can_be() -> None:
    grammar = [Candidate(c, "grammar:can", False, c in "ac") for c in "abc"]
    assert choose_retry(grammar, "a", None, set()) == "c"
    # Both typed ones have been seen: a new choice beats a known answer.
    assert choose_retry(grammar, "a", "c", set()) == "b"
    # A word is spelled out again until it is right.
    word = [Candidate("def", "word:1", False, True), Candidate("ex", "word:1", False)]
    assert choose_retry(word, "pic", "def", set()) == "def"


@pytest.mark.asyncio
async def test_the_gate_asks_another_question_about_the_same_grammar_point() -> None:
    keys = dict.fromkeys(["g1", "g2", "g3", "g4"], "grammar:can")
    h = Harness(list(keys), keys=keys)
    await h.service.settle_battle(USER, LESSON, "b1", ["g1", "g2"], won=True)

    gate = await h.service.get_remediation(USER, LESSON)
    asked = [i.challenge.id for i in gate.items]
    assert len(set(asked)) == 2
    assert asked[0] != "g1"
    assert asked[1] != "g2"

    result = await h.service.answer_remediation(USER, LESSON, _wrong(asked[0]))
    assert result.remaining == 2
    assert result.retry is not None
    assert result.retry.challenge.id not in asked
    # The question whose answer was just shown no longer counts.
    with pytest.raises(ChallengeNotInRemediationError):
        await h.service.answer_remediation(USER, LESSON, _right(asked[0]))

    await h.service.answer_remediation(USER, LESSON, _right(asked[1]))
    done = await h.service.answer_remediation(USER, LESSON, _right(result.retry.challenge.id))
    assert done.completed
    assert h.completed == [(USER, LESSON)]


@pytest.mark.asyncio
async def test_a_missed_word_has_to_be_spelled_out_to_pass() -> None:
    keys = {"pic": "word:1", "def": "word:1"}
    h = Harness(list(keys), keys=keys)
    h.make_typable("def")
    await h.service.settle_battle(USER, LESSON, "b1", ["pic"], won=True)

    [item] = (await h.service.get_remediation(USER, LESSON)).items
    assert item.challenge.id == "def"
    assert item.typing is not None
    assert item.typing.meaning_vi == "nghĩa của a"

    wrong = await h.service.answer_remediation(
        USER, LESSON, ReviewAnswerRequest(challenge_id="def", typed_text="x")
    )
    assert not wrong.correct
    assert wrong.retry is not None
    assert wrong.retry.typing is not None
    right = await h.service.answer_remediation(
        USER, LESSON, ReviewAnswerRequest(challenge_id="def", typed_text="a")
    )
    assert right.completed


@pytest.mark.asyncio
async def test_a_question_with_no_other_comes_back_in_a_new_order() -> None:
    h = Harness(["q1"])
    await h.service.settle_battle(USER, LESSON, "b1", ["q1"], won=True)
    orders = set()
    for _ in range(40):
        [item] = (await h.service.get_remediation(USER, LESSON)).items
        assert item.typing is None
        orders.add(tuple(o.id for o in item.challenge.options))
    assert len(orders) == 2
