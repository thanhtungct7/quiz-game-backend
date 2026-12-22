from datetime import datetime
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ReviewItem(Base):
    """One thing a learner has learnt and must not forget: a word, a fixed
    phrase or a grammar point.

    Created when a lesson teaching it is completed, whether or not anything was
    missed. It is scheduled like a mistake (`services/review/leitner.py`) but
    names *what* was learnt (`Challenge.review_key`), not one question, so each
    showing can ask about it differently.
    """

    __tablename__ = "review_items"
    __table_args__ = (
        UniqueConstraint("user_id", "review_key", name="uq_review_items_user_id_review_key"),
        CheckConstraint("box BETWEEN 1 AND 5", name="ck_review_items_box_range"),
        Index("ix_review_items_user_due", "user_id", "mastered", "due_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    review_key: Mapped[str] = mapped_column(String(80), nullable=False)
    # The question that last asked about it, so the next showing picks another.
    # A trace, not a foreign key: a deleted question simply no longer matches.
    last_challenge_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    correct_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    wrong_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    box: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1, server_default="1")
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    mastered: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    learned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    mastered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
