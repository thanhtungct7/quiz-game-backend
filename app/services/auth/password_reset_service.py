import logging
from datetime import UTC, datetime, timedelta

from fastapi import BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import InvalidPasswordResetTokenError
from app.core.security import (
    create_password_reset_token,
    hash_password,
    hash_password_reset_token,
)
from app.models.auth.password_reset_token import PasswordResetToken
from app.repository.auth.password_reset_token_repository import PasswordResetTokenRepository
from app.repository.auth.refresh_token_repository import RefreshTokenRepository
from app.repository.auth.user_repository import UserRepository
from app.services.auth.email_service import EmailService
from app.core.security import create_password_reset_code, hash_password_reset_code

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5

class PasswordResetService:
    def __init__(
        self,
        db: AsyncSession,
        users: UserRepository,
        reset_tokens: PasswordResetTokenRepository,
        refresh_tokens: RefreshTokenRepository,
        email_service: EmailService,
    ) -> None:
        self.db = db
        self.users = users
        self.reset_tokens = reset_tokens
        self.refresh_tokens = refresh_tokens
        self.email_service = email_service

    async def request_password_reset(
        self, email: str, background_tasks: BackgroundTasks | None = None
    ) -> None:
        """Email a reset link if the address matches a resettable account.

        Always returns silently for an unknown, inactive, or Google-only
        account — the caller must not be able to tell which case it was,
        or this endpoint becomes an email enumeration oracle.

        Pass [background_tasks] so the SMTP roundtrip runs after the response:
        it takes up to `smtp_timeout_seconds`, and a failing send must not turn
        into a 500 that only ever fires for addresses that do exist — which is
        the very oracle the silent returns above are avoiding.
        """
        user = await self.users.get_user_by_email(email)

        if user is None or not user.is_active or user.hashed_password is None:
            return
        now = datetime.now(UTC)
        raw_code = create_password_reset_code()
        token_hash = hash_password_reset_code(raw_code, user.id)
        reset_token = PasswordResetToken(
            user_id=user.id,
            token_hash=token_hash,
            expires_at=now + timedelta(minutes=settings.password_reset_expire_minutes),
        )
        await self.reset_tokens.replace_active_token(reset_token, revoked_at=now)

        if background_tasks is None:
            await self._send_reset_email(user.email, raw_code)
        else:
            background_tasks.add_task(self._send_reset_email, user.email, raw_code)

    async def _send_reset_email(self, recipient: str, raw_token: str) -> None:
        try:
            await self.email_service.send_password_reset(
                recipient=recipient,
                reset_token=raw_token,
            )
        except Exception:
            # The token is already stored, so a retry of the request works; there is
            # nothing useful to tell the caller, who has had its 202 either way.
            logger.exception("Could not send the password reset email")

    async def reset_password(self, email: str, code: str, new_password: str) -> None:
        """Consume a one-time reset token to set a new password and sign
        the user out everywhere, so a leaked session can't survive a reset
        the account owner triggered because they suspected a compromise."""
        user = await self.users.get_user_by_email(email)
        if user is None or not user.is_active: 
            raise InvalidPasswordResetTokenError("Email not found or code invalid")

        now = datetime.now(UTC)
        reset_token = await self.reset_tokens.get_activate_token_by_user_id(user.id)

        if reset_token is None or reset_token.expires_at < now:
            raise InvalidPasswordResetTokenError("Invalid or expired password reset token")

        if reset_token.attempts >= MAX_ATTEMPTS:
            reset_token.revoked_at = now
            await self.db.commit()
            raise InvalidPasswordResetTokenError("Password reset token has been used too many times")

        expected_hash = hash_password_reset_code(code, user.id)
        if reset_token.token_hash != expected_hash:
            reset_token.attempts +=1
            await self.db.commit()
            remaining = MAX_ATTEMPTS - reset_token.attempts
            raise InvalidPasswordResetTokenError(f"Invalid password reset token. {remaining} attempts remaining.")

        user.hashed_password = hash_password(new_password)
        reset_token.used_at = now

        await self.refresh_tokens.revoke_all_for_user(user.id, revoked_at=now)
        await self.db.commit()