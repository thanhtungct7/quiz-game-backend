from datetime import UTC, datetime, timedelta
from typing import NoReturn
from uuid import uuid4

from fastapi import BackgroundTasks

from app.core.config import settings
from app.core.exceptions import (
    AccountLinkRequiredError,
    EmailAlreadyExistsError,
    EmailNotVerifiedError,
    InactiveUserError,
    InvalidCredentialsError,
    InvalidEmailVerificationError,
    InvalidRefreshTokenError,
    RefreshTokenReplayError,
)
from app.core.security import (
    burn_password_check,
    create_access_token,
    create_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.models.auth.refresh_token import RefreshToken
from app.models.auth.user import User
from app.repository.auth.refresh_token_repository import RefreshTokenRepository
from app.repository.auth.user_repository import UserRepository
from app.schemas.auth.auth import TokenResponse
from app.services.auth.email_verification_service import REFUSED, EmailVerificationService
from app.services.auth.google_auth_service import verify_google_id_token


class AuthService:
    def __init__(
        self,
        users: UserRepository,
        refresh_tokens: RefreshTokenRepository,
        verification: EmailVerificationService,
    ) -> None:
        self.users = users
        self.refresh_tokens = refresh_tokens
        self.verification = verification

    async def register(
        self,
        email: str,
        password: str,
        username: str | None,
        background_tasks: BackgroundTasks,
    ) -> None:
        """Open a password account and mail the code that proves the address.

        It cannot sign in until `verify_email`. Registering again over an account
        still unproven replaces its password: a mistyped password or a lost mail
        must not lock the address, and neither may a stranger who got there first.
        """
        hashed_password = hash_password(password)
        user = await self.users.get_user_by_email(email, for_update=True)
        if user is None:
            user = await self.users.create_user(
                User(email=email, hashed_password=hashed_password, username=username)
            )
        elif self._is_unclaimed(user):
            await self.users.update(user, hashed_password=hashed_password, username=username)
        else:
            raise EmailAlreadyExistsError("Email is already registered")
        await self.verification.send(user, background_tasks)

    async def resend_verification(self, email: str, background_tasks: BackgroundTasks) -> None:
        """Silent when there is nothing to verify, so it tells a caller nothing."""
        user = await self.users.get_user_by_email(email)
        if user is not None and user.hashed_password is not None and self._is_unclaimed(user):
            await self.verification.send(user, background_tasks)

    async def verify_email(self, email: str, password: str, code: str) -> TokenResponse:
        """Prove the address with the mailed code, and sign in.

        The password is asked for too. A stranger can register over an unproven
        account, and the code then lands with the address's real owner; without the
        password, typing it in would activate the account under the stranger's
        password. The row stays locked so that it cannot be swapped halfway.
        """
        user = await self.users.get_user_by_email(email, for_update=True)
        if user is None or user.hashed_password is None:
            burn_password_check(password)
            raise InvalidEmailVerificationError(REFUSED)
        if not verify_password(password, user.hashed_password) or not self._is_unclaimed(user):
            raise InvalidEmailVerificationError(REFUSED)

        await self.verification.consume(user.id, code)
        now = datetime.now(UTC)
        await self.refresh_tokens.revoke_all_for_user(user.id, revoked_at=now)
        user = await self.users.update(user, email_verified_at=now)
        return await self._issue_token_pair(user)

    async def login(
        self, email: str, password: str, background_tasks: BackgroundTasks
    ) -> TokenResponse:
        """Verify credentials and issue a fresh access/refresh token pair.

        A missing user and a wrong password raise the same error, so a
        login attempt can't be used to enumerate registered emails. A user
        with no password (Google-only account) also fails here, on purpose.
        """
        user = await self.users.get_user_by_email(email)
        if user is None or user.hashed_password is None:
            burn_password_check(password)
            raise InvalidCredentialsError("Invalid email or password")
        if not verify_password(password, user.hashed_password):
            raise InvalidCredentialsError("Invalid email or password")

        if not user.is_active:
            raise InactiveUserError("Invalid email or password")

        if user.email_verified_at is None:
            await self.verification.ensure_sent(user, background_tasks)
            raise EmailNotVerifiedError("Email is not verified")

        return await self._issue_token_pair(user)

    async def refresh(self, raw_refresh_token: str) -> TokenResponse:
        """Exchange a still-valid refresh token for a new pair, rotating the
        old one out (`for_update` locks the row so a token can't be replayed
        by two concurrent refresh calls to mint two live pairs).

        A token that was *already* rotated out takes the other path, through
        `_handle_replay`, which does not return.
        """
        now = datetime.now(UTC)
        stored_token = await self.refresh_tokens.get_refresh_token_by_hash(
            hash_refresh_token(raw_refresh_token),
            for_update=True,
        )
        if stored_token is None or stored_token.expires_at <= now:
            raise InvalidRefreshTokenError("Invalid or expired refresh token")

        if stored_token.revoked_at is not None:
            await self._handle_replay(stored_token, now)

        user = await self.users.get_by_id(stored_token.user_id)
        if user is None or not user.is_active or user.email_verified_at is None:
            raise InvalidRefreshTokenError("Invalid or expired refresh token")

        return await self._issue_token_pair(user, rotated_from=stored_token)

    async def _handle_replay(self, replayed: RefreshToken, now: datetime) -> NoReturn:
        """Answer a refresh token that has already been rotated out.

        Two things produce one, and from here they are indistinguishable: a stolen copy
        being redeemed, or the real client never receiving the response to its own
        refresh and retrying with the token it still has. So the hostile reading is the
        one to act on, and the answer OAuth 2.1 gives is to revoke the whole family --
        every token descended from that login.

        What that buys: a stolen refresh token can no longer be traded for a live
        session, and since the thief's own replacement dies with the family too,
        neither side keeps one. The theft surfaces as a single forced re-login instead
        of an attacker riding along beside the user for the token's full 30 days.

        What it costs: that lost-response retry signs the user out once. Taken
        deliberately -- rotation alone already rejects the replayed token, but it
        leaves every token minted after it spendable, which is exactly what a thief
        who refreshed first would be holding.
        """
        await self.refresh_tokens.revoke_family(replayed.family_id, now)
        raise RefreshTokenReplayError("Refresh token has already been used")

    async def logout(self, raw_refresh_token: str) -> None:
        """Revoke one refresh token; a token that's unknown or already
        revoked is treated as a no-op rather than an error."""
        stored_token = await self.refresh_tokens.get_refresh_token_by_hash(
            hash_refresh_token(raw_refresh_token)
        )
        if stored_token is not None and stored_token.revoked_at is None:
            await self.refresh_tokens.revoke(stored_token, datetime.now(UTC))

    async def _issue_token_pair(
        self,
        user: User,
        rotated_from: RefreshToken | None = None,
    ) -> TokenResponse:
        """Mint a new access token and a new stored refresh token.

        `rotated_from` distinguishes a fresh login (plain create) from a
        refresh call (atomically revoke the old row while creating the new
        one), so a stolen refresh token can't be reused after rotation.
        """
        now = datetime.now(UTC)
        access_token = create_access_token(user.id)
        raw_refresh_token = create_refresh_token()
        stored_refresh_token = RefreshToken(
            user_id=user.id,
            token_hash=hash_refresh_token(raw_refresh_token),
            expires_at=now + timedelta(days=settings.refresh_token_expire_days),
            # A fresh login opens a new family; a rotation stays in the one it came
            # from, so one login's whole chain of tokens revokes together.
            family_id=rotated_from.family_id if rotated_from is not None else str(uuid4()),
        )

        if rotated_from is None:
            await self.refresh_tokens.create(stored_refresh_token)
        else:
            await self.refresh_tokens.rotate(rotated_from, stored_refresh_token, now)

        return TokenResponse(
            access_token=access_token,
            refresh_token=raw_refresh_token,
            expires_in=settings.access_token_expire_minutes * 60,
        )

    async def login_with_google(self, raw_id_token: str) -> TokenResponse:
        """Verify a Google ID token, then sign in the matching account or
        auto-provision one on first login.

        An email already registered through the password flow is only taken
        over when nobody ever proved it was theirs — see `_claim_unverified`.
        A verified one is never silently linked.
        """
        claims = await verify_google_id_token(raw_id_token)

        google_subject = claims["sub"]
        email = claims["email"].strip().lower()

        user = await self.users.get_user_by_google_subject(google_subject)

        if user is None:
            email_owner = await self.users.get_user_by_email(email)

            if email_owner is not None:
                claimed = await self._claim_unverified(email_owner, google_subject)
                return await self._issue_token_pair(claimed)

            raw_name = claims.get("name")
            username = raw_name.strip()[:50] if isinstance(raw_name, str) else None
            if not username:
                username = None

            raw_picture = claims.get("picture")
            avatar_url = (
                raw_picture
                if isinstance(raw_picture, str)
                and raw_picture.startswith("https://")
                and len(raw_picture) <= 255
                else None
            )

            user = User(
                email=email,
                google_subject=google_subject,
                username=username,
                avatar_url=avatar_url,
                is_active=True,
                email_verified_at=datetime.now(UTC),
            )
            try:
                user = await self.users.create_user(user)
            except EmailAlreadyExistsError as exc:
                # A concurrent request may have created the same Google account
                # after the lookups above. Re-read by Google's stable subject.
                user = await self.users.get_user_by_google_subject(google_subject)
                if user is None:
                    raise AccountLinkRequiredError(
                        "Email is already registered with a different login method."
                    ) from exc

        if not user.is_active:
            raise InactiveUserError("Account is inactive")

        return await self._issue_token_pair(user)

    @staticmethod
    def _is_unclaimed(user: User) -> bool:
        """Whether nobody has proved the address is theirs, and it is safe to let the
        next person try."""
        return (
            user.email_verified_at is None
            and user.google_subject is None
            and not user.is_admin
            and user.is_active
        )

    async def _claim_unverified(self, owner: User, google_subject: str) -> User:
        """Hand a password account to the person Google says owns its address.

        An unverified password account may have been opened by a stranger to squat on
        the address. Google has checked it, so
        that person wins -- and the password and every session go, or the squatter
        would keep a way in.

        Refused for a verified account, one tied to another Google account, an
        inactive one, and an admin: admin rights must never arrive by sign-in.
        """
        if not self._is_unclaimed(owner):
            raise AccountLinkRequiredError(
                "Email is already registered with a different login method."
            )
        now = datetime.now(UTC)
        # Uncommitted until `update`, so both land together.
        await self.refresh_tokens.revoke_all_for_user(owner.id, revoked_at=now)
        return await self.users.update(
            owner, google_subject=google_subject, hashed_password=None, email_verified_at=now
        )
