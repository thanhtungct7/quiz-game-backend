from typing import NoReturn

import httpx
import pytest
from fastapi import BackgroundTasks, HTTPException, status
from pydantic import ValidationError

from app.api.dependencies import get_auth_service
from app.api.routes.auth.auth import forgot_password, google_login, reset_password
from app.core.exceptions import (
    AccountLinkRequiredError,
    EmailNotVerifiedError,
    GoogleAuthUnavailableError,
    InactiveUserError,
    InvalidGoogleTokenError,
    InvalidPasswordResetTokenError,
)
from app.main import app
from app.schemas.auth.auth import (
    ForgotPasswordRequest,
    GoogleLoginRequest,
    ResetPasswordRequest,
)


class FailingGoogleAuthService:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def login_with_google(self, _: str) -> NoReturn:
        raise self.error


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (InvalidGoogleTokenError(), status.HTTP_401_UNAUTHORIZED),
        (InactiveUserError(), status.HTTP_401_UNAUTHORIZED),
        (AccountLinkRequiredError(), status.HTTP_409_CONFLICT),
        (GoogleAuthUnavailableError(), status.HTTP_503_SERVICE_UNAVAILABLE),
    ],
)
async def test_google_login_maps_domain_errors_to_http_statuses(
    error: Exception,
    expected_status: int,
) -> None:
    payload = GoogleLoginRequest(id_token="x" * 32)
    service = FailingGoogleAuthService(error)

    with pytest.raises(HTTPException) as raised:
        await google_login(payload, service)  # type: ignore[arg-type]

    assert raised.value.status_code == expected_status


class RecordingPasswordResetService:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.resets: list[tuple[str, str, str]] = []
        self.requested: list[tuple[str, object]] = []

    async def request_password_reset(
        self, email: str, background_tasks: object | None = None
    ) -> None:
        self.requested.append((email, background_tasks))

    async def reset_password(self, email: str, code: str, new_password: str) -> None:
        self.resets.append((email, code, new_password))
        if self.error is not None:
            raise self.error


@pytest.mark.asyncio
async def test_forgot_password_hands_the_send_to_background_tasks() -> None:
    """The SMTP roundtrip must not run inside the request: it is slow, and a
    failure would only ever surface for addresses that do have an account."""
    service = RecordingPasswordResetService()
    background_tasks = BackgroundTasks()

    response = await forgot_password(
        ForgotPasswordRequest(email="Player@Example.com"),
        background_tasks,
        service,  # type: ignore[arg-type]
    )

    assert service.requested == [("player@example.com", background_tasks)]
    assert "if the email exists" in response["message"].lower()


@pytest.mark.asyncio
async def test_reset_password_returns_no_content_on_success() -> None:
    service = RecordingPasswordResetService()
    response = await reset_password(
        ResetPasswordRequest(
            email="player@example.com", code="012345", new_password="brand-new-password"  # noqa: S106
        ),
        service,  # type: ignore[arg-type]
    )

    assert service.resets == [("player@example.com", "012345", "brand-new-password")]
    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert response.body == b""


@pytest.mark.asyncio
async def test_reset_password_maps_an_invalid_code_to_400() -> None:
    service = RecordingPasswordResetService(
        InvalidPasswordResetTokenError("Invalid or expired password reset token")
    )

    with pytest.raises(HTTPException) as raised:
        await reset_password(
            ResetPasswordRequest(
                email="player@example.com", code="012345", new_password="brand-new-password"  # noqa: S106
            ),
            service,  # type: ignore[arg-type]
        )

    assert raised.value.status_code == status.HTTP_400_BAD_REQUEST
    assert raised.value.detail == "Invalid or expired password reset token"


@pytest.mark.parametrize("code", ["12345", "1234567", "12a456"])
def test_reset_password_rejects_codes_other_than_six_digits(code: str) -> None:
    with pytest.raises(ValidationError, match="code"):
        ResetPasswordRequest(
            email="player@example.com", code=code, new_password="brand-new-password"  # noqa: S106
        )


class UnverifiedAuthService:
    def __init__(self) -> None:
        self.mailed = False

    async def login(
        self, *, email: str, password: str, background_tasks: BackgroundTasks
    ) -> NoReturn:
        background_tasks.add_task(self._mail)
        raise EmailNotVerifiedError("Email is not verified")

    async def _mail(self) -> None:
        self.mailed = True


async def test_signing_in_unverified_answers_403_and_still_mails_the_code() -> None:
    """An `HTTPException` would drop the background task, and with it the mail."""
    service = UnverifiedAuthService()
    app.dependency_overrides[get_auth_service] = lambda: service
    try:
        transport = httpx.ASGITransport(app=app, client=("203.0.113.77", 5000))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post(
                "/api/v1/auth/login", json={"email": "u@example.com", "password": "secret-pass"}
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403
    assert response.json() == {"detail": "Email is not verified"}
    assert service.mailed
