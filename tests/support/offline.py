"""Keep the test suite, and the Python processes it starts, on this machine.

`install()` replaces the ordinary ways Python code looks up a name, opens a
connection or sends a datagram with versions that refuse anything but
loopback. It also refuses to start a child process that would run without the
same guard, so a server started by a test is covered too.

This is a tripwire for mistakes in tests and in the code under test, not a
sandbox: code that reaches the operating system some other way, such as a C
extension, is not stopped.
"""

import asyncio
import functools
import ipaddress
import os
import socket
import subprocess
import sys
from asyncio import proactor_events, selector_events
from collections.abc import Callable
from pathlib import Path
from typing import Any

LOCAL_NAMES = frozenset({"localhost"})
LAUNCHER_MODULE = "tests.support.run_offline"
# The launcher is found by module name, so a child process has to start here.
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]

_installed = False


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


def child_command(module: str, *arguments: str) -> list[str]:
    """Return the command that runs `module` as a script under the guard.

    Start it with `REPOSITORY_ROOT` as the working directory.
    """
    return [sys.executable, "-m", LAUNCHER_MODULE, module, *arguments]


def is_installed() -> bool:
    """Say whether this process is guarded."""
    return _installed


def install() -> None:
    """Guard this process for the rest of its life. Calling it again does nothing."""
    global _installed
    if _installed:
        return
    _installed = True

    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr"):
        _guard(socket, name, _check_host)
    _guard(socket, "getnameinfo", _check_name_lookup)

    _guard(socket.socket, "connect", _check_socket_address)
    _guard(socket.socket, "connect_ex", _check_socket_address)
    _guard(socket.socket, "sendto", _check_socket_address)
    if hasattr(socket.socket, "sendmsg"):
        _guard(socket.socket, "sendmsg", _check_message_address)

    # Each event loop family connects in its own way: the selector loops end
    # in `socket.connect`, the Windows proactor loop does not.
    _guard_async(asyncio.BaseEventLoop, "create_connection", _check_connection_host)
    _guard_async(asyncio.BaseEventLoop, "create_datagram_endpoint", _check_datagram_endpoint)
    for loop_class in (
        selector_events.BaseSelectorEventLoop,
        proactor_events.BaseProactorEventLoop,
    ):
        _guard_async(loop_class, "sock_connect", _check_loop_socket_address)
        _guard_async(loop_class, "sock_sendto", _check_loop_socket_address)

    _guard(subprocess.Popen, "__init__", _check_child_process)


def _guard(owner: Any, name: str, check: Callable[..., None]) -> None:
    """Make `owner.name` run `check` on its arguments before doing its work."""
    original = getattr(owner, name)

    @functools.wraps(original)
    def guarded(*args: Any, **kwargs: Any) -> Any:
        check(*args, **kwargs)
        return original(*args, **kwargs)

    setattr(owner, name, guarded)


def _guard_async(owner: Any, name: str, check: Callable[..., None]) -> None:
    """Do the same for a coroutine method."""
    original = getattr(owner, name)

    @functools.wraps(original)
    async def guarded(*args: Any, **kwargs: Any) -> Any:
        check(*args, **kwargs)
        return await original(*args, **kwargs)

    setattr(owner, name, guarded)


def _check_host(host: object = None, *_args: Any, **_kwargs: Any) -> None:
    refuse_remote(host)


def _check_name_lookup(address: Any, *_args: Any) -> None:
    refuse_remote(address[0])


def _check_socket_address(sock: socket.socket, *args: Any) -> None:
    """Check the address of `connect(address)` or `sendto(data[, flags], address)`."""
    if sock.family in (socket.AF_INET, socket.AF_INET6):
        refuse_remote(args[-1][0])


def _check_message_address(sock: socket.socket, *args: Any) -> None:
    """Check the optional fourth argument of `sendmsg(buffers, ancdata, flags, address)`."""
    if len(args) > 3 and args[3] is not None:
        _check_socket_address(sock, args[3])


def _check_connection_host(
    _loop: Any, _protocol_factory: Any, host: object = None, *_args: Any, **_kwargs: Any
) -> None:
    refuse_remote(host)


def _check_datagram_endpoint(
    _loop: Any,
    _protocol_factory: Any,
    _local_addr: Any = None,
    remote_addr: Any = None,
    **_kwargs: Any,
) -> None:
    """Allow only an endpoint tied to one loopback peer.

    An endpoint without a fixed peer could send anywhere, and on the proactor
    loop it would do so without passing any other check.
    """
    if remote_addr is None:
        raise NetworkBlockedError(
            "the test suite is offline; blocked a datagram endpoint with no fixed loopback peer"
        )
    refuse_remote(remote_addr[0])


def _check_loop_socket_address(_loop: Any, sock: socket.socket, *args: Any) -> None:
    _check_socket_address(sock, *args)


def _check_child_process(_process: Any, *args: Any, **kwargs: Any) -> None:
    """Allow only a child that starts through the launcher, which guards it first."""
    command = args[0] if args else kwargs.get("args")
    if isinstance(command, (str, bytes, os.PathLike)) or command is None:
        parts = []
    else:
        parts = [os.fsdecode(part) for part in command]
    # The program itself is not compared: on Windows the SDK's stdio client
    # rewrites it to whatever path the system resolves it to.
    if parts[1:3] != ["-m", LAUNCHER_MODULE] or kwargs.get("executable") is not None:
        raise NetworkBlockedError(
            f"the test suite is offline; blocked an unguarded child process {command!r}. "
            "Start Python children with tests.support.offline.child_command()."
        )
