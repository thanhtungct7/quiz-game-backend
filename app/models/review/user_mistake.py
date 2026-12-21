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


class UserMistake(Base):
    """One question a learner has got wrong at least once.

    It is both entries of the "Sổ lỗi sai" (the mistake notebook) and the
    spaced-repetition queue: `box` is the Leitner box (1-5) and `due_at` when the
    question next comes back. A mastered entry stays in the notebook but leaves
    the queue (`due_at` is NULL). See `services/review/leitner.py` for how the
    two move.

    Unlike `UserChallengeProgress`, which keeps the best-ever outcome, this row
    remembers the mistakes -- a question answered right once and wrong three
    times reads "Sai 3 lần" here.
    """

    __tablename__ = "user_mistakes"
    __table_args__ = (
        UniqueConstraint("user_id", "challenge_id", name="uq_user_mistakes_user_id_challenge_id"),
        CheckConstraint("box BETWEEN 1 AND 5", name="ck_user_mistakes_box_range"),
        Index("ix_user_mistakes_user_due", "user_id", "mastered", "due_at"),
        Index("ix_user_mistakes_user_last_wrong", "user_id", "last_wrong_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    challenge_id: Mapped[str] = mapped_column(
        ForeignKey("challenges.id", ondelete="CASCADE"), nullable=False, index=True
    )
    lesson_id: Mapped[str] = mapped_column(
        ForeignKey("lessons.id", ondelete="CASCADE"), nullable=False
    )
    wrong_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    correct_review_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    box: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1, server_default="1")
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    mastered: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    first_wrong_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_wrong_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    mastered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
