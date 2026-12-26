from datetime import UTC, datetime

from sqlalchemy import delete, func, null, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.conversation.conversation_message import ConversationMessage, MessageRole
from app.models.conversation.conversation_session import ConversationSession


class ConversationRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create_session(
        self, session: ConversationSession, opening: ConversationMessage
    ) -> ConversationSession:
        self.db.add(session)
        await self.db.flush()
        opening.session_id = session.id
        self.db.add(opening)
        await self.db.commit()
        return session

    async def list_sessions(
        self, user_id: str, *, limit: int, before: datetime | None
    ) -> list[ConversationSession]:
        """Newest first. `before` is the `started_at` of the last row already shown."""
        statement = (
            select(ConversationSession)
            .where(
                ConversationSession.user_id == user_id,
                ConversationSession.deleted_at.is_(None),
            )
            .order_by(ConversationSession.started_at.desc())
            .limit(limit)
        )
        if before is not None:
            statement = statement.where(ConversationSession.started_at < before)
        return list((await self.db.execute(statement)).scalars())

    async def get_message(self, session_id: str, message_id: str) -> ConversationMessage | None:
        statement = select(ConversationMessage).where(
            ConversationMessage.id == message_id, ConversationMessage.session_id == session_id
        )
        return (await self.db.execute(statement)).scalar_one_or_none()

    async def delete_session(self, session: ConversationSession) -> None:
        """Erase what was said, and keep the bare row for `count_started_since`."""
        await self.db.execute(
            delete(ConversationMessage).where(ConversationMessage.session_id == session.id)
        )
        await self.db.execute(
            update(ConversationSession)
            .where(ConversationSession.id == session.id)
            .values(feedback=null(), score=None, deleted_at=datetime.now(UTC))
        )
        await self.db.commit()
