"""The suite must not be able to leave this machine."""

import asyncio
import socket

import httpx2
import pytest

from tests.conftest import NetworkBlockedError

# 192.0.2.0/24 is reserved for documentation and never routed, so even a guard
# failure here could not reach a real host.
UNROUTABLE_ADDRESS = "192.0.2.1"


def test_socket_connection_to_remote_address_is_blocked() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
        with pytest.raises(NetworkBlockedError):
            client.connect((UNROUTABLE_ADDRESS, 80))
        with pytest.raises(NetworkBlockedError):
            client.connect_ex((UNROUTABLE_ADDRESS, 80))


def test_name_resolution_of_remote_host_is_blocked() -> None:
    with pytest.raises(NetworkBlockedError):
        socket.getaddrinfo("portal.example", 443)


@pytest.mark.anyio
async def test_event_loop_connection_to_remote_address_is_blocked() -> None:
    with pytest.raises(NetworkBlockedError):
        await asyncio.open_connection(UNROUTABLE_ADDRESS, 80)


@pytest.mark.anyio
async def test_http_client_request_to_remote_host_is_blocked() -> None:
    async with httpx2.AsyncClient() as client:
        with pytest.raises(BaseException) as raised:  # noqa: PT011 - may arrive inside a group
            await client.get("https://portal.example/api/3/action/status_show")
    assert _contains_block(raised.value)


def test_loopback_connection_is_allowed() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            client.connect(listener.getsockname())


def _contains_block(error: BaseException) -> bool:
    """Find the guard's error directly, as a cause, or inside an exception group."""
    if isinstance(error, NetworkBlockedError):
        return True
    nested: list[BaseException] = list(getattr(error, "exceptions", ()))
    nested += [e for e in (error.__cause__, error.__context__) if e is not None]
    return any(_contains_block(inner) for inner in nested)
