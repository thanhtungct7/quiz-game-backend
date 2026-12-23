from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import DEFAULT_DEVELOPMENT_SECRET, SAMPLE_ADMIN_PASSWORD, Settings

STRONG_SECRET = "a-test-only-secret-of-more-than-32-characters"  # noqa: S105
LOCAL_HOSTS = ["localhost", "127.0.0.1", "10.0.2.2", "testserver", "192.168.1.8"]
TUNNEL = "something.ngrok-free.dev"


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "environment": "development",
        "google_web_client_id": "test-client",
        "secret_key": STRONG_SECRET,
        "allowed_hosts": LOCAL_HOSTS,
        "first_admin_email": None,
        "first_admin_password": None,
        "smtp_username": None,
        "smtp_password": None,
        **overrides,
    }
    return Settings(_env_file=None, **values)


def test_sample_secret_is_fine_on_a_local_server() -> None:
    config = make_settings(secret_key=DEFAULT_DEVELOPMENT_SECRET)

    assert not config.is_publicly_reachable


@pytest.mark.parametrize("host", [TUNNEL, "*", "8.8.8.8"])
def test_sample_secret_is_refused_once_a_public_host_is_allowed(host: str) -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        make_settings(secret_key=DEFAULT_DEVELOPMENT_SECRET, allowed_hosts=[*LOCAL_HOSTS, host])


def test_sample_admin_password_is_refused_on_a_public_host() -> None:
    admin = {"first_admin_email": "a@example.com", "first_admin_password": SAMPLE_ADMIN_PASSWORD}

    make_settings(**admin)
    with pytest.raises(ValidationError, match="FIRST_ADMIN_PASSWORD"):
        make_settings(**admin, allowed_hosts=[*LOCAL_HOSTS, TUNNEL])


def test_own_secret_is_accepted_on_a_public_host() -> None:
    assert make_settings(allowed_hosts=[TUNNEL]).is_publicly_reachable
