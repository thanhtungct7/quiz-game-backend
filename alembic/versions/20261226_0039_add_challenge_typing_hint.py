"""Add challenges.typing_hint: how a question is asked for its answer to be typed.

Filled by `python -m scripts.import_learning_path --refresh`.

Revision ID: 20261226_0039
Revises: 20261225_0038
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20261226_0039"
down_revision: str | None = "20261225_0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("challenges", sa.Column("typing_hint", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("challenges", "typing_hint")
