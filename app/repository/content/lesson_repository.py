from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.content.lesson import Lesson
from app.models.content.lesson_guide import LessonGuide
from app.models.content.unit import Unit


class LessonRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list_path_by_course(self, course_id: str) -> list[Lesson]:
        """Every non-bank lesson of a course in path order, in one query.

        Feeds the course-tree endpoint, which replaces the client's old
        one-request-per-unit walk.
        """
        statement = (
            select(Lesson)
            .join(Unit, Lesson.unit_id == Unit.id)
            .where(Unit.course_id == course_id, Lesson.is_bank.is_(False))
            .order_by(Unit.order_index, Lesson.order_index)
        )
        result = await self.db.execute(statement)
        return list(result.scalars().all())

    async def get_by_unit_and_order(self, unit_id: str, order_index: int) -> Lesson | None:
        statement = select(Lesson).where(
            Lesson.unit_id == unit_id, Lesson.order_index == order_index
        )
        result = await self.db.execute(statement)
        return result.scalar_one_or_none()

    async def delete(self, lesson: Lesson) -> None:
        await self.db.delete(lesson)
        await self.db.commit()
