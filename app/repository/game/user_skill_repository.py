from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.game.skill import Skill
from app.models.game.user_skill import UserSkill, UserSkillLoadout


class UserSkillRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def owned_skill_ids(self, user_id: str) -> set[str]:
        statement = select(UserSkill.skill_id).where(UserSkill.user_id == user_id)
        result = await self.db.execute(statement)
        return set(result.scalars().all())

    async def grant_many(self, user_id: str, skill_ids: list[str]) -> None:
        if not skill_ids:
            return
        self.db.add_all(
            [UserSkill(user_id=user_id, skill_id=skill_id) for skill_id in skill_ids]
        )
        await self.db.commit()

    async def equipped_slot_by_skill_id(self, user_id: str) -> dict[str, int]:
        statement = select(UserSkillLoadout).where(UserSkillLoadout.user_id == user_id)
        result = await self.db.execute(statement)
        return {row.skill_id: row.slot_index for row in result.scalars().all()}

    async def clear_loadout(self, user_id: str) -> None:
        await self.db.execute(
            delete(UserSkillLoadout).where(UserSkillLoadout.user_id == user_id)
        )
        await self.db.commit()
