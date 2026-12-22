"""Add lesson_remediation_items.asked_challenge_id: the question a gate asks
in place of the one that was missed.

Revision ID: 20261225_0038
Revises: 20261224_0037
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261225_0038"
down_revision: str | None = "20261224_0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "lesson_remediation_items"
_FK = "fk_lesson_remediation_items_asked_challenge_id"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("asked_challenge_id", sa.String(length=36), nullable=True))
    op.create_foreign_key(
        _FK, _TABLE, "challenges", ["asked_challenge_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.drop_constraint(_FK, _TABLE, type_="foreignkey")
    op.drop_column(_TABLE, "asked_challenge_id")
