"""Set the admin's password in the database to FIRST_ADMIN_PASSWORD from .env.

The startup seed only ever creates the admin, so changing .env alone leaves an
existing admin on the old password. Also signs that admin out everywhere.

Usage:
    conda run -n backend python -m scripts.reset_admin_password
"""

import asyncio
from datetime import UTC, datetime

from app.core.config import settings
from app.core.security import hash_password
from app.db.session import AsyncSessionFactory, engine
from app.repository.auth.refresh_token_repository import RefreshTokenRepository
from app.repository.auth.user_repository import UserRepository


async def main() -> None:
    if settings.first_admin_email is None or settings.first_admin_password is None:
        raise SystemExit("Set FIRST_ADMIN_EMAIL and FIRST_ADMIN_PASSWORD in .env first")
    email = str(settings.first_admin_email).strip().lower()
    async with AsyncSessionFactory() as db:
        users = UserRepository(db)
        user = await users.get_user_by_email(email)
        if user is None or not user.is_admin:
            raise SystemExit(f"No admin account with email {email}")
        await RefreshTokenRepository(db).revoke_all_for_user(user.id, revoked_at=datetime.now(UTC))
        await users.update(
            user, hashed_password=hash_password(settings.first_admin_password.get_secret_value())
        )
    await engine.dispose()
    print(f"Password updated for {email}")


if __name__ == "__main__":
    asyncio.run(main())
