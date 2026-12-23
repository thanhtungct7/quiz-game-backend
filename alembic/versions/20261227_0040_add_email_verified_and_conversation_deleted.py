"""Add users.email_verified_at and conversation_sessions.deleted_at.

Google accounts and admins start out verified. Every other password account starts
unverified, because nothing ever checked its address.

Revision ID: 20261227_0040
Revises: 20261226_0039
Create Date: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261227_0040"
down_revision: str | None = "20261226_0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users", sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.execute(
        "UPDATE users SET email_verified_at = created_at "
        "WHERE google_subject IS NOT NULL OR is_admin"
    )
    op.add_column(
        "conversation_sessions",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    # Without the column a deleted conversation would come back as an empty one.
    op.execute("DELETE FROM conversation_sessions WHERE deleted_at IS NOT NULL")
    op.drop_column("conversation_sessions", "deleted_at")
    op.drop_column("users", "email_verified_at")
