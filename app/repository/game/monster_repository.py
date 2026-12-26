from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.game.monster import Monster


class MonsterRepository:
    """Reads and seeds the monster catalog."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def upsert_monster(self, code: str, data: dict[str, object]) -> Monster:
        existing = await self.get_by_code(code)
        if existing is None:
            existing = Monster(code=code)
            self.db.add(existing)
        for field, value in data.items():
            setattr(existing, field, value)
        await self.db.commit()
        await self.db.refresh(existing)
        return existing
