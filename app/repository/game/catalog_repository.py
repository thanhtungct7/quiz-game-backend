from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.content.course import Course
from app.models.content.unit import Unit
from app.models.game.game_class import GameClass
from app.models.game.skill import Skill


class CatalogRepository:
    """Reads and seeds the class / skill catalog."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list_classes(self) -> list[GameClass]:
        statement = (
            select(GameClass)
            .where(GameClass.is_active.is_(True))
            .order_by(GameClass.sort_order, GameClass.code)
        )
        result = await self.db.execute(statement)
        return list(result.scalars().all())

    async def list_skills(self) -> list[Skill]:
        statement = (
            select(Skill)
            .where(Skill.is_active.is_(True))
            .order_by(Skill.sort_order, Skill.code)
        )
        result = await self.db.execute(statement)
        return list(result.scalars().all())

    async def skills_by_codes(self, codes: list[str]) -> dict[str, Skill]:
        if not codes:
            return {}
        statement = select(Skill).where(Skill.code.in_(codes))
        result = await self.db.execute(statement)
        return {skill.code: skill for skill in result.scalars().all()}

    async def upsert_skill(self, code: str, data: dict[str, object]) -> Skill:
        statement = select(Skill).where(Skill.code == code)
        result = await self.db.execute(statement)
        existing = result.scalar_one_or_none()
        if existing is None:
            existing = Skill(code=code)
            self.db.add(existing)
        for field, value in data.items():
            setattr(existing, field, value)
        await self.db.commit()
        await self.db.refresh(existing)
        return existing

