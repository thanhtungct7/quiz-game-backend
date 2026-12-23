from datetime import UTC, datetime

import pytest
from fastapi import BackgroundTasks
from pydantic import ValidationError

from app.core.exceptions import (
    AccountLinkRequiredError,
    EmailAlreadyExistsError,
    EmailNotVerifiedError,
    InvalidCredentialsError,
    InvalidEmailVerificationError,
    InvalidRefreshTokenError,
    RefreshTokenReplayError,
)
from app.core.security import hash_password, hash_refresh_token, verify_password
from app.models.auth.email_verification_code import EmailVerificationCode
from app.models.auth.refresh_token import RefreshToken
from app.models.auth.user import User
from app.schemas.auth.auth import RegisterRequest
from app.services.auth import auth_service as auth_service_module
from app.services.auth.auth_service import AuthService
from app.services.auth.email_verification_service import MAX_ATTEMPTS, EmailVerificationService


class FakeUserRepository:
    def __init__(self, user: User | None = None) -> None:
        self.user = user

    async def get_user_by_email(
        self, email: str, *, for_update: bool = False
    ) -> User | None:
        del for_update
        if self.user is not None and self.user.email == email:
            return self.user
        return None

    async def get_by_id(self, user_id: str) -> User | None:
        if self.user is not None and self.user.id == user_id:
            return self.user
        return None

    async def get_user_by_google_subject(self, subject: str) -> User | None:
        if self.user is not None and self.user.google_subject == subject:
            return self.user
        return None

    async def update(self, user: User, **fields: object) -> User:
        for name, value in fields.items():
            setattr(user, name, value)
        return user

    async def create_user(self, user: User) -> User:
        if user.id is None:
            user.id = "created-user-123"
        # The column defaults, which only a real flush fills in.
        user.is_active, user.is_admin = True, False
        self.user = user
        return user


class FakeRefreshTokenRepository:
    def __init__(self) -> None:
        self.tokens: dict[str, RefreshToken] = {}

    async def get_refresh_token_by_hash(
        self,
        token_hash: str,
        *,
        for_update: bool = False,
    ) -> RefreshToken | None:
        del for_update
        return self.tokens.get(token_hash)

    async def create(self, token: RefreshToken) -> RefreshToken:
        self.tokens[token.token_hash] = token
        return token

    async def rotate(
        self,
        current_token: RefreshToken,
        replacement_token: RefreshToken,
        revoked_at: datetime,
    ) -> RefreshToken:
        current_token.revoked_at = revoked_at
        self.tokens[replacement_token.token_hash] = replacement_token
        return replacement_token

    async def revoke(self, token: RefreshToken, revoked_at: datetime) -> None:
        token.revoked_at = revoked_at

    async def revoke_family(self, family_id: str, revoked_at: datetime) -> None:
        for token in self.tokens.values():
            if token.family_id == family_id and token.revoked_at is None:
                token.revoked_at = revoked_at

    async def revoke_all_for_user(self, user_id: str, revoked_at: datetime) -> None:
        for token in self.tokens.values():
            if token.user_id == user_id and token.revoked_at is None:
                token.revoked_at = revoked_at

    def live_tokens(self) -> list[RefreshToken]:
        return [token for token in self.tokens.values() if token.revoked_at is None]


class FakeCodeRepository:
    def __init__(self) -> None:
        self.codes: dict[str, EmailVerificationCode] = {}

    async def get_for_update(self, user_id: str) -> EmailVerificationCode | None:
        return self.codes.get(user_id)

    async def replace(self, user_id: str, code_hash: str, expires_at: datetime) -> None:
        self.codes[user_id] = EmailVerificationCode(
            user_id=user_id, code_hash=code_hash, expires_at=expires_at, attempts=0
        )

    async def count_attempt(self, code: EmailVerificationCode) -> None:
        code.attempts += 1

    async def delete(self, code: EmailVerificationCode) -> None:
        del self.codes[code.user_id]


class RecordingEmailService:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    async def send_email_verification(
        self, recipient: str, code: str, expire_minutes: int
    ) -> None:
        del expire_minutes
        self.sent.append((recipient, code))


def make_verification() -> EmailVerificationService:
    return EmailVerificationService(
        FakeCodeRepository(),  # type: ignore[arg-type]
        RecordingEmailService(),  # type: ignore[arg-type]
    )


def make_service() -> tuple[AuthService, FakeRefreshTokenRepository]:
    user = User(
        id="user-123",
        email="player@example.com",
        username="player",
        hashed_password=hash_password("strong-password"),
        is_active=True,
        email_verified_at=datetime.now(UTC),
    )
    refresh_tokens = FakeRefreshTokenRepository()
    service = AuthService(
        FakeUserRepository(user),  # type: ignore[arg-type]
        refresh_tokens,  # type: ignore[arg-type]
        make_verification(),
    )
    return service, refresh_tokens


@pytest.mark.asyncio
async def test_login_persists_hashed_refresh_token() -> None:
    service, refresh_tokens = make_service()

    response = await service.login("player@example.com", "strong-password", BackgroundTasks())

    assert response.refresh_token not in refresh_tokens.tokens
    stored = refresh_tokens.tokens[hash_refresh_token(response.refresh_token)]
    assert stored.user_id == "user-123"
    assert stored.expires_at > datetime.now(UTC)


@pytest.mark.asyncio
async def test_refresh_rotates_token_and_rejects_reuse() -> None:
    service, refresh_tokens = make_service()
    first_pair = await service.login("player@example.com", "strong-password", BackgroundTasks())
    old_token = refresh_tokens.tokens[hash_refresh_token(first_pair.refresh_token)]

    second_pair = await service.refresh(first_pair.refresh_token)

    assert second_pair.refresh_token != first_pair.refresh_token
    assert old_token.revoked_at is not None
    with pytest.raises(InvalidRefreshTokenError):
        await service.refresh(first_pair.refresh_token)


@pytest.mark.asyncio
async def test_each_login_opens_its_own_token_family() -> None:
    service, refresh_tokens = make_service()

    phone = await service.login("player@example.com", "strong-password", BackgroundTasks())
    tablet = await service.login("player@example.com", "strong-password", BackgroundTasks())

    phone_family = refresh_tokens.tokens[hash_refresh_token(phone.refresh_token)].family_id
    tablet_family = refresh_tokens.tokens[hash_refresh_token(tablet.refresh_token)].family_id
    assert phone_family is not None
    assert phone_family != tablet_family


@pytest.mark.asyncio
async def test_rotation_keeps_the_token_in_the_family_it_came_from() -> None:
    service, refresh_tokens = make_service()
    first_pair = await service.login("player@example.com", "strong-password", BackgroundTasks())
    original = refresh_tokens.tokens[hash_refresh_token(first_pair.refresh_token)]

    second_pair = await service.refresh(first_pair.refresh_token)
    rotated = refresh_tokens.tokens[hash_refresh_token(second_pair.refresh_token)]

    assert rotated.family_id == original.family_id


@pytest.mark.asyncio
async def test_replaying_a_rotated_token_revokes_the_whole_family() -> None:
    """The point of family revocation: rotation alone leaves the token minted *after*
    the stolen one spendable, which is what a thief who refreshed first would hold."""
    service, refresh_tokens = make_service()
    stolen = await service.login("player@example.com", "strong-password", BackgroundTasks())
    # The thief gets there first and trades the stolen token in for a live pair.
    thief_pair = await service.refresh(stolen.refresh_token)

    # The real client then retries with the copy it still has.
    with pytest.raises(RefreshTokenReplayError):
        await service.refresh(stolen.refresh_token)

    # Neither side keeps a session: the thief's replacement died with the family.
    assert refresh_tokens.live_tokens() == []
    with pytest.raises(InvalidRefreshTokenError):
        await service.refresh(thief_pair.refresh_token)


@pytest.mark.asyncio
async def test_a_replay_leaves_the_other_devices_signed_in() -> None:
    """Revocation stops at the family, so a theft on one device does not sign out a
    login that has nothing to do with it."""
    service, _ = make_service()
    phone = await service.login("player@example.com", "strong-password", BackgroundTasks())
    tablet = await service.login("player@example.com", "strong-password", BackgroundTasks())
    await service.refresh(phone.refresh_token)

    with pytest.raises(RefreshTokenReplayError):
        await service.refresh(phone.refresh_token)

    still_works = await service.refresh(tablet.refresh_token)
    assert still_works.access_token


@pytest.mark.asyncio
async def test_a_replay_is_still_reported_to_the_client_as_a_401() -> None:
    """The route maps `InvalidRefreshTokenError` to 401, and a replay must not be
    distinguishable from any other bad token -- that would confirm to an attacker that
    the token it holds was genuine."""
    service, _ = make_service()
    pair = await service.login("player@example.com", "strong-password", BackgroundTasks())
    await service.refresh(pair.refresh_token)

    with pytest.raises(InvalidRefreshTokenError):
        await service.refresh(pair.refresh_token)


@pytest.mark.asyncio
async def test_an_unknown_token_is_rejected_without_revoking_anything() -> None:
    """A guess at a token that was never issued must not be able to sign anybody out."""
    service, refresh_tokens = make_service()
    pair = await service.login("player@example.com", "strong-password", BackgroundTasks())

    with pytest.raises(InvalidRefreshTokenError):
        await service.refresh("never-issued-token")

    assert len(refresh_tokens.live_tokens()) == 1
    assert refresh_tokens.live_tokens()[0].token_hash == hash_refresh_token(pair.refresh_token)


@pytest.mark.asyncio
async def test_password_login_rejects_google_only_account() -> None:
    user = User(
        id="google-user-123",
        email="player@example.com",
        google_subject="google-subject-123",
        hashed_password=None,
        is_active=True,
    )
    service = AuthService(
        FakeUserRepository(user),  # type: ignore[arg-type]
        FakeRefreshTokenRepository(),  # type: ignore[arg-type]
        make_verification(),
    )

    with pytest.raises(InvalidCredentialsError):
        await service.login("player@example.com", "any-password", BackgroundTasks())


@pytest.mark.asyncio
async def test_google_login_creates_user_and_issues_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_verify(_: str) -> dict[str, object]:
        return {
            "sub": "google-subject-123",
            "email": "Player@Example.com",
            "email_verified": True,
            "name": "  A player name that is safely normalized  ",
            "picture": "https://example.com/avatar.png",
        }

    monkeypatch.setattr(auth_service_module, "verify_google_id_token", fake_verify)
    users = FakeUserRepository()
    refresh_tokens = FakeRefreshTokenRepository()
    service = AuthService(users, refresh_tokens, make_verification())  # type: ignore[arg-type]

    response = await service.login_with_google("valid-google-id-token")

    assert users.user is not None
    assert users.user.email == "player@example.com"
    assert users.user.google_subject == "google-subject-123"
    assert users.user.hashed_password is None
    assert users.user.username == "A player name that is safely normalized"
    assert users.user.avatar_url == "https://example.com/avatar.png"
    assert hash_refresh_token(response.refresh_token) in refresh_tokens.tokens


@pytest.mark.asyncio
async def test_google_login_reuses_account_by_google_subject(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_verify(_: str) -> dict[str, object]:
        return {
            "sub": "google-subject-123",
            "email": "new-email@example.com",
            "email_verified": True,
        }

    monkeypatch.setattr(auth_service_module, "verify_google_id_token", fake_verify)
    user = User(
        id="google-user-123",
        email="old-email@example.com",
        google_subject="google-subject-123",
        hashed_password=None,
        is_active=True,
    )
    refresh_tokens = FakeRefreshTokenRepository()
    service = AuthService(
        FakeUserRepository(user),  # type: ignore[arg-type]
        refresh_tokens,  # type: ignore[arg-type]
        make_verification(),
    )

    await service.login_with_google("valid-google-id-token")

    assert len(refresh_tokens.tokens) == 1
    assert user.email == "old-email@example.com"


@pytest.mark.asyncio
async def test_google_login_does_not_auto_link_a_verified_email(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_verify(_: str) -> dict[str, object]:
        return {
            "sub": "different-google-subject",
            "email": "player@example.com",
            "email_verified": True,
        }

    monkeypatch.setattr(auth_service_module, "verify_google_id_token", fake_verify)
    existing_user = User(
        id="local-user-123",
        email="player@example.com",
        hashed_password=hash_password("strong-password"),
        is_active=True,
        email_verified_at=datetime.now(UTC),
    )
    service = AuthService(
        FakeUserRepository(existing_user),  # type: ignore[arg-type]
        FakeRefreshTokenRepository(),  # type: ignore[arg-type]
        make_verification(),
    )

    with pytest.raises(AccountLinkRequiredError):
        await service.login_with_google("valid-google-id-token")


@pytest.mark.asyncio
async def test_google_login_claims_an_address_a_stranger_registered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The squatter's password and sessions must die with the claim."""

    async def fake_verify(_: str) -> dict[str, object]:
        return {"sub": "owner-subject", "email": "player@example.com", "email_verified": True}

    monkeypatch.setattr(auth_service_module, "verify_google_id_token", fake_verify)
    service, refresh_tokens = make_service()
    # A session from before verification was required, since signing in now needs it.
    squatter = await service.login("player@example.com", "strong-password", BackgroundTasks())
    service.users.user.email_verified_at = None  # type: ignore[attr-defined]

    owner = await service.login_with_google("valid-google-id-token")

    with pytest.raises(InvalidCredentialsError):
        await service.login("player@example.com", "strong-password", BackgroundTasks())
    with pytest.raises(InvalidRefreshTokenError):
        await service.refresh(squatter.refresh_token)
    live = refresh_tokens.live_tokens()
    assert [token.token_hash for token in live] == [hash_refresh_token(owner.refresh_token)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [{"is_admin": True}, {"is_active": False}, {"google_subject": "another-subject"}],
    ids=["admin", "inactive", "other-google-account"],
)
async def test_google_login_never_claims_a_protected_account(
    monkeypatch: pytest.MonkeyPatch, overrides: dict[str, object]
) -> None:
    async def fake_verify(_: str) -> dict[str, object]:
        return {"sub": "owner-subject", "email": "player@example.com", "email_verified": True}

    monkeypatch.setattr(auth_service_module, "verify_google_id_token", fake_verify)
    fields: dict[str, object] = {
        "id": "local-user-123",
        "email": "player@example.com",
        "hashed_password": "kept",
        "is_active": True,
        **overrides,
    }
    user = User(**fields)
    service = AuthService(
        FakeUserRepository(user),  # type: ignore[arg-type]
        FakeRefreshTokenRepository(),  # type: ignore[arg-type]
        make_verification(),
    )

    with pytest.raises(AccountLinkRequiredError):
        await service.login_with_google("valid-google-id-token")
    assert user.hashed_password == "kept"  # noqa: S105


@pytest.mark.asyncio
async def test_login_does_password_work_for_an_unknown_email(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Otherwise the quick answer says the address has no account."""
    checked: list[str] = []
    monkeypatch.setattr(auth_service_module, "burn_password_check", checked.append)
    service, _ = make_service()

    with pytest.raises(InvalidCredentialsError):
        await service.login("nobody@example.com", "guess", BackgroundTasks())

    assert checked == ["guess"]


def test_register_request_normalizes_fields() -> None:
    payload = RegisterRequest(
        email="Player@Example.com",
        password="strong-password",  # noqa: S106
        username="  player  ",
    )

    assert payload.email == "player@example.com"
    assert payload.username == "player"


def test_register_request_rejects_short_password() -> None:
    with pytest.raises(ValidationError):
        RegisterRequest(email="player@example.com", password="short")  # noqa: S106


# --- proving the address ----------------------------------------------------

EMAIL = "new@example.com"
PASSWORD = "strong-password"  # noqa: S105


class Signup:
    """A service with no accounts, and the mailbox its codes land in."""

    def __init__(self) -> None:
        self.users = FakeUserRepository()
        self.refresh_tokens = FakeRefreshTokenRepository()
        self.verification = make_verification()
        self.service = AuthService(
            self.users,  # type: ignore[arg-type]
            self.refresh_tokens,  # type: ignore[arg-type]
            self.verification,
        )

    async def register(self, password: str = PASSWORD) -> str:
        tasks = BackgroundTasks()
        await self.service.register(EMAIL, password, "new", tasks)
        await tasks()
        return self.mailed[-1][1]

    @property
    def mailed(self) -> list[tuple[str, str]]:
        return self.verification.email_service.sent  # type: ignore[attr-defined, no-any-return]


def other_than(code: str) -> str:
    return "000000" if code != "000000" else "111111"


async def test_registering_mails_a_code_that_signs_in_once() -> None:
    signup = Signup()
    code = await signup.register()

    assert [recipient for recipient, _ in signup.mailed] == [EMAIL]
    assert signup.users.user is not None and signup.users.user.email_verified_at is None
    assert not signup.refresh_tokens.tokens

    pair = await signup.service.verify_email(EMAIL, PASSWORD, code)

    assert signup.users.user.email_verified_at is not None
    assert hash_refresh_token(pair.refresh_token) in signup.refresh_tokens.tokens
    with pytest.raises(InvalidEmailVerificationError):
        await signup.service.verify_email(EMAIL, PASSWORD, code)
    await signup.service.login(EMAIL, PASSWORD, BackgroundTasks())


async def test_an_unverified_account_cannot_sign_in_and_reuses_the_live_code() -> None:
    signup = Signup()
    await signup.register()
    tasks = BackgroundTasks()

    with pytest.raises(EmailNotVerifiedError):
        await signup.service.login(EMAIL, PASSWORD, tasks)
    assert not tasks.tasks

    signup.verification.codes.codes.clear()  # type: ignore[attr-defined]
    with pytest.raises(EmailNotVerifiedError):
        await signup.service.login(EMAIL, PASSWORD, tasks)
    assert len(tasks.tasks) == 1


async def test_a_wrong_password_does_not_reveal_that_the_account_is_unverified() -> None:
    signup = Signup()
    await signup.register()

    with pytest.raises(InvalidCredentialsError):
        await signup.service.login(EMAIL, "wrong-password", BackgroundTasks())


async def test_wrong_codes_burn_the_code() -> None:
    signup = Signup()
    code = await signup.register()

    for _ in range(MAX_ATTEMPTS):
        with pytest.raises(InvalidEmailVerificationError):
            await signup.service.verify_email(EMAIL, PASSWORD, other_than(code))
    with pytest.raises(InvalidEmailVerificationError):
        await signup.service.verify_email(EMAIL, PASSWORD, code)


async def test_an_expired_code_is_refused() -> None:
    signup = Signup()
    code = await signup.register()
    for stored in signup.verification.codes.codes.values():  # type: ignore[attr-defined]
        stored.expires_at = datetime.now(UTC)

    with pytest.raises(InvalidEmailVerificationError):
        await signup.service.verify_email(EMAIL, PASSWORD, code)


async def test_the_owner_cannot_activate_a_strangers_password() -> None:
    """A stranger registers over the owner before they type the code in. The code in
    the owner's mailbox must not open the account under the stranger's password."""
    signup = Signup()
    await signup.register(PASSWORD)
    code = await signup.register("strangers-password")

    with pytest.raises(InvalidEmailVerificationError):
        await signup.service.verify_email(EMAIL, PASSWORD, code)
    assert signup.users.user is not None and signup.users.user.email_verified_at is None

    code = await signup.register(PASSWORD)
    await signup.service.verify_email(EMAIL, PASSWORD, code)
    assert verify_password(PASSWORD, signup.users.user.hashed_password or "")


async def test_a_verified_address_cannot_be_registered_again() -> None:
    signup = Signup()
    await signup.service.verify_email(EMAIL, PASSWORD, await signup.register())

    with pytest.raises(EmailAlreadyExistsError):
        await signup.register("strangers-password")
    assert signup.users.user is not None
    assert verify_password(PASSWORD, signup.users.user.hashed_password or "")


async def test_an_old_session_of_an_unverified_account_cannot_be_refreshed() -> None:
    service, _ = make_service()
    pair = await service.login("player@example.com", "strong-password", BackgroundTasks())
    service.users.user.email_verified_at = None  # type: ignore[attr-defined]

    with pytest.raises(InvalidRefreshTokenError):
        await service.refresh(pair.refresh_token)


async def test_resending_is_silent_when_there_is_nothing_to_verify() -> None:
    service, _ = make_service()
    tasks = BackgroundTasks()

    await service.resend_verification("nobody@example.com", tasks)
    await service.resend_verification("player@example.com", tasks)

    assert not tasks.tasks
