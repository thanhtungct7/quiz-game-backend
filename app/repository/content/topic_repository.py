from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.content.topic import Topic


class TopicRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create(self, topic: Topic) -> Topic:
        self.db.add(topic)
        await self.db.commit()
        await self.db.refresh(topic)
        return topic

    async def get_by_name(self, name: str) -> Topic | None:
        result = await self.db.execute(select(Topic).where(Topic.name == name))
        return result.scalar_one_or_none()

    async def delete(self, topic: Topic) -> None:
        await self.db.delete(topic)
        await self.db.commit()
