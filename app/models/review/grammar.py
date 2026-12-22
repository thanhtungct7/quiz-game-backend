from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class GrammarPoint(Base):
    """A grammar point questions are about: its name, level and tip.

    Written by scripts/import_learning_path.py. `review_key` is the
    `grammar:<topic>` those questions carry; `tip` holds a `GrammarTip`.
    """

    __tablename__ = "grammar_points"

    review_key: Mapped[str] = mapped_column(String(80), primary_key=True)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    cefr_level: Mapped[str] = mapped_column(String(20), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    tip: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


class GrammarAnswer(Base):
    """One graded answer to a question about a grammar point.

    A log, because what a learner needs to know is how they did *lately*, which
    neither the best-ever `user_challenge_progress` nor the review schedule can
    say. Battles, reviews and practice write here; fixing a mistake right after
    a battle does not, since the answer was on screen a moment before.
    """

    __tablename__ = "grammar_answers"
    __table_args__ = (
        Index("ix_grammar_answers_user_key_time", "user_id", "review_key", "answered_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    review_key: Mapped[str] = mapped_column(String(80), nullable=False)
    challenge_id: Mapped[str] = mapped_column(
        ForeignKey("challenges.id", ondelete="CASCADE"), nullable=False, index=True
    )
    correct: Mapped[bool] = mapped_column(Boolean, nullable=False)
    answered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
