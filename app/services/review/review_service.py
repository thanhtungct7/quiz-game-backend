"""The mistake notebook, its spaced-review queue and the post-battle gate.

Four jobs:

* **The gate.** A battle won with wrong answers no longer completes its
  lesson: `settle_battle` opens a remediation holding every missed question,
  and `answer_remediation` completes the lesson once the last of them has been
  answered right -- through `ProgressService.mark_lesson_completed`, the same
  call a clean win makes, so the completion payout still happens exactly once.
* **The notebook.** Every wrong answer -- in a battle, in a gate, in a review
  -- lands in `user_mistakes`, one row per question.
* **What was learnt.** Completing a lesson puts every word, phrase and grammar
  point it taught into `review_items`, missed or not.
* **The review.** Items and mistakes are both Leitner queues (`leitner.py`),
  served as one session. An item is asked through a different question each
  time (`review_keys.choose_question`). Once a word or phrase is an item it alone decides
  when that word returns, and its notebook entries follow it.

Correctness is always decided here with `grade()`, never taken from the client.
"""

import random
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from typing import Protocol

from app.core.exceptions import (
    ChallengeLockedByExamError,
    ChallengeNotInRemediationError,
    MistakeNotFoundError,
    RemediationNotFoundError,
)
from app.models.content.challenge import Challenge
from app.models.review.grammar import GrammarAnswer
from app.models.review.lesson_remediation import (
    LessonRemediation,
    LessonRemediationItem,
    RemediationStatus,
)
from app.models.review.review_item import ReviewItem
from app.models.review.user_mistake import UserMistake
from app.schemas.review.review import (
    MistakeFilter,
    MistakeOptionRead,
    MistakePage,
    MistakeRead,
    RemediationAnswerResult,
    RemediationBrief,
    RemediationItemRead,
    RemediationRead,
    ReviewAnswerRequest,
    ReviewAnswerResult,
    ReviewSession,
    ReviewSessionItem,
    ReviewSummary,
    TypingHint,
)
from app.services.content.challenge_presenter import to_public_challenge
from app.services.content.grading import GradedAnswer, grade, grade_typed
from app.services.game.daily_quest_service import DailyQuestTracker
from app.services.game.daily_quests import QuestEvent
from app.services.review import leitner
from app.services.review.review_keys import (
    AskAs,
    Candidate,
    ReviewKind,
    choose_question,
    choose_retry,
    is_grammar,
    kind_of,
)

SESSION_DEFAULT = 20
SESSION_MAX = 50
PAGE_MAX = 50


class _Challenges(Protocol):
    async def get_by_id(self, challenge_id: str) -> Challenge | None: ...
    async def list_by_ids(self, challenge_ids: list[str]) -> list[Challenge]: ...


class _LessonProgressRow(Protocol):
    completed_at: datetime | None


class _Progress(Protocol):
    async def get_lesson_progress(
        self, user_id: str, lesson_id: str
    ) -> _LessonProgressRow | None: ...


CompleteLesson = Callable[[str, str], Awaitable[object]]
LockedIds = Callable[[str], Awaitable[set[str]]]


async def _nothing_locked(_user_id: str) -> set[str]:
    return set()


class ReviewService:
    def __init__(
        self,
        review: "ReviewStore",
        challenges: _Challenges,
        progress: _Progress,
        complete_lesson: CompleteLesson,
        locked_ids: LockedIds | None = None,
        clock: Callable[[], datetime] | None = None,
        quests: DailyQuestTracker | None = None,
    ) -> None:
        self.review = review
        self.challenges = challenges
        self.progress = progress
        self.complete_lesson = complete_lesson
        self.locked_ids = locked_ids or _nothing_locked
        self.clock = clock or (lambda: datetime.now(UTC))
        self.quests = quests

    # --- writing mistakes -----------------------------------------------------

    async def _record_wrong(
        self, user_id: str, challenges: Sequence[Challenge], now: datetime
    ) -> None:
        """Upsert one notebook row per question and drop each back to box 1.

        Not committed: the caller commits it together with whatever else the
        same answer changed.
        """
        if not challenges:
            return
        existing = {
            row.challenge_id: row
            for row in await self.review.list_mistakes_for(
                user_id, [challenge.id for challenge in challenges]
            )
        }
        schedule = leitner.after_wrong(now)
        for challenge in challenges:
            row = existing.get(challenge.id)
            if row is None:
                self.review.add(
                    UserMistake(
                        user_id=user_id,
                        challenge_id=challenge.id,
                        lesson_id=challenge.lesson_id,
                        wrong_count=1,
                        correct_review_count=0,
                        box=schedule.box,
                        due_at=schedule.due_at,
                        mastered=False,
                        first_wrong_at=now,
                        last_wrong_at=now,
                    )
                )
                continue
            row.wrong_count += 1
            row.box = schedule.box
            row.due_at = schedule.due_at
            row.mastered = False
            row.mastered_at = None
            row.last_wrong_at = now
        await self._forget(user_id, challenges, now)

    async def _forget(
        self, user_id: str, challenges: Sequence[Challenge], now: datetime
    ) -> None:
        """Whatever the missed questions were about goes back to box 1 too."""
        asked = {c.review_key: c.id for c in challenges if c.review_key is not None}
        items = await self.review.list_items(user_id, list(asked))
        for item in items:
            item.wrong_count += 1
            item.last_challenge_id = asked[item.review_key]
            _reschedule(item, leitner.after_wrong(now), now)
        await self._align_mistakes(user_id, items)

    async def _align_mistakes(self, user_id: str, items: Sequence[ReviewItem]) -> None:
        """Notebook entries about a reviewed word or phrase show its schedule."""
        followed = {
            item.review_key: item
            for item in items
            if kind_of(item.review_key) is not ReviewKind.GRAMMAR
        }
        for row, key in await self.review.list_mistakes_about(user_id, list(followed)):
            item = followed[key]
            row.box, row.due_at = item.box, item.due_at
            row.mastered, row.mastered_at = item.mastered, item.mastered_at

    async def _learn(self, user_id: str, lesson_id: str, missed_ids: set[str]) -> None:
        """Start reviewing what a completed lesson taught.

        Something already being reviewed keeps its schedule: meeting it again
        in the next lesson minutes later is not a review.
        """
        now = self.clock()
        asked: dict[str, list[str]] = {}
        for challenge_id, key in await self.review.lesson_keys(lesson_id):
            asked.setdefault(key, []).append(challenge_id)
        known = {item.review_key for item in await self.review.list_items(user_id, list(asked))}
        started: list[ReviewItem] = []
        for key, challenge_ids in asked.items():
            if key in known:
                continue
            missed = next((cid for cid in challenge_ids if cid in missed_ids), None)
            schedule = leitner.after_learnt(missed is not None, now)
            started.append(
                ReviewItem(
                    user_id=user_id,
                    review_key=key,
                    last_challenge_id=missed or challenge_ids[0],
                    correct_count=0,
                    wrong_count=0 if missed is None else 1,
                    box=schedule.box,
                    due_at=schedule.due_at,
                    mastered=False,
                    learned_at=now,
                )
            )
        for item in started:
            self.review.add(item)
        await self._align_mistakes(user_id, started)

    async def settle_battle(
        self,
        user_id: str,
        lesson_id: str,
        battle_id: str,
        wrong_ids: Sequence[str],
        *,
        won: bool,
    ) -> RemediationBrief | None:
        """Write a finished battle's mistakes, and gate the lesson if it was won.

        Returns the gate the lesson now stands behind, or None when the win may
        complete the lesson outright -- no mistakes and no gate already open,
        or a lesson that was completed before this battle (a replay is never
        re-locked).
        """
        now = self.clock()
        by_id = {c.id: c for c in await self.challenges.list_by_ids(list(wrong_ids))}
        missed = [by_id[cid] for cid in dict.fromkeys(wrong_ids) if cid in by_id]
        await self._record_wrong(user_id, missed, now)

        gate: LessonRemediation | None = None
        row = await self.progress.get_lesson_progress(user_id, lesson_id)
        already_completed = row is not None and row.completed_at is not None
        if won and not already_completed:
            gate = await self.review.get_open_remediation(user_id, lesson_id)
            if missed:
                gate = self._open_or_grow(gate, user_id, lesson_id, battle_id, missed)
                await self._ask_differently(
                    gate, [i for i in gate.items if i.asked_challenge_id is None]
                )
        if already_completed or (won and gate is None):
            await self._learn(user_id, lesson_id, {c.id for c in missed})
        await self.review.commit()
        return _brief(gate) if gate is not None else None

    def _open_or_grow(
        self,
        gate: LessonRemediation | None,
        user_id: str,
        lesson_id: str,
        battle_id: str,
        missed: Sequence[Challenge],
    ) -> LessonRemediation:
        if gate is None:
            gate = LessonRemediation(
                user_id=user_id,
                lesson_id=lesson_id,
                battle_id=battle_id,
                status=RemediationStatus.OPEN,
                items=[],
            )
            self.review.add(gate)
        else:
            gate.battle_id = battle_id
        present = {item.challenge_id for item in gate.items}
        position = len(gate.items)
        for challenge in missed:
            if challenge.id in present:
                continue
            gate.items.append(
                LessonRemediationItem(
                    challenge_id=challenge.id, position=position, attempts=0, cleared=False
                )
            )
            position += 1
        return gate

    async def _ask_differently(
        self, gate: LessonRemediation, items: Sequence[LessonRemediationItem]
    ) -> None:
        """Choose the next question for each of these unfixed items."""
        missed = {
            c.id: c for c in await self.challenges.list_by_ids([i.challenge_id for i in items])
        }
        keys = {c.review_key for c in missed.values() if c.review_key is not None}
        candidates: dict[str, list[Candidate]] = {}
        for candidate in await self.review.candidates(gate.user_id, sorted(keys), gate.lesson_id):
            candidates.setdefault(candidate.review_key, []).append(candidate)
        locked = await self.locked_ids(gate.user_id)
        for item in items:
            challenge = missed.get(item.challenge_id)
            if item.cleared or challenge is None or challenge.review_key is None:
                continue
            others = {i.asked_id for i in gate.items if i is not item and not i.cleared}
            item.asked_challenge_id = choose_retry(
                candidates.get(challenge.review_key, []),
                item.challenge_id,
                item.asked_challenge_id,
                locked | others,
            )

    async def _gate_items(
        self, items: Sequence[LessonRemediationItem]
    ) -> list[RemediationItemRead]:
        found = {c.id: c for c in await self.challenges.list_by_ids([i.asked_id for i in items])}
        # Shuffled on every read: the place of an option must not be the answer.
        rng = random.Random()  # noqa: S311 -- laying out options
        return [
            RemediationItemRead(
                challenge=to_public_challenge(found[item.asked_id], rng),
                cleared=item.cleared,
                attempts=item.attempts,
                typing=typing_hint(found[item.asked_id]),
            )
            for item in items
            if item.asked_id in found
        ]

    # --- the gate ---------------------------------------------------------------

    async def list_open_remediations(self, user_id: str) -> list[RemediationBrief]:
        return [_brief(gate) for gate in await self.review.list_open_remediations(user_id)]

    async def get_remediation(self, user_id: str, lesson_id: str) -> RemediationRead:
        gate = await self._open_gate(user_id, lesson_id)
        if _remaining(gate) == 0:
            # Every question it held was deleted from the bank: nothing is left
            # to fix, so the lesson is through.
            await self._complete_gate(gate)
            return RemediationRead(**_brief(gate).model_dump(), items=[])
        locked = await self.locked_ids(user_id)
        items = await self._gate_items([i for i in gate.items if i.asked_id not in locked])
        return RemediationRead(**_brief(gate).model_dump(), items=items)

    async def answer_remediation(
        self, user_id: str, lesson_id: str, answer: ReviewAnswerRequest
    ) -> RemediationAnswerResult:
        gate = await self._open_gate(user_id, lesson_id)
        # A fixed item may have been asked the question an open one asks now.
        item = next(
            (
                i
                for i in sorted(gate.items, key=lambda i: i.cleared)
                if i.asked_id == answer.challenge_id
            ),
            None,
        )
        if item is None:
            raise ChallengeNotInRemediationError(answer.challenge_id)
        challenge = await self._unlocked_challenge(user_id, answer.challenge_id)
        graded = _grade(challenge, answer)

        now = self.clock()
        item.attempts += 1
        retry: RemediationItemRead | None = None
        if graded.correct and not item.cleared:
            item.cleared = True
            item.cleared_at = now
        elif not graded.correct:
            await self._record_wrong(user_id, [challenge], now)
            if not item.cleared:
                await self._ask_differently(gate, [item])
                retry = next(iter(await self._gate_items([item])), None)

        remaining = _remaining(gate)
        if remaining == 0:
            await self._complete_gate(gate)
        else:
            await self.review.commit()
        return RemediationAnswerResult(
            challenge_id=challenge.id,
            correct=graded.correct,
            correct_option_ids=graded.correct_option_ids,
            explanation=challenge.explanation,
            remaining=remaining,
            completed=remaining == 0,
            retry=retry,
        )

    async def _open_gate(self, user_id: str, lesson_id: str) -> LessonRemediation:
        gate = await self.review.get_open_remediation(user_id, lesson_id)
        if gate is None:
            raise RemediationNotFoundError(lesson_id)
        return gate

    async def _complete_gate(self, gate: LessonRemediation) -> None:
        """Close the gate and complete its lesson, as one commit.

        `complete_lesson` commits the session it shares with this repository,
        so the gate's own change rides on it; if it fails, neither is written
        and the learner can simply answer again.
        """
        gate.status = RemediationStatus.COMPLETED
        gate.completed_at = self.clock()
        await self._learn(gate.user_id, gate.lesson_id, {i.challenge_id for i in gate.items})
        await self.complete_lesson(gate.user_id, gate.lesson_id)
        await self.review.commit()

    async def _unlocked_challenge(self, user_id: str, challenge_id: str) -> Challenge:
        if challenge_id in await self.locked_ids(user_id):
            raise ChallengeLockedByExamError("This question is on your open Benchmark Exam paper")
        challenge = await self.challenges.get_by_id(challenge_id)
        if challenge is None:
            raise MistakeNotFoundError(challenge_id)
        return challenge

    # --- the notebook -----------------------------------------------------------

    async def list_mistakes(
        self, user_id: str, status: MistakeFilter, limit: int, offset: int
    ) -> MistakePage:
        mastered = {MistakeFilter.ACTIVE: False, MistakeFilter.MASTERED: True}.get(status)
        rows, total = await self.review.page_mistakes(
            user_id,
            mastered=mastered,
            limit=max(1, min(limit, PAGE_MAX)),
            offset=max(0, offset),
        )
        locked = await self.locked_ids(user_id) if rows else set()
        return MistakePage(
            total=total,
            items=[
                _mistake_read(row, challenge, challenge.id in locked) for row, challenge in rows
            ],
        )

    # --- spaced review ----------------------------------------------------------

    async def summary(self, user_id: str) -> ReviewSummary:
        now = self.clock()
        due, active, mastered = await self.review.counts(user_id, now)
        return ReviewSummary(
            due_count=due + await self.review.count_due_items(user_id, now),
            active_count=active,
            mastered_count=mastered,
            open_remediations=await self.review.count_open_remediations(user_id),
        )

    async def due_session(self, user_id: str, limit: int = SESSION_DEFAULT) -> ReviewSession:
        """The most overdue items and mistakes together, each with its question."""
        now = self.clock()
        size = max(1, min(limit, SESSION_MAX))
        locked = await self.locked_ids(user_id)
        due, _, _ = await self.review.counts(user_id, now)
        mistakes = await self.review.list_due(user_id, now, limit=size, exclude=locked)
        items = await self.review.list_due_items(user_id, now, limit=size)
        due_rows: list[UserMistake | ReviewItem] = [*mistakes, *items]
        queue = sorted(due_rows, key=lambda row: row.due_at or now)[:size]

        candidates: dict[str, list[Candidate]] = {}
        for candidate in await self.review.candidates(
            user_id, [row.review_key for row in queue if isinstance(row, ReviewItem)]
        ):
            candidates.setdefault(candidate.review_key, []).append(candidate)
        taken = locked | {row.challenge_id for row in queue if isinstance(row, UserMistake)}
        chosen: list[tuple[str, UserMistake | ReviewItem, AskAs]] = []
        for row in queue:
            if isinstance(row, UserMistake):
                chosen.append((row.challenge_id, row, AskAs.CHOICE))
                continue
            picked = choose_question(
                candidates.get(row.review_key, []), row.box, row.last_challenge_id, taken
            )
            if picked is not None:
                chosen.append((picked[0], row, picked[1]))

        challenges = {
            c.id: c for c in await self.challenges.list_by_ids([cid for cid, _, _ in chosen])
        }
        return ReviewSession(
            due_count=due + await self.review.count_due_items(user_id, now),
            items=[
                _session_item(challenges[challenge_id], row, ask_as)
                for challenge_id, row, ask_as in chosen
                if challenge_id in challenges
            ],
        )

    async def answer_review(self, user_id: str, answer: ReviewAnswerRequest) -> ReviewAnswerResult:
        challenge = await self._unlocked_challenge(user_id, answer.challenge_id)
        mistake = await self.review.get_mistake(user_id, answer.challenge_id)
        row = await self._answered_item(user_id, challenge, answer, mistake) or mistake
        if row is None:
            raise MistakeNotFoundError(answer.challenge_id)
        graded = _grade(challenge, answer)

        now = self.clock()
        if is_grammar(challenge.review_key):
            self.review.add(
                GrammarAnswer(
                    user_id=user_id,
                    review_key=challenge.review_key,
                    challenge_id=challenge.id,
                    correct=graded.correct,
                    answered_at=now,
                )
            )
        was_due = leitner.is_due(row.due_at, row.mastered, now)
        if isinstance(row, ReviewItem):
            await self._review_item(row, challenge, graded.correct, now)
        elif graded.correct:
            schedule = leitner.after_review_correct(row.box, now)
            row.correct_review_count += 1
            row.box = schedule.box
            row.due_at = schedule.due_at
            if schedule.mastered and not row.mastered:
                row.mastered_at = now
            row.mastered = schedule.mastered
        else:
            await self._record_wrong(user_id, [challenge], now)
        row.last_reviewed_at = now
        await self.review.commit()
        result = ReviewAnswerResult(
            challenge_id=challenge.id,
            correct=graded.correct,
            correct_option_ids=graded.correct_option_ids,
            explanation=challenge.explanation,
            box=row.box,
            mastered=row.mastered,
            next_due_at=row.due_at,
        )
        # Right or wrong, something due was reviewed. Only what was due counts,
        # so answering the same question over and over is worth nothing.
        if was_due and self.quests is not None:
            await self.quests.track_quietly(user_id, QuestEvent(reviews=1), now)
        return result

    async def _answered_item(
        self,
        user_id: str,
        challenge: Challenge,
        answer: ReviewAnswerRequest,
        mistake: UserMistake | None,
    ) -> ReviewItem | None:
        """The item this answer counts for, or None when it is for the mistake.

        A word or phrase under review always takes it. A grammar point shares
        its questions with the notebook, so there the session's own key decides.
        """
        key = challenge.review_key
        if key is None:
            return None
        if (
            kind_of(key) is ReviewKind.GRAMMAR
            and mistake is not None
            and answer.review_key != key
        ):
            return None
        return next(iter(await self.review.list_items(user_id, [key])), None)

    async def _review_item(
        self, item: ReviewItem, challenge: Challenge, correct: bool, now: datetime
    ) -> None:
        if not correct:
            await self._record_wrong(item.user_id, [challenge], now)
            return
        # Answered again before it is due (a resend, a second device): the
        # answer is graded but proves nothing new, so the schedule stands.
        if not leitner.is_due(item.due_at, item.mastered, now):
            return
        item.correct_count += 1
        item.last_challenge_id = challenge.id
        _reschedule(item, leitner.after_review_correct(item.box, now), now)
        await self._align_mistakes(item.user_id, [item])


class ReviewStore(Protocol):
    """What the service needs from `ReviewRepository` -- a fake in tests."""

    async def commit(self) -> None: ...
    def add(
        self,
        row: UserMistake
        | ReviewItem
        | LessonRemediation
        | LessonRemediationItem
        | GrammarAnswer,
    ) -> None: ...
    async def lesson_keys(self, lesson_id: str) -> list[tuple[str, str]]: ...
    async def list_items(self, user_id: str, review_keys: list[str]) -> list[ReviewItem]: ...
    async def list_due_items(
        self, user_id: str, now: datetime, *, limit: int
    ) -> list[ReviewItem]: ...
    async def count_due_items(self, user_id: str, now: datetime) -> int: ...
    async def candidates(
        self, user_id: str, review_keys: list[str], lesson_id: str | None = None
    ) -> list[Candidate]: ...
    async def list_mistakes_about(
        self, user_id: str, review_keys: list[str]
    ) -> list[tuple[UserMistake, str]]: ...
    async def list_mistakes_for(
        self, user_id: str, challenge_ids: list[str]
    ) -> list[UserMistake]: ...
    async def get_mistake(self, user_id: str, challenge_id: str) -> UserMistake | None: ...
    async def page_mistakes(
        self, user_id: str, *, mastered: bool | None, limit: int, offset: int
    ) -> tuple[list[tuple[UserMistake, Challenge]], int]: ...
    async def list_due(
        self, user_id: str, now: datetime, *, limit: int, exclude: set[str]
    ) -> list[UserMistake]: ...
    async def counts(self, user_id: str, now: datetime) -> tuple[int, int, int]: ...
    async def get_open_remediation(
        self, user_id: str, lesson_id: str
    ) -> LessonRemediation | None: ...
    async def list_open_remediations(self, user_id: str) -> list[LessonRemediation]: ...
    async def count_open_remediations(self, user_id: str) -> int: ...


def _reschedule(item: ReviewItem, schedule: leitner.Schedule, now: datetime) -> None:
    item.box, item.due_at = schedule.box, schedule.due_at
    item.mastered = schedule.mastered
    item.mastered_at = now if schedule.mastered else None
    item.last_reviewed_at = now


def _grade(challenge: Challenge, answer: ReviewAnswerRequest) -> GradedAnswer:
    if answer.typed_text is not None:
        return grade_typed(challenge, answer.typed_text)
    return grade(challenge, answer.selected_option_id, answer.selected_option_ids)


def typing_hint(challenge: Challenge) -> TypingHint | None:
    stored = challenge.typing_hint
    return None if stored is None else TypingHint.model_validate(stored)


def _session_item(
    challenge: Challenge,
    row: UserMistake | ReviewItem,
    ask_as: AskAs,
) -> ReviewSessionItem:
    key = row.review_key if isinstance(row, ReviewItem) else None
    word = next((option.text for option in challenge.options if option.correct), "")
    return ReviewSessionItem(
        challenge=to_public_challenge(challenge),
        box=row.box,
        kind=ReviewKind.MISTAKE if key is None else kind_of(key),
        review_key=key,
        ask_as=ask_as,
        spoken=word if ask_as is AskAs.LISTEN else None,
        typing=typing_hint(challenge) if ask_as is AskAs.TYPE else None,
    )


def _remaining(gate: LessonRemediation) -> int:
    return sum(1 for item in gate.items if not item.cleared)


def _brief(gate: LessonRemediation) -> RemediationBrief:
    return RemediationBrief(
        lesson_id=gate.lesson_id, total=len(gate.items), remaining=_remaining(gate)
    )


def _mistake_read(row: UserMistake, challenge: Challenge, locked: bool) -> MistakeRead:
    """The notebook shows the answer -- it is there to be studied -- except for
    a question on the learner's open exam paper."""
    return MistakeRead(
        challenge_id=challenge.id,
        lesson_id=row.lesson_id,
        lesson_title=challenge.lesson.title if challenge.lesson is not None else "",
        question=challenge.question,
        type=challenge.type,
        options=[
            MistakeOptionRead(
                id=option.id,
                text=option.text,
                correct=None if locked else option.correct,
                image_src=option.image_src,
                audio_src=option.audio_src,
            )
            for option in sorted(challenge.options, key=lambda o: o.order_index)
        ],
        correct_text=None if locked else challenge.correct_text,
        explanation=None if locked else challenge.explanation,
        wrong_count=row.wrong_count,
        box=row.box,
        mastered=row.mastered,
        last_wrong_at=row.last_wrong_at,
        due_at=row.due_at,
    )
