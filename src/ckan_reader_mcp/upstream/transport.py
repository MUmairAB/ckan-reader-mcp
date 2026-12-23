"""Ask a live portal: GET requests to one host, within fixed limits.

Each limit answers something a portal can do, by fault or on purpose: answer
slowly or not at all, send without end, redirect elsewhere, or be overloaded
by the server's own requests.
"""

import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http.cookiejar import CookieJar, DefaultCookiePolicy

import anyio
import httpx2

from ckan_reader_mcp.config import PortalSettings
from ckan_reader_mcp.errors import (
    AnswerTooLargeError,
    ForbiddenAddressError,
    PortalBusyError,
    PortalRefusalError,
    PortalTimeoutError,
    PortalUnavailableError,
    UnexpectedAnswerError,
)
from ckan_reader_mcp.upstream.connection import PublicAddressTransport, ascii_host
from ckan_reader_mcp.upstream.portal import PortalReply

# Names the project and nothing else.
USER_AGENT = "ckan-reader-mcp"
# The actions the server asks for. None of them changes anything.
READ_ACTIONS = frozenset({"datastore_search", "package_search", "package_show", "resource_show"})
CONNECT_SECONDS = 5.0
READ_SECONDS = 20.0
# For one call of `get`, with its retries, its redirects and its waiting.
TOTAL_SECONDS = 45.0
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 3
MAX_RETRIES = 2
FIRST_RETRY_SECONDS = 1.0
LONGEST_WAIT_SECONDS = 10.0
LONGEST_WAIT_REPORTED = 3600.0
CONCURRENT_REQUESTS = 4
SECONDS_BETWEEN_REQUESTS = 0.2
BUSY = 429
ENCODINGS = frozenset({"", "identity", "gzip"})
REDIRECTS = frozenset({301, 302, 303, 307, 308})

type Clock = Callable[[], float]
type Sleep = Callable[[float], Awaitable[None]]


def build_http_client(settings: PortalSettings) -> httpx2.AsyncClient:
    """Return the client one live portal is asked with.

    It reaches that portal's host only, at public addresses. It follows no
    redirect by itself, keeps no cookie and ignores the proxy settings of the
    environment.
    """
    return httpx2.AsyncClient(
        transport=PublicAddressTransport(settings.host),
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
        },
        cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])),
        timeout=httpx2.Timeout(READ_SECONDS, connect=CONNECT_SECONDS),
        follow_redirects=False,
        trust_env=False,
    )


class RequestBudget:
    """Holds requests back: a few at a time, and their starts a little apart."""

    def __init__(self, clock: Clock, sleep: Sleep) -> None:
        self._clock = clock
        self._sleep = sleep
        self._places = anyio.Semaphore(CONCURRENT_REQUESTS)
        self._start = anyio.Lock()
        self._next_start = clock()

    @asynccontextmanager
    async def turn(self) -> AsyncGenerator[None]:
        """Wait for a place and for the time to start, and keep the place while inside."""
        async with self._places:
            async with self._start:
                wait = self._next_start - self._clock()
                if wait > 0:
                    await self._sleep(wait)
                self._next_start = self._clock() + SECONDS_BETWEEN_REQUESTS
            yield


class LivePortal:
    """A `Portal` that asks a real one over HTTPS."""

    def __init__(
        self,
        settings: PortalSettings,
        http: httpx2.AsyncClient,
        *,
        clock: Clock = time.monotonic,
        sleep: Sleep = anyio.sleep,
    ) -> None:
        self._settings = settings
        self._http = http
        self._sleep = sleep
        self._budget = RequestBudget(clock, sleep)

    async def get(self, action: str, params: Mapping[str, str]) -> PortalReply:
        """Return the portal's answer, whatever its status, or raise a `PortalError`.

        A busy or failing portal is asked again up to `MAX_RETRIES` times.
        """
        if action not in READ_ACTIONS:
            raise ValueError("not an action this server uses")
        try:
            url = httpx2.URL(f"{self._settings.api_base}/{action}", params=dict(params))
            with anyio.fail_after(TOTAL_SECONDS):
                return await self._with_retries(url)
        except (TimeoutError, httpx2.TimeoutException):
            raise PortalTimeoutError from None
        except httpx2.InvalidURL:
            # Too long to be sent.
            raise PortalRefusalError from None
        except httpx2.DecodingError:
            raise UnexpectedAnswerError from None
        except httpx2.HTTPError:
            raise PortalUnavailableError from None

    async def _with_retries(self, url: httpx2.URL) -> PortalReply:
        for attempt in range(MAX_RETRIES + 1):
            wait = FIRST_RETRY_SECONDS * 2**attempt
            try:
                reply, asked_to_wait = await self._follow(url)
            except (httpx2.NetworkError, httpx2.RemoteProtocolError):
                if attempt == MAX_RETRIES:
                    raise
            else:
                if reply.status != BUSY and reply.status < 500:
                    return reply
                # Asking again before the time the portal names would only add
                # to its load, and waiting longer would keep the client waiting.
                if attempt == MAX_RETRIES or asked_to_wait > LONGEST_WAIT_SECONDS:
                    raise _failure(reply.status, asked_to_wait)
                wait = max(wait, asked_to_wait)
            await self._sleep(wait)
        raise AssertionError("the last attempt returns or raises")

    async def _follow(self, url: httpx2.URL) -> tuple[PortalReply, float]:
        """Send a request, following redirects within the portal's own host."""
        for _ in range(MAX_REDIRECTS + 1):
            async with (
                self._budget.turn(),
                self._http.stream("GET", url) as response,
            ):
                if response.status_code not in REDIRECTS:
                    return await _read(response), seconds_to_wait(response.headers)
                url = self._redirect_target(url, response.headers.get("location"))
        raise ForbiddenAddressError

    def _redirect_target(self, url: httpx2.URL, location: str | None) -> httpx2.URL:
        """Return where a redirect leads if that is on the same host, over HTTPS."""
        try:
            target = url.join(location or "")
        except (httpx2.InvalidURL, ValueError):
            raise ForbiddenAddressError from None
        is_same_place = (
            target.scheme == "https"
            and ascii_host(target) == self._settings.host
            and target.port is None
            and not target.userinfo
        )
        if not location or not is_same_place:
            raise ForbiddenAddressError
        return target


async def _read(response: httpx2.Response) -> PortalReply:
    """Read an answer's body, counting it after decompression, up to the size allowed.

    Only what the last step of decompression gives can be counted. An answer
    that was compressed more than once could grow unseen in between, so only the
    one compression that was asked for is accepted.
    """
    if response.headers.get("content-encoding", "").strip().lower() not in ENCODINGS:
        raise UnexpectedAnswerError
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body += chunk
        if len(body) > MAX_RESPONSE_BYTES:
            raise AnswerTooLargeError
    return PortalReply(
        status=response.status_code,
        content_type=response.headers.get("content-type", ""),
        body=bytes(body),
        retrieved_at=datetime.now(UTC),
    )


def _failure(status: int, asked_to_wait: float) -> PortalBusyError | PortalUnavailableError:
    return PortalBusyError(asked_to_wait) if status == BUSY else PortalUnavailableError()


def seconds_to_wait(headers: Mapping[str, str]) -> float:
    """Read a `Retry-After` header, given in seconds or as a date; 0 if there is none."""
    text = headers.get("retry-after", "").strip()
    if text.isascii() and text.isdigit():
        return min(float(text), LONGEST_WAIT_REPORTED)
    try:
        moment = parsedate_to_datetime(text)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        seconds = (moment - datetime.now(UTC)).total_seconds()
    except (ValueError, OverflowError):
        return 0.0
    return min(max(0.0, seconds), LONGEST_WAIT_REPORTED)
