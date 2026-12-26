from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.content.challenge_option import ChallengeOption


class ChallengeOptionRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create(self, option: ChallengeOption) -> ChallengeOption:
        self.db.add(option)
        await self.db.commit()
        await self.db.refresh(option)
        return option

    async def update(
        self, option: ChallengeOption, data: dict[str, object]
    ) -> ChallengeOption:
        for field, value in data.items():
            setattr(option, field, value)
        await self.db.commit()
        await self.db.refresh(option)
        return option