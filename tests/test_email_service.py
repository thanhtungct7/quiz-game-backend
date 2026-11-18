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


def make_service(reset_url: str) -> CapturingSmtpEmailService:
    return CapturingSmtpEmailService(
        Settings(
            google_web_client_id="test-client-id",
            password_reset_url=reset_url,  # type: ignore[arg-type]
        )
    )


@pytest.mark.asyncio
async def test_the_reset_link_matches_the_scheme_the_android_app_registers() -> None:
    """The manifest filters on scheme `quizgame` + host `reset-password`; a link
    shaped any other way opens a browser instead of the app."""
    service = make_service("quizgame://reset-password")

    await service.send_password_reset(recipient="player@example.com", reset_token="abc123")  # noqa: S106

    body = service.messages[0].get_body(preferencelist=("plain",))
    assert body is not None
    assert "quizgame://reset-password?token=abc123" in body.get_content()


@pytest.mark.asyncio
async def test_a_reset_url_that_already_has_a_query_keeps_it() -> None:
    service = make_service("https://example.com/reset?lang=vi")

    await service.send_password_reset(recipient="player@example.com", reset_token="abc123")  # noqa: S106

    body = service.messages[0].get_body(preferencelist=("plain",))
    assert body is not None
    assert "https://example.com/reset?lang=vi&token=abc123" in body.get_content()


@pytest.mark.asyncio
async def test_a_token_with_url_unsafe_characters_is_escaped() -> None:
    service = make_service("quizgame://reset-password")

    await service.send_password_reset(recipient="player@example.com", reset_token="a+b/c=")  # noqa: S106

    body = service.messages[0].get_body(preferencelist=("plain",))
    assert body is not None
    assert "token=a%2Bb%2Fc%3D" in body.get_content()


@pytest.mark.asyncio
async def test_the_email_carries_the_bare_code_as_well_as_the_link() -> None:
    """On a desktop the link is useless -- it opens the app, and the app is on the phone -- so the
    reader pastes something. Without the code on its own line the obvious thing to paste is the
    whole `quizgame://...` line, which the server hashes as given and rejects as an unknown code,
    with the same wording it uses for one that has expired."""
    service = make_service("quizgame://reset-password")
    code = "mg0BFfh3O_JhILXgLxpChww7IHOi4mmlwjJqt01UhrA"

    await service.send_password_reset(recipient="player@example.com", reset_token=code)

    plain = service.messages[0].get_body(preferencelist=("plain",))
    assert plain is not None
    text = plain.get_content()
    assert f"?token={code}" in text
    # On a line of its own, not only inside the URL.
    assert code in text.splitlines()

    rich = service.messages[0].get_body(preferencelist=("html",))
    assert rich is not None
    assert code in rich.get_content()


@pytest.mark.asyncio
async def test_the_email_says_that_a_new_code_kills_this_one() -> None:
    """`replace_active_token` revokes the previous code the moment another is asked for, and that
    is invisible from the app: the screen it had already opened goes on submitting the dead one."""
    service = make_service("quizgame://reset-password")

    await service.send_password_reset(recipient="player@example.com", reset_token="abc123")  # noqa: S106

    plain = service.messages[0].get_body(preferencelist=("plain",))
    assert plain is not None
    assert "hết hiệu lực" in plain.get_content()


@pytest.mark.asyncio
async def test_the_code_comes_before_the_link_in_the_email() -> None:
    """Gmail permits only http, https, mailto and ftp in an href and drops the rest, so the
    `quizgame://` anchor reaches the reader as plain text -- on the phone too. An email that
    opened with "bấm vào liên kết này" was therefore instructing a tap that cannot happen, and
    the one thing that does work, the code, sat underneath it."""
    service = make_service("quizgame://reset-password")
    code = "mg0BFfh3O_JhILXgLxpChww7IHOi4mmlwjJqt01UhrA"

    await service.send_password_reset(recipient="player@example.com", reset_token=code)

    plain = service.messages[0].get_body(preferencelist=("plain",))
    assert plain is not None
    text = plain.get_content()
    lines = text.splitlines()
    assert lines.index(code) < lines.index(f"quizgame://reset-password?token={code}")
