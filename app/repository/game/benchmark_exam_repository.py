from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.game.benchmark_exam_attempt import BenchmarkAttemptStatus, BenchmarkExamAttempt


class BenchmarkExamRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create(self, attempt: BenchmarkExamAttempt) -> BenchmarkExamAttempt:
        self.db.add(attempt)
        try:
            await self.db.commit()
        except IntegrityError:
            await self.db.rollback()
            raise
        return attempt

    async def get_for_update(self, user_id: str, attempt_id: str) -> BenchmarkExamAttempt | None:
        statement = (
            select(BenchmarkExamAttempt)
            .where(
                BenchmarkExamAttempt.id == attempt_id,
                BenchmarkExamAttempt.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_in_progress(self, user_id: str) -> BenchmarkExamAttempt | None:
        statement = select(BenchmarkExamAttempt).where(
            BenchmarkExamAttempt.user_id == user_id,
            BenchmarkExamAttempt.status == BenchmarkAttemptStatus.IN_PROGRESS,
        )
        return result.scalar_one_or_none()

    async def list_for_user(self, user_id: str, limit: int) -> list[BenchmarkExamAttempt]:
        statement = (
            select(BenchmarkExamAttempt)
            .where(BenchmarkExamAttempt.user_id == user_id)
            .order_by(BenchmarkExamAttempt.started_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())
