"""The suite, and every process it starts, must not be able to leave this machine."""

import json
import socket
import subprocess

import httpx2
import pytest

from tests.support import offline
from tests.support.offline import REPOSITORY_ROOT, NetworkBlockedError
from tests.support.outbound_attempts import ATTEMPTS, BLOCKED, UNRESOLVABLE_NAME

CHILD_TIMEOUT_SECONDS = 60
# Read while this module is imported, which is when pytest collects it.
GUARDED_DURING_COLLECTION = offline.is_installed()


def test_guard_is_in_place_before_tests_are_collected() -> None:
    assert GUARDED_DURING_COLLECTION


@pytest.mark.parametrize("name", ATTEMPTS)
def test_attempt_to_leave_this_machine_is_blocked(name: str) -> None:
    with pytest.raises(NetworkBlockedError):
        ATTEMPTS[name]()


def test_every_attempt_is_blocked_in_a_child_process_too() -> None:
    completed = subprocess.run(
        offline.child_command("tests.support.outbound_attempts"),
        capture_output=True,
        encoding="utf-8",
        timeout=CHILD_TIMEOUT_SECONDS,
        cwd=REPOSITORY_ROOT,
        check=True,
    )
    assert json.loads(completed.stdout) == dict.fromkeys(ATTEMPTS, BLOCKED)


@pytest.mark.anyio
async def test_async_http_client_request_to_remote_host_is_blocked() -> None:
    async with httpx2.AsyncClient() as client:
        with pytest.raises(BaseException) as raised:  # noqa: PT011 - may arrive inside a group
            await client.get(f"https://{UNRESOLVABLE_NAME}/api/3/action/status_show")
    assert _contains_block(raised.value)


def test_loopback_connection_is_allowed() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            client.connect(listener.getsockname())


def test_loopback_datagram_is_allowed() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.sendto(b"x", receiver.getsockname())
        assert receiver.recv(1) == b"x"


def test_local_names_resolve() -> None:
    assert socket.getaddrinfo("localhost", 80)
    assert socket.getaddrinfo(None, 80)


def _contains_block(error: BaseException) -> bool:
    """Find the guard's error directly, as a cause, or inside an exception group."""
    if isinstance(error, NetworkBlockedError):
        return True
    nested: list[BaseException] = list(getattr(error, "exceptions", ()))
    nested += [e for e in (error.__cause__, error.__context__) if e is not None]
    return any(_contains_block(inner) for inner in nested)
