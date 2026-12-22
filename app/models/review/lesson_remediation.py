from datetime import datetime
from enum import StrEnum
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class RemediationStatus(StrEnum):
    OPEN = "OPEN"
    COMPLETED = "COMPLETED"


class LessonRemediation(Base):
    """The gate between a won battle and a completed lesson.

    A battle won with wrong answers no longer completes its lesson. It opens
    one of these instead, holding every question that was missed; the lesson is
    completed when the last of them has been answered right
    (`ReviewService.answer_remediation`).

    At most one gate per learner and lesson is OPEN -- held by the partial
    unique index, so a second win while the first gate is still open merges
    into it instead of opening another.
    """

    __tablename__ = "lesson_remediations"
    __table_args__ = (
        Index(
            "uq_lesson_remediations_one_open",
            "user_id",
            "lesson_id",
            unique=True,
            postgresql_where=text("status = 'OPEN'"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    lesson_id: Mapped[str] = mapped_column(
        ForeignKey("lessons.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # The battle that last opened or grew the gate. A trace, not a foreign key:
    # battles are housekept on their own schedule.
    battle_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[RemediationStatus] = mapped_column(
        Enum(RemediationStatus, name="remediation_status"),
        nullable=False,
        default=RemediationStatus.OPEN,
        server_default=RemediationStatus.OPEN.value,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    items: Mapped[list["LessonRemediationItem"]] = relationship(
        "LessonRemediationItem",
        back_populates="remediation",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="LessonRemediationItem.position",
        lazy="selectin",
    )


class LessonRemediationItem(Base):
    """One missed question inside a gate. Cleared by a single right answer.

    The learner has just been shown the answer to the missed question, so what
    is asked is, where there is one, another question about the same thing.
    """

    __tablename__ = "lesson_remediation_items"
    __table_args__ = (
        UniqueConstraint(
            "remediation_id", "challenge_id", name="uq_lesson_remediation_items_challenge"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    remediation_id: Mapped[str] = mapped_column(
        ForeignKey("lesson_remediations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    challenge_id: Mapped[str] = mapped_column(
        ForeignKey("challenges.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # None asks the missed question itself.
    asked_challenge_id: Mapped[str | None] = mapped_column(
        ForeignKey(
            "challenges.id",
            ondelete="SET NULL",
            name="fk_lesson_remediation_items_asked_challenge_id",
        ),
        nullable=True,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    cleared: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    remediation: Mapped[LessonRemediation] = relationship(
        "LessonRemediation", back_populates="items"
    )

    @property
    def asked_id(self) -> str:
        return self.asked_challenge_id or self.challenge_id
