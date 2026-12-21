"""Add the mistake notebook and the post-battle remediation gate.

`user_mistakes` is one row per question a learner has got wrong: the notebook
entry and its Leitner spaced-repetition state (`box`, `due_at`).

`lesson_remediations` / `lesson_remediation_items` hold the gate a battle won
with wrong answers opens instead of completing its lesson. At most one gate per
learner and lesson is OPEN, held by a partial unique index.

Revision ID: 20261221_0034
Revises: 20261127_0033
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20261221_0034"
down_revision: str | None = "20261127_0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

remediation_status = postgresql.ENUM(
    "OPEN", "COMPLETED", name="remediation_status", create_type=False
)


def upgrade() -> None:
    op.create_table(
        "user_mistakes",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("challenge_id", sa.String(length=36), nullable=False),
        sa.Column("lesson_id", sa.String(length=36), nullable=False),
        sa.Column("wrong_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("correct_review_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("box", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("mastered", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "first_wrong_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "last_wrong_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("last_reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("mastered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("box BETWEEN 1 AND 5", name="ck_user_mistakes_box_range"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["challenge_id"], ["challenges.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["lesson_id"], ["lessons.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id", "challenge_id", name="uq_user_mistakes_user_id_challenge_id"
        ),
    )
    op.create_index("ix_user_mistakes_challenge_id", "user_mistakes", ["challenge_id"])
    op.create_index("ix_user_mistakes_user_due", "user_mistakes", ["user_id", "mastered", "due_at"])
    op.create_index(
        "ix_user_mistakes_user_last_wrong", "user_mistakes", ["user_id", "last_wrong_at"]
    )

    remediation_status.create(op.get_bind(), checkfirst=True)
    op.create_table(
        "lesson_remediations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("lesson_id", sa.String(length=36), nullable=False),
        sa.Column("battle_id", sa.String(length=36), nullable=True),
        sa.Column("status", remediation_status, nullable=False, server_default="OPEN"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["lesson_id"], ["lessons.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_lesson_remediations_user_id", "lesson_remediations", ["user_id"])
    op.create_index("ix_lesson_remediations_lesson_id", "lesson_remediations", ["lesson_id"])
    op.create_index(
        "uq_lesson_remediations_one_open",
        "lesson_remediations",
        ["user_id", "lesson_id"],
        unique=True,
        postgresql_where=sa.text("status = 'OPEN'"),
    )

    op.create_table(
        "lesson_remediation_items",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("remediation_id", sa.String(length=36), nullable=False),
        sa.Column("challenge_id", sa.String(length=36), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cleared", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("cleared_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["remediation_id"], ["lesson_remediations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["challenge_id"], ["challenges.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "remediation_id", "challenge_id", name="uq_lesson_remediation_items_challenge"
        ),
    )
    op.create_index(
        "ix_lesson_remediation_items_remediation_id",
        "lesson_remediation_items",
        ["remediation_id"],
    )
    op.create_index(
        "ix_lesson_remediation_items_challenge_id",
        "lesson_remediation_items",
        ["challenge_id"],
    )


def downgrade() -> None:
    op.drop_table("lesson_remediation_items")
    op.drop_index("uq_lesson_remediations_one_open", table_name="lesson_remediations")
    op.drop_table("lesson_remediations")
    remediation_status.drop(op.get_bind(), checkfirst=True)
    op.drop_table("user_mistakes")
