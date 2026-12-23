"""The live client stays on its portal and within its limits, whatever the portal does."""

import gzip
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import anyio
import httpx2
import pytest

from ckan_reader_mcp.config import TORONTO
from ckan_reader_mcp.errors import (
    AnswerTooLargeError,
    ForbiddenAddressError,
    PortalBusyError,
    PortalError,
    PortalRefusalError,
    PortalTimeoutError,
    PortalUnavailableError,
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

pytestmark = pytest.mark.anyio
SEARCH = f"{TORONTO.api_base}/package_search"

type Handler = Callable[[httpx2.Request], httpx2.Response]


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

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        self.now += 1
        answer = self._answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, httpx2.Response) else answer(request)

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


async def test_endless_redirects_are_given_up_on() -> None:
    portal = Portal(*(moved("/again") for _ in range(MAX_REDIRECTS + 1)))

    with pytest.raises(ForbiddenAddressError):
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


async def test_an_oversized_answer_is_dropped_while_it_arrives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = 0

    async def endless() -> AsyncIterator[bytes]:
        nonlocal sent
        while True:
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


async def test_an_answer_that_cannot_be_decompressed_is_not_readable() -> None:
    def answer(_request: httpx2.Request) -> httpx2.Response:
        async def body() -> AsyncIterator[bytes]:
            yield b"not gzip"

        return httpx2.Response(200, headers={"content-encoding": "gzip"}, content=body())

    with pytest.raises(UnexpectedAnswerError):
        await Portal(answer).get()


def pieces(body: bytes, encoding: str) -> httpx2.Response:
    """An answer that is still compressed when the client starts to read it."""

    async def arriving() -> AsyncIterator[bytes]:
        yield body

    return httpx2.Response(200, headers={"content-encoding": encoding}, content=arriving())


async def test_a_compressed_answer_is_read_and_counted_after_decompression(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(transport, "MAX_RESPONSE_BYTES", 1000)
    fits, too_large = gzip.compress(b"x" * 1000), gzip.compress(b"x" * 1001)
    assert len(too_large) < 100

    assert (await Portal(pieces(fits, "gzip")).get()).body == b"x" * 1000
    with pytest.raises(AnswerTooLargeError):
        await Portal(pieces(too_large, "gzip")).get()


@pytest.mark.parametrize("encoding", ["gzip, gzip", "deflate", "br", "zstd", "gzip, identity"])
async def test_a_compression_that_was_not_asked_for_is_not_undone(encoding: str) -> None:
    """Between two steps of decompression an answer could grow without being counted."""
    body = gzip.compress(gzip.compress(b"x"))

    with pytest.raises(UnexpectedAnswerError):
        await Portal(pieces(body, encoding)).get()


async def test_an_answer_marked_as_not_compressed_is_read() -> None:
    assert (await Portal(pieces(b"{}", "identity")).get()).body == b"{}"


async def test_a_request_too_long_to_send_is_refused_without_its_text() -> None:
    portal = Portal()

    with pytest.raises(PortalRefusalError) as refused:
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


async def test_only_a_few_requests_are_open_at_once() -> None:
    budget = transport.RequestBudget(clock=lambda: 0.0, sleep=lambda _seconds: anyio.sleep(0))
    inside = most = 0

    async def visit() -> None:
        nonlocal inside, most
        async with budget.turn():
            inside += 1
            most = max(most, inside)
            await anyio.sleep(0.001)
            inside -= 1

    async with anyio.create_task_group() as tasks:
        for _ in range(CONCURRENT_REQUESTS * 3):
            tasks.start_soon(visit)

    assert most == CONCURRENT_REQUESTS


async def test_a_portal_is_asked_a_few_things_at_a_time() -> None:
    inside = most = 0

    async def answer(_request: httpx2.Request) -> httpx2.Response:
        nonlocal inside, most
        inside += 1
        most = max(most, inside)
        await anyio.sleep(0.001)
        inside -= 1
        return httpx2.Response(200)

    http = httpx2.AsyncClient(transport=httpx2.MockTransport(answer))
    client = LivePortal(TORONTO, http, clock=lambda: 0.0, sleep=lambda _seconds: anyio.sleep(0))
    async with anyio.create_task_group() as tasks:
        for _ in range(CONCURRENT_REQUESTS * 3):
            tasks.start_soon(client.get, "package_show", {})

    assert most == CONCURRENT_REQUESTS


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
        return httpx2.Response(503 if is_busy else 200)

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
    assert seconds_to_wait({"retry-after": "9" * 400}) == transport.LONGEST_WAIT_REPORTED
    assert seconds_to_wait({}) == 0
