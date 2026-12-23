import hmac
import logging
from datetime import UTC, datetime, timedelta

from fastapi import BackgroundTasks

from app.core.exceptions import InvalidEmailVerificationError
from app.core.security import create_email_code, hash_email_verification_code
from app.models.auth.email_verification_code import EmailVerificationCode
from app.models.auth.user import User
from app.repository.auth.email_verification_code_repository import (
    EmailVerificationCodeRepository,
)
from app.services.auth.email_service import EmailService

logger = logging.getLogger(__name__)

EXPIRE_MINUTES = 15
MAX_ATTEMPTS = 5
# One answer for every refusal, as for a password reset.
REFUSED = "Invalid or expired verification code"


class EmailVerificationService:
    def __init__(
        self, codes: EmailVerificationCodeRepository, email_service: EmailService
    ) -> None:
        self.codes = codes
        self.email_service = email_service

    async def send(self, user: User, background_tasks: BackgroundTasks) -> None:
        """Mail a new code, which kills the previous one. The send runs after the
        response: it is slow, and a mail provider being down must not fail a request
        whose work is done -- the app offers to send again."""
        code = create_email_code()
        await self.codes.replace(
            user.id,
            hash_email_verification_code(code, user.id),
            datetime.now(UTC) + timedelta(minutes=EXPIRE_MINUTES),
        )
        background_tasks.add_task(self._deliver, user.email, code)

    async def ensure_sent(self, user: User, background_tasks: BackgroundTasks) -> None:
        """Mail a code unless a usable one is already in the mailbox."""
        if not self._is_live(await self.codes.get_for_update(user.id)):
            await self.send(user, background_tasks)

    async def consume(self, user_id: str, code: str) -> None:
        """Use the code up, or raise. The caller commits."""
        stored = await self.codes.get_for_update(user_id)
        if stored is None or not self._is_live(stored):
            raise InvalidEmailVerificationError(REFUSED)
        if not hmac.compare_digest(
            stored.code_hash, hash_email_verification_code(code, user_id)
        ):
            await self.codes.count_attempt(stored)
            raise InvalidEmailVerificationError(REFUSED)
        await self.codes.delete(stored)

    @staticmethod
    def _is_live(code: EmailVerificationCode | None) -> bool:
        return (
            code is not None
            and code.attempts < MAX_ATTEMPTS
            and code.expires_at > datetime.now(UTC)
        )

    async def _deliver(self, recipient: str, code: str) -> None:
        try:
            await self.email_service.send_email_verification(recipient, code, EXPIRE_MINUTES)
        except Exception:
            logger.exception("Could not send the email verification code")
