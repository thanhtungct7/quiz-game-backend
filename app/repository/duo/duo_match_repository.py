from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.duo.duo_match import DuoMatch, DuoMatchEndReason, DuoMatchStatus
from app.models.game.duo_match_skill_use import DuoMatchSkillUse


class DuoMatchRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create(self, match: DuoMatch) -> DuoMatch:
        self.db.add(match)
        await self.db.commit()
        await self.db.refresh(match)
        return match

    async def finish(self, match: DuoMatch, data: dict[str, object]) -> DuoMatch:
        """Apply the final result and its rounds in one transaction."""
        for field, value in data.items():
            setattr(match, field, value)
        await self.db.commit()
        await self.db.refresh(match)
        return match

    async def abandon_orphaned(self) -> list[str]:
        """Close matches left IN_PROGRESS by a previous process.

        Live match state lives in memory, so a restart makes every running
        match unreachable; without this they would sit in history forever.

        Returns the ids of the players who were in them, so their energy can be
        handed back: the match charged them and then never ran.
        """
        statement = (
            update(DuoMatch)
            .where(DuoMatch.status == DuoMatchStatus.IN_PROGRESS)
            .values(
                status=DuoMatchStatus.ABANDONED,
                end_reason=DuoMatchEndReason.CANCELLED,
                finished_at=func.now(),
            )
            .returning(DuoMatch.player_one_id, DuoMatch.player_two_id)
        )
        result = await self.db.execute(statement)
        await self.db.commit()
        return [
            user_id for row in result.all() for user_id in row if user_id is not None
        ]
