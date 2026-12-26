from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auth.user import User
from app.models.game.season import GameSeason, SeasonRating


class SeasonRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def active(self) -> GameSeason | None:
        statement = (
            select(GameSeason)
            .where(GameSeason.is_active.is_(True))
            .order_by(GameSeason.starts_at.desc())
            .limit(1)
        )
        result = await self.db.execute(statement)
        return result.scalar_one_or_none()

    async def close(self, season: GameSeason, ended_at: datetime) -> None:
        season.is_active = False
        season.ends_at = min(season.ends_at, ended_at)
        await self.db.commit()

    async def rating(self, season_id: str, user_id: str) -> SeasonRating | None:
        statement = select(SeasonRating).where(
            SeasonRating.season_id == season_id, SeasonRating.user_id == user_id
        )
        result = await self.db.execute(statement)
        return result.scalar_one_or_none()

    async def save_rating(
        self, record: SeasonRating, data: dict[str, object]
    ) -> SeasonRating:
        for field, value in data.items():
            setattr(record, field, value)
        await self.db.commit()
        await self.db.refresh(record)
        return record
