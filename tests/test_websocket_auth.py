from types import TracebackType

import pytest
from fastapi import WebSocketException
from starlette.websockets import WebSocket

from app.api import dependencies
from app.api.dependencies import get_current_user_ws
from app.core.security import create_access_token
from app.models.auth.user import User


class FakeSession:
    async def __aenter__(self) -> "FakeSession":
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        return None

    async def scalar(self, statement: object) -> User:
        del statement
        return User(id="user-123", email="player@example.com", is_active=True)


def _socket(*, query: str = "", authorization: str | None = None) -> WebSocket:
    headers = [(b"authorization", authorization.encode())] if authorization else []
    scope = {"type": "websocket", "query_string": query.encode(), "headers": headers}

    async def unused(*_: object) -> None:
        raise AssertionError("authentication must not touch the socket")

    return WebSocket(scope, unused, unused)  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def _known_user(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dependencies, "AsyncSessionFactory", FakeSession)


async def test_a_bearer_header_signs_the_socket_in() -> None:
    token = create_access_token("user-123")

    user = await get_current_user_ws(_socket(authorization=f"Bearer {token}"))

    assert user.id == "user-123"


async def test_a_token_in_the_url_is_not_accepted() -> None:
    token = create_access_token("user-123")

    with pytest.raises(WebSocketException):
        await get_current_user_ws(_socket(query=f"token={token}"))


@pytest.mark.parametrize("header", ["Bearer", "Bearer ", "Basic abc", "Bearer not-a-jwt"])
async def test_a_bad_header_is_refused(header: str) -> None:
    with pytest.raises(WebSocketException):
        await get_current_user_ws(_socket(authorization=header))
