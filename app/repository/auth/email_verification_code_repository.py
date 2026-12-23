from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auth.email_verification_code import EmailVerificationCode


class EmailVerificationCodeRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get_for_update(self, user_id: str) -> EmailVerificationCode | None:
        code: EmailVerificationCode | None = await self.db.scalar(
            select(EmailVerificationCode)
            .where(EmailVerificationCode.user_id == user_id)
            .with_for_update()
        )
        return code

    async def replace(self, user_id: str, code_hash: str, expires_at: datetime) -> None:
        """An upsert, so two requests at once cannot collide on the primary key."""
        values = {"code_hash": code_hash, "expires_at": expires_at, "attempts": 0}
        await self.db.execute(
            insert(EmailVerificationCode)
            .values(user_id=user_id, **values)
            .on_conflict_do_update(index_elements=["user_id"], set_=values)
        )
        await self.db.commit()

    async def count_attempt(self, code: EmailVerificationCode) -> None:
        code.attempts += 1
        await self.db.commit()

    async def delete(self, code: EmailVerificationCode) -> None:
        """Left uncommitted, to land together with the account being verified."""
        await self.db.delete(code)
