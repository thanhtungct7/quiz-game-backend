from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auth.user import User
from app.models.duo.duo_rating import DuoRating


class DuoRatingRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get_by_user(self, user_id: str) -> DuoRating | None:
        statement = select(DuoRating).where(DuoRating.user_id == user_id)
        result = await self.db.execute(statement)
        return result.scalar_one_or_none()

    async def save(self, rating: DuoRating, data: dict[str, object]) -> DuoRating:
        for field, value in data.items():
            setattr(rating, field, value)
        await self.db.commit()
        await self.db.refresh(rating)
        return rating

    async def leaderboard(self, limit: int, offset: int = 0) -> list[tuple[DuoRating, User]]:
        statement = (
            select(DuoRating, User)
            .join(User, User.id == DuoRating.user_id)
            .where(DuoRating.matches_played > 0)
            .order_by(DuoRating.rating.desc(), DuoRating.wins.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self.db.execute(statement)
        return [(rating, user) for rating, user in result.all()]

    async def ratings_by_user_ids(self, user_ids: list[str]) -> dict[str, int]:
        if not user_ids:
            return {}
        statement = select(DuoRating).where(DuoRating.user_id.in_(user_ids))
        result = await self.db.execute(statement)
        return {record.user_id: record.rating for record in result.scalars().all()}

