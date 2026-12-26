from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.content.unit import Unit


class UnitRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create(self, unit: Unit) -> Unit:
        self.db.add(unit)
        await self.db.commit()
        await self.db.refresh(unit)
        return unit

    async def get_by_course_and_order(self, course_id: str, order_index: int) -> Unit | None:
        statement = select(Unit).where(
            Unit.course_id == course_id, Unit.order_index == order_index
        )
        result = await self.db.execute(statement)
        return result.scalar_one_or_none()

    async def delete(self, unit: Unit) -> None:
        await self.db.delete(unit)
        await self.db.commit()
