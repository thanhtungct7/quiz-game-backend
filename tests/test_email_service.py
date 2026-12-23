from email.message import EmailMessage

import pytest

from app.core.config import Settings
from app.services.auth.email_service import SmtpEmailService


class CapturingSmtpEmailService(SmtpEmailService):
    """Builds the message the way production does, but keeps it instead of
    handing it to smtplib."""

    def __init__(self, config: Settings) -> None:
        super().__init__(config)
        self.messages: list[EmailMessage] = []

    def _send_sync(self, message: EmailMessage) -> None:
        self.messages.append(message)


@pytest.mark.asyncio
@pytest.mark.parametrize("mime_type", ["plain", "html"])
async def test_reset_email_shows_six_digit_code_and_expiry(mime_type: str) -> None:
    service = CapturingSmtpEmailService(
        Settings(google_web_client_id="test-client-id", password_reset_expire_minutes=17)
    )
    recipient = "player@example.com"
    code = "012345"

    await service.send_password_reset(recipient=recipient, reset_token=code)

    assert len(service.messages) == 1
    message = service.messages[0]
    assert message["To"] == recipient
    body = message.get_body(preferencelist=(mime_type,))
    assert body is not None
    text = body.get_content()
    assert code in [line.strip() for line in text.splitlines()]
    assert "17 phút" in text
    assert "token=" not in text


@pytest.mark.asyncio
@pytest.mark.parametrize("mime_type", ["plain", "html"])
async def test_verification_email_shows_the_code_and_expiry(mime_type: str) -> None:
    service = CapturingSmtpEmailService(Settings(google_web_client_id="test-client-id"))

    await service.send_email_verification("player@example.com", "012345", 15)

    message = service.messages[0]
    assert message["To"] == "player@example.com"
    body = message.get_body(preferencelist=(mime_type,))
    assert body is not None
    text = body.get_content()
    assert "012345" in [line.strip() for line in text.splitlines()]
    assert "15 phút" in text
