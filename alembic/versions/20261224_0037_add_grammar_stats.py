"""Add grammar_points and grammar_answers: how a learner does on each point.

`grammar_points` is filled by `python -m scripts.import_learning_path --refresh`.

Revision ID: 20261224_0037
Revises: 20261223_0036
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20261224_0037"
down_revision: str | None = "20261223_0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "grammar_points",
        sa.Column("review_key", sa.String(length=80), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("cefr_level", sa.String(length=20), nullable=False),
        sa.Column("order_index", sa.Integer(), nullable=False),
        sa.Column("tip", postgresql.JSONB(), nullable=True),
        sa.PrimaryKeyConstraint("review_key"),
    )
    op.create_table(
        "grammar_answers",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("review_key", sa.String(length=80), nullable=False),
        sa.Column("challenge_id", sa.String(length=36), nullable=False),
        sa.Column("correct", sa.Boolean(), nullable=False),
        sa.Column(
            "answered_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["challenge_id"], ["challenges.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_grammar_answers_user_key_time",
        "grammar_answers",
        ["user_id", "review_key", "answered_at"],
    )
    op.create_index("ix_grammar_answers_challenge_id", "grammar_answers", ["challenge_id"])


def downgrade() -> None:
    op.drop_table("grammar_answers")
    op.drop_table("grammar_points")
