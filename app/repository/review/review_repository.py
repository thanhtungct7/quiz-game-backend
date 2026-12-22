"""Storage for the mistake notebook and the post-battle remediation gate."""

from datetime import datetime

from sqlalchemy import ColumnElement, Subquery, exists, func, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.content.challenge import Challenge
from app.models.progress.user_lesson_progress import UserLessonProgress
from app.models.review.grammar import GrammarAnswer
from app.models.review.lesson_remediation import (
    LessonRemediation,
    LessonRemediationItem,
    RemediationStatus,
)
from app.models.review.review_item import ReviewItem
from app.models.review.user_mistake import UserMistake
from app.services.review.review_keys import (
    GRAMMAR_PREFIX,
    JUDGEMENT_TAG,
    PICTURE_TAG,
    Candidate,
)


def _reviewed_as_an_item() -> ColumnElement[bool]:
    """A missed question whose word or phrase is already being reviewed.

    That item brings it back, so the mistake must not queue a second time. A
    grammar point is broader than one question, so its mistakes keep their own.
    """
    return exists().where(
        Challenge.id == UserMistake.challenge_id,
        ReviewItem.user_id == UserMistake.user_id,
        ReviewItem.review_key == Challenge.review_key,
        Challenge.review_key.not_like(f"{GRAMMAR_PREFIX}%"),
    )


def due_by_user(now: datetime) -> Subquery:
    """(user_id, due): everybody's due mistakes and items, counted as one."""
    mistakes = select(UserMistake.user_id).where(
        UserMistake.mastered.is_(False), UserMistake.due_at <= now, ~_reviewed_as_an_item()
    )
    items = select(ReviewItem.user_id).where(
        ReviewItem.mastered.is_(False), ReviewItem.due_at <= now
    )
    due = union_all(mistakes, items).subquery()
    return (
        select(due.c.user_id.label("user_id"), func.count().label("due"))
        .group_by(due.c.user_id)
        .subquery()
    )


class ReviewRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def commit(self) -> None:
        await self.db.commit()

    # --- mistakes -------------------------------------------------------------

    async def list_mistakes_for(self, user_id: str, challenge_ids: list[str]) -> list[UserMistake]:
        if not challenge_ids:
            return []
        statement = select(UserMistake).where(
            UserMistake.user_id == user_id, UserMistake.challenge_id.in_(challenge_ids)
        )
        result = await self.db.execute(statement)
        return list(result.scalars().all())

    async def get_mistake(self, user_id: str, challenge_id: str) -> UserMistake | None:
        statement = select(UserMistake).where(
            UserMistake.user_id == user_id, UserMistake.challenge_id == challenge_id
        )
        result = await self.db.execute(statement)
        return result.scalar_one_or_none()

    def add(
        self,
        row: UserMistake
        | ReviewItem
        | LessonRemediation
        | LessonRemediationItem
        | GrammarAnswer,
    ) -> None:
        self.db.add(row)

    async def page_mistakes(
        self, user_id: str, *, mastered: bool | None, limit: int, offset: int
    ) -> tuple[list[tuple[UserMistake, Challenge]], int]:
        """Newest mistake first, with each question and its options loaded."""
        filters = [UserMistake.user_id == user_id]
        if mastered is not None:
            filters.append(UserMistake.mastered.is_(mastered))
        total = await self.db.scalar(select(func.count()).select_from(UserMistake).where(*filters))
        statement = (
            select(UserMistake, Challenge)
            .join(Challenge, Challenge.id == UserMistake.challenge_id)
            .where(*filters)
            .options(
                selectinload(Challenge.options),
                selectinload(Challenge.passage),
                selectinload(Challenge.lesson),
            )
            .order_by(UserMistake.last_wrong_at.desc(), UserMistake.id)
            .limit(limit)
            .offset(offset)
        )
        result = await self.db.execute(statement)
        return [(row[0], row[1]) for row in result.all()], int(total or 0)

    async def list_due(
        self, user_id: str, now: datetime, *, limit: int, exclude: set[str]
    ) -> list[UserMistake]:
        """Due questions, the longest overdue first."""
        statement = (
            select(UserMistake)
            .where(
                UserMistake.user_id == user_id,
                UserMistake.mastered.is_(False),
                UserMistake.due_at.is_not(None),
                UserMistake.due_at <= now,
                ~_reviewed_as_an_item(),
            )
            .order_by(UserMistake.due_at, UserMistake.id)
            .limit(limit + len(exclude))
        )
        result = await self.db.execute(statement)
        rows = [row for row in result.scalars().all() if row.challenge_id not in exclude]
        return rows[:limit]

    async def counts(self, user_id: str, now: datetime) -> tuple[int, int, int]:
        """(due, active, mastered) mistakes in one round trip."""
        statement = select(
            func.count().filter(
                UserMistake.mastered.is_(False),
                UserMistake.due_at.is_not(None),
                UserMistake.due_at <= now,
                ~_reviewed_as_an_item(),
            ),
            func.count().filter(UserMistake.mastered.is_(False)),
            func.count().filter(UserMistake.mastered.is_(True)),
        ).where(UserMistake.user_id == user_id)
        row = (await self.db.execute(statement)).one()
        return int(row[0]), int(row[1]), int(row[2])

    # --- review items ---------------------------------------------------------

    async def lesson_keys(self, lesson_id: str) -> list[tuple[str, str]]:
        """(question, what it is about) for every question of a lesson that has a key."""
        statement = (
            select(Challenge.id, Challenge.review_key)
            .where(Challenge.lesson_id == lesson_id, Challenge.review_key.is_not(None))
            .order_by(Challenge.order_index)
        )
        result = await self.db.execute(statement)
        return [(row[0], row[1]) for row in result.all()]

    async def list_items(self, user_id: str, review_keys: list[str]) -> list[ReviewItem]:
        if not review_keys:
            return []
        statement = select(ReviewItem).where(
            ReviewItem.user_id == user_id, ReviewItem.review_key.in_(review_keys)
        )
        return list((await self.db.execute(statement)).scalars().all())

    async def list_due_items(self, user_id: str, now: datetime, *, limit: int) -> list[ReviewItem]:
        """Due items, the longest overdue first."""
        statement = (
            select(ReviewItem)
            .where(
                ReviewItem.user_id == user_id,
                ReviewItem.mastered.is_(False),
                ReviewItem.due_at <= now,
            )
            .order_by(ReviewItem.due_at, ReviewItem.id)
            .limit(limit)
        )
        return list((await self.db.execute(statement)).scalars().all())

    async def count_due_items(self, user_id: str, now: datetime) -> int:
        total = await self.db.scalar(
            select(func.count())
            .select_from(ReviewItem)
            .where(
                ReviewItem.user_id == user_id,
                ReviewItem.mastered.is_(False),
                ReviewItem.due_at <= now,
            )
        )
        return int(total or 0)

    async def candidates(
        self, user_id: str, review_keys: list[str], lesson_id: str | None = None
    ) -> list[Candidate]:
        """Every question that may be asked about these keys.

        A word can be asked in any format. A grammar point only through
        questions of lessons the learner has completed: later lessons on the
        same point are harder and not learnt yet. `lesson_id` counts as completed
        too: the lesson whose mistakes are being fixed.
        """
        if not review_keys:
            return []
        completed = exists().where(
            UserLessonProgress.user_id == user_id,
            UserLessonProgress.lesson_id == Challenge.lesson_id,
            UserLessonProgress.completed_at.is_not(None),
        )
        statement = select(
            Challenge.id,
            Challenge.review_key,
            Challenge.tags,
            Challenge.typing_hint.is_not(None),
        ).where(
            Challenge.review_key.in_(review_keys),
            or_(
                Challenge.review_key.not_like(f"{GRAMMAR_PREFIX}%"),
                completed,
                Challenge.lesson_id == lesson_id,
            ),
        )
        result = await self.db.execute(statement)
        return [
            Candidate(
                challenge_id,
                key,
                is_judgement=JUDGEMENT_TAG in (tags or []),
                is_typable=typable,
                is_picture=PICTURE_TAG in (tags or []),
            )
            for challenge_id, key, tags, typable in result.all()
        ]

    async def list_mistakes_about(
        self, user_id: str, review_keys: list[str]
    ) -> list[tuple[UserMistake, str]]:
        if not review_keys:
            return []
        statement = (
            select(UserMistake, Challenge.review_key)
            .join(Challenge, Challenge.id == UserMistake.challenge_id)
            .where(UserMistake.user_id == user_id, Challenge.review_key.in_(review_keys))
        )
        return [(row[0], row[1]) for row in (await self.db.execute(statement)).all()]

    # --- remediation gates -----------------------------------------------------

    async def get_open_remediation(self, user_id: str, lesson_id: str) -> LessonRemediation | None:
        statement = select(LessonRemediation).where(
            LessonRemediation.user_id == user_id,
            LessonRemediation.lesson_id == lesson_id,
            LessonRemediation.status == RemediationStatus.OPEN,
        )
        result = await self.db.execute(statement)
        return result.scalar_one_or_none()

    async def list_open_remediations(self, user_id: str) -> list[LessonRemediation]:
        statement = (
            select(LessonRemediation)
            .where(
                LessonRemediation.user_id == user_id,
                LessonRemediation.status == RemediationStatus.OPEN,
            )
            .order_by(LessonRemediation.created_at)
        )
        result = await self.db.execute(statement)
        return list(result.scalars().all())

    async def count_open_remediations(self, user_id: str) -> int:
        total = await self.db.scalar(
            select(func.count())
            .select_from(LessonRemediation)
            .where(
                LessonRemediation.user_id == user_id,
                LessonRemediation.status == RemediationStatus.OPEN,
            )
        )
        return int(total or 0)
