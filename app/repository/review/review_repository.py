"""Storage for the mistake notebook and the post-battle remediation gate."""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.content.challenge import Challenge
from app.models.review.lesson_remediation import (
    LessonRemediation,
    LessonRemediationItem,
    RemediationStatus,
)
from app.models.review.user_mistake import UserMistake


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

    def add(self, row: UserMistake | LessonRemediation | LessonRemediationItem) -> None:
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
            )
            .order_by(UserMistake.due_at, UserMistake.id)
            .limit(limit + len(exclude))
        )
        result = await self.db.execute(statement)
        rows = [row for row in result.scalars().all() if row.challenge_id not in exclude]
        return rows[:limit]

    async def counts(self, user_id: str, now: datetime) -> tuple[int, int, int]:
        """(due, active, mastered) in one round trip."""
        statement = select(
            func.count().filter(
                UserMistake.mastered.is_(False),
                UserMistake.due_at.is_not(None),
                UserMistake.due_at <= now,
            ),
            func.count().filter(UserMistake.mastered.is_(False)),
            func.count().filter(UserMistake.mastered.is_(True)),
        ).where(UserMistake.user_id == user_id)
        row = (await self.db.execute(statement)).one()
        return int(row[0]), int(row[1]), int(row[2])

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
