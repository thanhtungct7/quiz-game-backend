"""The mistake notebook, its spaced-review queue and the post-battle gate.

Three jobs, one table of mistakes underneath:

* **The gate.** A battle won with wrong answers no longer completes its
  lesson: `settle_battle` opens a remediation holding every missed question,
  and `answer_remediation` completes the lesson once the last of them has been
  answered right -- through `ProgressService.mark_lesson_completed`, the same
  call a clean win makes, so the completion payout still happens exactly once.
* **The notebook.** Every wrong answer -- in a battle, in a gate, in a review
  -- lands in `user_mistakes`, one row per question.
* **The review.** The same rows are a Leitner queue (`leitner.py`).

Correctness is always decided here with `grade()`, never taken from the client.
"""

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
from app.models.review.lesson_remediation import (
    LessonRemediation,
    LessonRemediationItem,
    RemediationStatus,
)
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
)
from app.services.content.challenge_presenter import to_public_challenge
from app.services.content.grading import grade
from app.services.review import leitner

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
    ) -> None:
        self.review = review
        self.challenges = challenges
        self.progress = progress
        self.complete_lesson = complete_lesson
        self.locked_ids = locked_ids or _nothing_locked
        self.clock = clock or (lambda: datetime.now(UTC))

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
        if won:
            row = await self.progress.get_lesson_progress(user_id, lesson_id)
            already_completed = row is not None and row.completed_at is not None
            if not already_completed:
                gate = await self.review.get_open_remediation(user_id, lesson_id)
                if missed:
                    gate = self._open_or_grow(gate, user_id, lesson_id, battle_id, missed)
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
        challenges = {
            c.id: c for c in await self.challenges.list_by_ids([i.challenge_id for i in gate.items])
        }
        items = [
            RemediationItemRead(
                challenge=to_public_challenge(challenges[item.challenge_id]),
                cleared=item.cleared,
                attempts=item.attempts,
            )
            for item in gate.items
            if item.challenge_id in challenges and item.challenge_id not in locked
        ]
        return RemediationRead(**_brief(gate).model_dump(), items=items)

    async def answer_remediation(
        self, user_id: str, lesson_id: str, answer: ReviewAnswerRequest
    ) -> RemediationAnswerResult:
        gate = await self._open_gate(user_id, lesson_id)
        item = next((i for i in gate.items if i.challenge_id == answer.challenge_id), None)
        if item is None:
            raise ChallengeNotInRemediationError(answer.challenge_id)
        challenge = await self._unlocked_challenge(user_id, answer.challenge_id)
        graded = grade(challenge, answer.selected_option_id, answer.selected_option_ids)

        now = self.clock()
        item.attempts += 1
        if graded.correct and not item.cleared:
            item.cleared = True
            item.cleared_at = now
        elif not graded.correct:
            await self._record_wrong(user_id, [challenge], now)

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
        due, active, mastered = await self.review.counts(user_id, self.clock())
        return ReviewSummary(
            due_count=due,
            active_count=active,
            mastered_count=mastered,
            open_remediations=await self.review.count_open_remediations(user_id),
        )

    async def due_session(self, user_id: str, limit: int = SESSION_DEFAULT) -> ReviewSession:
        now = self.clock()
        due, _, _ = await self.review.counts(user_id, now)
        rows = await self.review.list_due(
            user_id,
            now,
            limit=max(1, min(limit, SESSION_MAX)),
            exclude=await self.locked_ids(user_id),
        )
        challenges = {
            c.id: c for c in await self.challenges.list_by_ids([r.challenge_id for r in rows])
        }
        return ReviewSession(
            due_count=due,
            items=[
                ReviewSessionItem(
                    challenge=to_public_challenge(challenges[r.challenge_id]), box=r.box
                )
                for r in rows
                if r.challenge_id in challenges
            ],
        )

    async def answer_review(self, user_id: str, answer: ReviewAnswerRequest) -> ReviewAnswerResult:
        row = await self.review.get_mistake(user_id, answer.challenge_id)
        if row is None:
            raise MistakeNotFoundError(answer.challenge_id)
        challenge = await self._unlocked_challenge(user_id, answer.challenge_id)
        graded = grade(challenge, answer.selected_option_id, answer.selected_option_ids)

        now = self.clock()
        if graded.correct:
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
        return ReviewAnswerResult(
            challenge_id=challenge.id,
            correct=graded.correct,
            correct_option_ids=graded.correct_option_ids,
            explanation=challenge.explanation,
            box=row.box,
            mastered=row.mastered,
            next_due_at=row.due_at,
        )


class ReviewStore(Protocol):
    """What the service needs from `ReviewRepository` -- a fake in tests."""

    async def commit(self) -> None: ...
    def add(self, row: UserMistake | LessonRemediation | LessonRemediationItem) -> None: ...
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
