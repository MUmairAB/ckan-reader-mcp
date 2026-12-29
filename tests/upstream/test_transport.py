"""The live client stays on its portal and within its limits, whatever the portal does."""

import gzip
import tracemalloc
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from inspect import isawaitable
from typing import Any

import anyio
import httpx2
import pytest

from ckan_reader_mcp.config import CANADA, TORONTO, PortalSettings
from ckan_reader_mcp.errors import (
    AnswerTooLargeError,
    ForbiddenAddressError,
    PortalBusyError,
    PortalError,
    PortalTimeoutError,
    PortalUnavailableError,
    RequestTooLongError,
    UnexpectedAnswerError,
)
from ckan_reader_mcp.upstream import transport
from ckan_reader_mcp.upstream.connection import PublicAddressTransport
from ckan_reader_mcp.upstream.portal import PortalReply
from ckan_reader_mcp.upstream.transport import (
    CONCURRENT_REQUESTS,
    CONNECT_SECONDS,
    FIRST_RETRY_SECONDS,
    LONGEST_WAIT_SECONDS,
    MAX_REDIRECTS,
    MAX_RETRIES,
    READ_SECONDS,
    SECONDS_BETWEEN_REQUESTS,
    LivePortal,
    build_http_client,
    seconds_to_wait,
)
from tests.support.unread import arriving, unread

pytestmark = pytest.mark.anyio
SEARCH = f"{TORONTO.api_base}/package_search"
# Pieces of an answer that stands for one without end. Without the limit it is there to
# test, a test then fails and does not fill the memory.
ENDLESS = 10_000

type Handler = Callable[[httpx2.Request], httpx2.Response | Awaitable[httpx2.Response]]


class Portal:
    """A live client in front of a scripted portal, with a clock that only sleeping moves."""

    def __init__(self, *answers: httpx2.Response | Exception | Handler) -> None:
        self.requests: list[httpx2.Request] = []
        self.sleeps: list[float] = []
        self.now = 0.0
        self._answers = list(answers)
        http = httpx2.AsyncClient(transport=httpx2.MockTransport(self._handle))
        self.client = LivePortal(TORONTO, http, clock=lambda: self.now, sleep=self._sleep)

    async def _sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    async def _handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        self.now += 1
        answer = self._answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if not isinstance(answer, httpx2.Response):
            made = answer(request)
            answer = await made if isawaitable(made) else made
        return unread(answer)

    async def get(self) -> PortalReply:
        return await self.client.get("package_search", {"q": "bike & lanes", "rows": "5"})


def moved(location: str, status: int = 302) -> httpx2.Response:
    return httpx2.Response(status, headers={"location": location})


async def test_a_call_is_one_get_to_the_action_with_its_parameters() -> None:
    portal = Portal(httpx2.Response(200, content=b"{}", headers={"content-type": "text/x"}))

    reply = await portal.get()

    (request,) = portal.requests
    assert request.method == "GET"
    assert str(request.url.copy_with(query=None)) == SEARCH
    assert dict(request.url.params) == {"q": "bike & lanes", "rows": "5"}
    assert (reply.status, reply.content_type, reply.body) == (200, "text/x", b"{}")
    assert datetime.now(UTC) - reply.retrieved_at < timedelta(minutes=1)
    assert portal.sleeps == []


@pytest.mark.parametrize("settings", [TORONTO, CANADA], ids=lambda settings: settings.key)
async def test_the_client_of_a_portal_serves_that_portal_only(settings: PortalSettings) -> None:
    other = CANADA if settings is TORONTO else TORONTO

    async with build_http_client(settings) as http:
        assert isinstance(http._transport, PublicAddressTransport)
        assert http._transport._host == settings.host
        with pytest.raises(ForbiddenAddressError):
            await http.get(other.api_base)


async def test_the_client_names_the_project_and_keeps_nothing() -> None:
    async with build_http_client(TORONTO) as http:
        assert http.headers["user-agent"] == "ckan-reader-mcp"
        assert http.headers["accept-encoding"] == "gzip"
        assert http.follow_redirects is False
        assert http.trust_env is False
        assert isinstance(http._transport, PublicAddressTransport)
        assert http.timeout == httpx2.Timeout(READ_SECONDS, connect=CONNECT_SECONDS)
        request = http.build_request("GET", SEARCH)
        http.cookies.extract_cookies(
            httpx2.Response(200, headers={"set-cookie": "id=1; Path=/"}, request=request)
        )
        assert not list(http.cookies.jar)


@pytest.mark.parametrize(
    "action", ["datastore_create", "package_delete", "datastore_search_sql", "", "../admin"]
)
async def test_an_action_the_server_does_not_use_is_never_sent(action: str) -> None:
    portal = Portal()

    with pytest.raises(ValueError, match="not an action"):
        await portal.client.get(action, {})
    assert portal.requests == []


@pytest.mark.parametrize(
    "location",
    [
        "https://elsewhere.example/api",
        f"http://{TORONTO.host}/api",
        f"https://{TORONTO.host}.elsewhere.example/api",
        f"https://{TORONTO.host}@elsewhere.example/api",
        f"https://user:secret@{TORONTO.host}/api",
        f"https://{TORONTO.host}:8443/api",
        "//elsewhere.example/api",
        "https://127.0.0.1/api",
        "file:///etc/hosts",
        "https://[bad",
        "",
    ],
)
async def test_a_redirect_off_the_portal_is_refused(location: str) -> None:
    portal = Portal(moved(location))

    with pytest.raises(ForbiddenAddressError) as refused:
        await portal.get()
    assert len(portal.requests) == 1
    assert "elsewhere" not in str(refused.value)


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
async def test_a_redirect_within_the_portal_is_followed(status: int) -> None:
    portal = Portal(moved("/api/3/action/package_search?q=x", status), httpx2.Response(200))

    assert (await portal.get()).status == 200
    assert str(portal.requests[1].url) == f"{SEARCH}?q=x"


async def test_a_redirect_is_relative_to_the_address_that_gave_it() -> None:
    portal = Portal(moved("/a/b/c"), moved("d"), httpx2.Response(200))

    await portal.get()

    assert [request.url.path for request in portal.requests[1:]] == ["/a/b/c", "/a/b/d"]


async def test_endless_redirects_are_given_up_on() -> None:
    portal = Portal(*(moved("/again") for _ in range(MAX_REDIRECTS + 1)))

    with pytest.raises(PortalUnavailableError):
        await portal.get()
    assert len(portal.requests) == MAX_REDIRECTS + 1


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
async def test_a_busy_or_failing_portal_is_asked_again_after_a_growing_wait(status: int) -> None:
    portal = Portal(httpx2.Response(status), httpx2.Response(status), httpx2.Response(200))

    assert (await portal.get()).status == 200
    assert portal.sleeps == [FIRST_RETRY_SECONDS, FIRST_RETRY_SECONDS * 2]


@pytest.mark.parametrize(
    ("status", "error"), [(429, PortalBusyError), (503, PortalUnavailableError)]
)
async def test_a_portal_that_stays_that_way_is_given_up_on(
    status: int, error: type[PortalError]
) -> None:
    portal = Portal(*(httpx2.Response(status, content=b"why") for _ in range(MAX_RETRIES + 1)))

    with pytest.raises(error) as failure:
        await portal.get()
    assert len(portal.requests) == MAX_RETRIES + 1
    assert "why" not in str(failure.value)


async def test_the_wait_the_portal_asks_for_is_kept() -> None:
    portal = Portal(httpx2.Response(429, headers={"retry-after": "7"}), httpx2.Response(200))

    assert (await portal.get()).status == 200
    assert portal.sleeps == [7.0]


async def test_a_wait_the_portal_asks_for_does_not_shorten_the_growing_one() -> None:
    busy = [httpx2.Response(429, headers={"retry-after": "1"}) for _ in range(2)]
    portal = Portal(*busy, httpx2.Response(200))

    assert (await portal.get()).status == 200
    assert portal.sleeps == [FIRST_RETRY_SECONDS, FIRST_RETRY_SECONDS * 2]


async def test_a_longer_wait_is_passed_on_and_not_cut_short() -> None:
    portal = Portal(httpx2.Response(429, headers={"retry-after": "120"}))

    with pytest.raises(PortalBusyError, match="at least 120 seconds"):
        await portal.get()
    assert len(portal.requests) == 1
    assert LONGEST_WAIT_SECONDS < 120


async def test_a_failing_portal_that_names_a_long_wait_is_not_asked_again() -> None:
    portal = Portal(httpx2.Response(503, headers={"retry-after": "11"}))

    with pytest.raises(PortalUnavailableError):
        await portal.get()
    assert len(portal.requests) == 1


def test_a_wait_is_rounded_up() -> None:
    assert "at least 1 seconds" in str(PortalBusyError(0.3))


@pytest.mark.parametrize("status", [400, 403, 404, 409])
async def test_a_refusal_is_returned_and_not_repeated(status: int) -> None:
    portal = Portal(httpx2.Response(status, content=b"no"))

    reply = await portal.get()

    assert (reply.status, reply.body) == (status, b"no")


@pytest.mark.parametrize(
    "fault", [httpx2.ReadError, httpx2.ConnectError, httpx2.RemoteProtocolError]
)
async def test_a_dropped_connection_is_tried_again_after_a_wait(
    fault: type[httpx2.TransportError],
) -> None:
    portal = Portal(fault("dropped"), fault("dropped"), httpx2.Response(200))

    assert (await portal.get()).status == 200
    assert portal.sleeps == [FIRST_RETRY_SECONDS, FIRST_RETRY_SECONDS * 2]


async def test_a_portal_that_cannot_be_reached_is_unavailable() -> None:
    portal = Portal(*(httpx2.ConnectError("secret-host") for _ in range(MAX_RETRIES + 1)))

    with pytest.raises(PortalUnavailableError) as failure:
        await portal.get()
    assert "secret-host" not in str(failure.value)


async def test_a_slow_answer_is_given_up_on_at_once() -> None:
    portal = Portal(httpx2.ReadTimeout("slow"))

    with pytest.raises(PortalTimeoutError):
        await portal.get()
    assert len(portal.requests) == 1


async def test_an_answer_that_trickles_in_forever_is_cut_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each piece arrives in time, so only the limit on the whole call stops it."""

    async def trickle() -> AsyncIterator[bytes]:
        while True:
            yield b" "
            await anyio.sleep(0.01)

    monkeypatch.setattr(transport, "TOTAL_SECONDS", 0.1)
    portal = Portal(httpx2.Response(200, content=trickle()))

    with pytest.raises(PortalTimeoutError):
        await portal.get()


async def test_the_limit_on_the_time_covers_all_attempts_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each attempt ends in time, so a limit on each of them would never be reached."""

    async def slow(_request: httpx2.Request) -> httpx2.Response:
        await anyio.sleep(0.1)
        return httpx2.Response(503)

    monkeypatch.setattr(transport, "TOTAL_SECONDS", 0.2)

    with pytest.raises(PortalTimeoutError):
        await Portal(*[slow] * (MAX_RETRIES + 1)).get()


async def test_an_oversized_answer_is_dropped_while_it_arrives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = 0

    async def endless() -> AsyncIterator[bytes]:
        nonlocal sent
        for _ in range(ENDLESS):
            sent += 10
            yield b"x" * 10

    monkeypatch.setattr(transport, "MAX_RESPONSE_BYTES", 100)
    portal = Portal(httpx2.Response(200, content=endless()))

    with pytest.raises(AnswerTooLargeError):
        await portal.get()
    assert sent == 110


async def test_an_answer_as_large_as_allowed_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transport, "MAX_RESPONSE_BYTES", 100)
    portal = Portal(httpx2.Response(200, content=b"x" * 100))

    assert len((await portal.get()).body) == 100


def packed(*pieces: bytes, encoding: str = "gzip", status: int = 200) -> httpx2.Response:
    return arriving(*pieces, status=status, headers={"content-encoding": encoding})


@pytest.mark.parametrize(
    "body",
    [b"not gzip", gzip.compress(b"{}")[:-1], gzip.compress(b"{}")[:-8] + b"\0" * 8],
    ids=["another form", "cut short", "wrong checksum"],
)
async def test_an_answer_that_cannot_be_decompressed_is_not_readable(body: bytes) -> None:
    with pytest.raises(UnexpectedAnswerError):
        await Portal(packed(body)).get()


async def test_a_compressed_answer_is_read_and_counted_after_decompression(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(transport, "MAX_RESPONSE_BYTES", 1000)
    fits, too_large = gzip.compress(b"x" * 1000), gzip.compress(b"x" * 1001)
    assert len(too_large) < 100

    assert (await Portal(packed(fits)).get()).body == b"x" * 1000
    with pytest.raises(AnswerTooLargeError):
        await Portal(packed(too_large)).get()


async def test_a_compressed_answer_is_read_in_whatever_pieces_it_arrives() -> None:
    text = b"a compressed answer " * 50
    pieces = [bytes([byte]) for byte in gzip.compress(text)]

    assert (await Portal(packed(*pieces)).get()).body == text


async def test_a_small_answer_that_unpacks_into_a_huge_one_is_not_unpacked_whole(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All of it arrives in one piece, before any size could be compared."""
    monkeypatch.setattr(transport, "MAX_RESPONSE_BYTES", 1000)
    portal = Portal(packed(gzip.compress(b"x" * 20_000_000)))

    tracemalloc.start()
    try:
        with pytest.raises(AnswerTooLargeError):
            await portal.get()
        _, most = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert most < 2_000_000


async def test_what_arrives_is_counted_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """The name of a file in a gzip header may go on without end and unpacks into nothing."""
    monkeypatch.setattr(transport, "MAX_RESPONSE_BYTES", 1000)
    sent = 0

    async def endless_name() -> AsyncIterator[bytes]:
        nonlocal sent
        yield b"\x1f\x8b\x08\x08" + b"\0" * 6
        for _ in range(ENDLESS):
            sent += 100
            yield b"n" * 100

    answer = httpx2.Response(200, headers={"content-encoding": "gzip"}, content=endless_name())
    with pytest.raises(AnswerTooLargeError):
        await Portal(answer).get()
    assert sent == 1000


@pytest.mark.parametrize("rest", [b"x", gzip.compress(b"{}")], ids=["anything", "another part"])
@pytest.mark.parametrize("is_one_piece", [True, False])
async def test_what_follows_a_compressed_answer_is_refused_at_once(
    rest: bytes, is_one_piece: bool
) -> None:
    """It would be kept uncounted, however much of it there is."""
    whole = gzip.compress(b"{}")
    sent = 0

    async def body() -> AsyncIterator[bytes]:
        nonlocal sent
        yield whole + rest if is_one_piece else whole
        for _ in range(ENDLESS):
            sent += 1
            yield rest

    answer = httpx2.Response(200, headers={"content-encoding": "gzip"}, content=body())
    with pytest.raises(UnexpectedAnswerError):
        await Portal(answer).get()
    assert sent == (0 if is_one_piece else 1)


async def test_an_empty_answer_needs_no_compression() -> None:
    """A redirect or an error often has no body and still names the compression."""
    assert (await Portal(packed()).get()).body == b""


@pytest.mark.parametrize("encoding", ["gzip, gzip", "deflate", "br", "zstd", "gzip, identity"])
async def test_a_compression_that_was_not_asked_for_is_not_undone(encoding: str) -> None:
    """Between two steps of decompression an answer could grow without being counted."""
    body = gzip.compress(gzip.compress(b"x"))

    with pytest.raises(UnexpectedAnswerError):
        await Portal(packed(body, encoding=encoding)).get()


async def test_an_answer_marked_as_not_compressed_is_read() -> None:
    assert (await Portal(packed(b"{}", encoding="identity")).get()).body == b"{}"


UNREADABLE: list[Any] = [
    pytest.param(b"x" * 11, {}, id="too large"),
    pytest.param(b"x", {"content-encoding": "br"}, id="another compression"),
    pytest.param(b"x", {"content-encoding": "gzip"}, id="no compression"),
]


@pytest.mark.parametrize(("body", "headers"), UNREADABLE)
@pytest.mark.parametrize("status", [429, 503])
async def test_a_busy_portal_is_known_by_its_status_whatever_it_sends(
    status: int, body: bytes, headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transport, "MAX_RESPONSE_BYTES", 10)
    busy = arriving(body, status=status, headers=headers | {"retry-after": "7"})
    portal = Portal(busy, httpx2.Response(200))

    assert (await portal.get()).status == 200
    assert portal.sleeps == [7.0]


@pytest.mark.parametrize("status", [429, 503])
async def test_a_busy_portal_is_not_waited_for_to_finish_its_answer(
    status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never_ending() -> AsyncIterator[bytes]:
        yield b"<html>"
        await anyio.sleep_forever()

    monkeypatch.setattr(transport, "TOTAL_SECONDS", 1)
    portal = Portal(httpx2.Response(status, content=never_ending()), httpx2.Response(200))

    assert (await portal.get()).status == 200


@pytest.mark.parametrize(("body", "headers"), UNREADABLE)
async def test_a_refusal_is_known_by_its_status_whatever_it_sends(
    body: bytes, headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transport, "MAX_RESPONSE_BYTES", 10)

    reply = await Portal(arriving(body, status=404, headers=headers)).get()

    assert (reply.status, reply.body) == (404, b"")


async def test_a_request_too_long_to_send_is_refused_without_its_text() -> None:
    portal = Portal()

    with pytest.raises(RequestTooLongError) as refused:
        await portal.client.get("package_search", {"q": "secret" * 20_000})
    assert portal.requests == []
    assert "secret" not in str(refused.value)


async def test_requests_start_a_little_apart() -> None:
    portal = Portal()
    budget = transport.RequestBudget(clock=lambda: portal.now, sleep=portal._sleep)

    for _ in range(3):
        async with budget.turn():
            pass
    assert portal.sleeps == pytest.approx([SECONDS_BETWEEN_REQUESTS] * 2)

    portal.now += 1
    async with budget.turn():
        pass
    assert len(portal.sleeps) == 2


class Visitors:
    """Holds everyone who enters until told to let them go, whatever the clock does."""

    def __init__(self) -> None:
        self.inside = 0
        self.served = 0
        self._leave = anyio.Event()

    async def stay(self) -> None:
        self.inside += 1
        await self._leave.wait()
        self.inside -= 1
        self.served += 1

    async def most_at_once(self, visit: Callable[[], Coroutine[Any, Any, object]]) -> int:
        """Send three times as many as may enter and return how many got in together."""
        async with anyio.create_task_group() as tasks:
            for _ in range(CONCURRENT_REQUESTS * 3):
                tasks.start_soon(visit)
            await anyio.wait_all_tasks_blocked()
            most = self.inside
            self._leave.set()
        return most


async def test_only_a_few_requests_are_open_at_once() -> None:
    budget = transport.RequestBudget(clock=lambda: 0.0, sleep=lambda _seconds: anyio.sleep(0))
    visitors = Visitors()

    async def visit() -> None:
        async with budget.turn():
            await visitors.stay()

    assert await visitors.most_at_once(visit) == CONCURRENT_REQUESTS
    assert visitors.served == CONCURRENT_REQUESTS * 3


async def test_a_portal_is_asked_a_few_things_at_a_time() -> None:
    visitors = Visitors()

    async def answer(_request: httpx2.Request) -> httpx2.Response:
        await visitors.stay()
        return unread(httpx2.Response(200))

    http = httpx2.AsyncClient(transport=httpx2.MockTransport(answer))
    client = LivePortal(TORONTO, http, clock=lambda: 0.0, sleep=lambda _seconds: anyio.sleep(0))

    assert await visitors.most_at_once(lambda: client.get("package_show", {})) == (
        CONCURRENT_REQUESTS
    )
    assert visitors.served == CONCURRENT_REQUESTS * 3


async def test_a_request_that_waits_to_be_repeated_leaves_its_place_to_others() -> None:
    """All places wait at once here, so a further request gets through only if they are free."""
    waiting = 0
    all_wait, go_on = anyio.Event(), anyio.Event()

    async def sleep(seconds: float) -> None:
        nonlocal waiting
        if seconds < FIRST_RETRY_SECONDS:
            return
        waiting += 1
        if waiting == CONCURRENT_REQUESTS:
            all_wait.set()
        await go_on.wait()

    def answer(request: httpx2.Request) -> httpx2.Response:
        is_busy = "busy" in str(request.url) and not go_on.is_set()
        return unread(httpx2.Response(503 if is_busy else 200))

    http = httpx2.AsyncClient(transport=httpx2.MockTransport(answer))
    client = LivePortal(TORONTO, http, clock=lambda: 0.0, sleep=sleep)
    with anyio.fail_after(5):
        async with anyio.create_task_group() as tasks:
            for _ in range(CONCURRENT_REQUESTS):
                tasks.start_soon(client.get, "package_show", {"id": "busy"})
            await all_wait.wait()
            assert (await client.get("package_show", {"id": "other"})).status == 200
            go_on.set()


def test_retry_after_is_read_as_seconds_or_as_a_date() -> None:
    in_a_minute = format_datetime(datetime.now(UTC) + timedelta(minutes=1), usegmt=True)

    assert seconds_to_wait({"retry-after": " 12 "}) == 12
    assert 55 < seconds_to_wait({"retry-after": in_a_minute}) <= 60
    for text in ["", "soon", "-5", "Wed, 21 Oct 2015 07:28:00 GMT", "²"]:
        assert seconds_to_wait({"retry-after": text}) == 0
    in_ten_years = format_datetime(datetime.now(UTC) + timedelta(days=3650), usegmt=True)
    for text in ["9" * 400, in_ten_years]:
        assert seconds_to_wait({"retry-after": text}) == transport.LONGEST_WAIT_REPORTED
    assert seconds_to_wait({}) == 0
