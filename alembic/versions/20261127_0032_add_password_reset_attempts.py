"""Add the attempt counter that `password_reset_tokens` has been missing.

`PasswordResetService.confirm_password_reset` counts wrong guesses on this column and
revokes the token at five. That counter is the only thing between a six-digit reset
code and brute force, and the model has declared it since the limit was written -- but
no migration ever added it. A database built by `alembic upgrade head` therefore has no
such column, and every reset attempt dies on the SELECT instead.

Revision ID: 20261127_0032
Revises: 20260919_0031
Create Date: 2026-11-27
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261127_0032"
down_revision: str | None = "20260919_0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # server_default so rows that predate the column start at zero attempts rather
    # than blocking the NOT NULL.
    op.add_column(
        "password_reset_tokens",
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("password_reset_tokens", "attempts")
