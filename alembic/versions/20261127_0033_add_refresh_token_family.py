"""Group refresh tokens into families so a replay can revoke the whole chain.

Rotation already revokes a token as it is exchanged, so a replayed one is rejected.
What it cannot do is reach the tokens minted *after* it: a thief who refreshes before
the real client ends up holding a live token that rotation never touches. `family_id`
ties every token descended from one login together, which is what lets
`AuthService._handle_replay` end all of them at once.

Revision ID: 20261127_0033
Revises: 20261127_0032
Create Date: 2026-11-27
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261127_0033"
down_revision: str | None = "20261127_0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "refresh_tokens",
        sa.Column("family_id", sa.String(length=36), nullable=True),
    )
    # Every token that already exists becomes a family of one. Before this revision
    # there was no record of which token was rotated out of which, so the chains that
    # exist today cannot be reconstructed -- and a family of one still behaves
    # correctly: replaying it revokes exactly itself.
    op.execute("UPDATE refresh_tokens SET family_id = id WHERE family_id IS NULL")
    op.alter_column("refresh_tokens", "family_id", nullable=False)
    op.create_index(
        "ix_refresh_tokens_family_id",
        "refresh_tokens",
        ["family_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_refresh_tokens_family_id", table_name="refresh_tokens")
    op.drop_column("refresh_tokens", "family_id")
