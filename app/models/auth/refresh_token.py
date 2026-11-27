from datetime import datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.auth.user import User


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    # Every token descended from one login shares this id, so a replay can revoke the
    # whole chain at once -- see AuthService._handle_replay. A fresh login opens a new
    # family; a rotation stays in the one it came from. The default is only a safety
    # net: AuthService always sets it explicitly, which is also what makes it visible
    # to tests that never touch a database.
    family_id: Mapped[str] = mapped_column(
        String(36), nullable=False, index=True, default=lambda: str(uuid4())
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    device_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    user: Mapped["User"] = relationship("User", back_populates="refresh_tokens")
