"""Add review_items: spaced review of everything learnt, not only mistakes.

`challenges.review_key` names what a question is about (`word:…`, `phrase:…`,
`grammar:…`); `review_items` schedules those per learner. Existing questions
get their key from `python -m scripts.import_learning_path --refresh`.

Revision ID: 20261223_0036
Revises: 20261222_0035
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261223_0036"
down_revision: str | None = "20261222_0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("challenges", sa.Column("review_key", sa.String(length=80), nullable=True))
    op.create_index("ix_challenges_review_key", "challenges", ["review_key"])
    op.create_table(
        "review_items",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("review_key", sa.String(length=80), nullable=False),
        sa.Column("last_challenge_id", sa.String(length=36), nullable=True),
        sa.Column("correct_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("wrong_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("box", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("mastered", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "learned_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("last_reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("mastered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("box BETWEEN 1 AND 5", name="ck_review_items_box_range"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "review_key", name="uq_review_items_user_id_review_key"),
    )
    op.create_index("ix_review_items_user_due", "review_items", ["user_id", "mastered", "due_at"])


def downgrade() -> None:
    op.drop_table("review_items")
    op.drop_index("ix_challenges_review_key", table_name="challenges")
    op.drop_column("challenges", "review_key")
