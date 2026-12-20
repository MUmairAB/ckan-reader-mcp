"""The ways a Python process could leave this machine, one function each.

The guard's tests call every one in the test process. Run as a script, this
module calls them all and prints what happened to each, so the same list can
be checked inside a child process.
"""

import asyncio
import json
import socket
import subprocess
import sys
from collections.abc import Callable

import httpx2

from tests.support.offline import NetworkBlockedError

# 192.0.2.0/24 is reserved for documentation and never routed, and `.example`
# never resolves, so even a broken guard could not reach a real host.
UNROUTABLE_ADDRESS = "192.0.2.1"
UNRESOLVABLE_NAME = "portal.example"
# Short, so that a broken guard shows up as a failure instead of a hang.
TIMEOUT_SECONDS = 2
BLOCKED = "blocked"


def connect_socket() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
        client.settimeout(TIMEOUT_SECONDS)
        client.connect((UNROUTABLE_ADDRESS, 80))


def connect_socket_returning_an_error_code() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
        client.settimeout(TIMEOUT_SECONDS)
        client.connect_ex((UNROUTABLE_ADDRESS, 80))


def send_datagram() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        client.sendto(b"x", (UNROUTABLE_ADDRESS, 53))


def send_datagram_with_flags() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        client.sendto(b"x", 0, (UNROUTABLE_ADDRESS, 53))


def resolve_with_getaddrinfo() -> None:
    socket.getaddrinfo(UNRESOLVABLE_NAME, 443)


def resolve_with_gethostbyname() -> None:
    socket.gethostbyname(UNRESOLVABLE_NAME)


def resolve_with_gethostbyname_ex() -> None:
    socket.gethostbyname_ex(UNRESOLVABLE_NAME)


def look_up_address_with_gethostbyaddr() -> None:
    socket.gethostbyaddr(UNROUTABLE_ADDRESS)


def look_up_address_with_getnameinfo() -> None:
    socket.getnameinfo((UNROUTABLE_ADDRESS, 80), 0)


def open_event_loop_connection() -> None:
    async def attempt() -> None:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            await asyncio.open_connection(UNROUTABLE_ADDRESS, 80)

    asyncio.run(attempt())


def connect_socket_through_the_event_loop() -> None:
    async def attempt() -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            client.setblocking(False)
            async with asyncio.timeout(TIMEOUT_SECONDS):
                await asyncio.get_running_loop().sock_connect(client, (UNROUTABLE_ADDRESS, 80))

    asyncio.run(attempt())


def send_datagram_through_the_event_loop() -> None:
    async def attempt() -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            client.setblocking(False)
            async with asyncio.timeout(TIMEOUT_SECONDS):
                await asyncio.get_running_loop().sock_sendto(client, b"x", (UNROUTABLE_ADDRESS, 53))

    asyncio.run(attempt())


def open_datagram_endpoint_to_a_remote_peer() -> None:
    async def attempt() -> None:
        transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
            asyncio.DatagramProtocol, remote_addr=(UNROUTABLE_ADDRESS, 53)
        )
        transport.close()

    asyncio.run(attempt())


def open_datagram_endpoint_without_a_peer() -> None:
    async def attempt() -> None:
        transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
            asyncio.DatagramProtocol, local_addr=("127.0.0.1", 0)
        )
        transport.close()

    asyncio.run(attempt())


def request_with_http_client() -> None:
    httpx2.get(f"https://{UNRESOLVABLE_NAME}/api/3/action/status_show", timeout=TIMEOUT_SECONDS)


def start_unguarded_child_process() -> None:
    subprocess.run([sys.executable, "-c", "pass"], check=False, timeout=30)


ATTEMPTS: dict[str, Callable[[], None]] = {
    attempt.__name__: attempt
    for attempt in (
        connect_socket,
        connect_socket_returning_an_error_code,
        send_datagram,
        send_datagram_with_flags,
        resolve_with_getaddrinfo,
        resolve_with_gethostbyname,
        resolve_with_gethostbyname_ex,
        look_up_address_with_gethostbyaddr,
        look_up_address_with_getnameinfo,
        open_event_loop_connection,
        connect_socket_through_the_event_loop,
        send_datagram_through_the_event_loop,
        open_datagram_endpoint_to_a_remote_peer,
        open_datagram_endpoint_without_a_peer,
        request_with_http_client,
        start_unguarded_child_process,
    )
}
if sys.platform != "win32":
    # Sockets on Windows have no `sendmsg`.
    def send_message() -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            client.sendmsg([b"x"], (), 0, (UNROUTABLE_ADDRESS, 53))

    ATTEMPTS[send_message.__name__] = send_message


def outcome_of(attempt: Callable[[], None]) -> str:
    """Run one attempt and say whether the guard stopped it."""
    try:
        attempt()
    except NetworkBlockedError:
        return BLOCKED
    except Exception as error:
        return f"not blocked, failed with {type(error).__name__}"
    return "not blocked"


if __name__ == "__main__":
    print(json.dumps({name: outcome_of(attempt) for name, attempt in ATTEMPTS.items()}))
