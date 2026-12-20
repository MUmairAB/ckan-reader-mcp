"""Shared fixtures: keep the suite offline and choose the async backend."""

import asyncio
import ipaddress
import socket
from collections.abc import Iterator
from typing import Any

import pytest

LOCAL_NAMES = frozenset({"localhost"})


class NetworkBlockedError(BaseException):
    """A test tried to reach something other than this machine.

    Derives from BaseException so that code under test cannot swallow it with
    `except Exception` or retry it as if it were a connection failure.
    """


def is_local_host(host: object) -> bool:
    """Say whether a host name or address refers to this machine."""
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if not isinstance(host, str):
        return False
    if host.lower() in LOCAL_NAMES:
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


def refuse_remote(host: object) -> None:
    """Raise if `host` is not this machine."""
    if not is_local_host(host):
        raise NetworkBlockedError(f"the test suite is offline; blocked a request to {host!r}")


@pytest.fixture(scope="session", autouse=True)
def block_network() -> Iterator[None]:
    """Fail any attempt to resolve or connect to a non-loopback address.

    Sockets are guarded at three levels because event loops differ: plain
    `socket.connect`, name resolution, and the event loop's own connection
    calls (the Windows proactor loop connects without calling `socket.connect`).
    """
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo
    real_create_connection = asyncio.BaseEventLoop.create_connection
    real_sock_connect = asyncio.BaseEventLoop.sock_connect

    def check_address(sock: socket.socket, address: Any) -> None:
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            refuse_remote(address[0])

    def guarded_connect(sock: socket.socket, address: Any) -> Any:
        check_address(sock, address)
        return real_connect(sock, address)

    def guarded_connect_ex(sock: socket.socket, address: Any) -> Any:
        check_address(sock, address)
        return real_connect_ex(sock, address)

    def guarded_getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        refuse_remote(host)
        return real_getaddrinfo(host, *args, **kwargs)

    async def guarded_create_connection(
        loop: Any, protocol_factory: Any, host: Any = None, port: Any = None, **kwargs: Any
    ) -> Any:
        refuse_remote(host)
        return await real_create_connection(loop, protocol_factory, host, port, **kwargs)

    async def guarded_sock_connect(loop: Any, sock: socket.socket, address: Any) -> Any:
        check_address(sock, address)
        return await real_sock_connect(loop, sock, address)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket.socket, "connect", guarded_connect)
        patch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
        patch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)
        patch.setattr(asyncio.BaseEventLoop, "create_connection", guarded_create_connection)
        patch.setattr(asyncio.BaseEventLoop, "sock_connect", guarded_sock_connect)
        yield


@pytest.fixture
def anyio_backend() -> str:
    """Run async tests on asyncio, the loop the server itself uses."""
    return "asyncio"
