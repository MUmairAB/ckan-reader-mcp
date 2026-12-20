"""Send slow, bounded, read-only requests to one CKAN portal's action API.

Only the recording command uses this. It sends one GET at a time, waits
between requests, retries a busy or failing portal a few times, follows no
redirect and refuses an oversized answer.
"""

import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx2

TORONTO_API_BASE = "https://ckan0.cf.opendata.inter.prod-toronto.ca/api/3/action"
# Names the project and nothing else.
USER_AGENT = "ckan-reader-mcp snapshot recorder"
SECONDS_BETWEEN_REQUESTS = 1.0
REQUEST_TIMEOUT_SECONDS = 60.0
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
MAX_RETRIES = 3
FIRST_RETRY_WAIT_SECONDS = 5.0
RETRY_WAIT_FACTOR = 3.0
LONGEST_WAIT_SECONDS = 120.0
RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})
ACTION_NAME = re.compile(r"[a-z_]+")

type Params = Mapping[str, str | int]


@dataclass(frozen=True)
class Reply:
    """What the portal answered: status, declared content type and the body as received."""

    status: int
    content_type: str
    body: bytes


class PortalUnreachableError(Exception):
    """The portal did not answer, even after every retry."""


class ResponseTooLargeError(Exception):
    """The portal sent more than the recorder accepts in one answer."""


def build_http_client() -> httpx2.Client:
    """Return an HTTP client that ignores proxy settings and follows no redirect."""
    return httpx2.Client(
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        timeout=REQUEST_TIMEOUT_SECONDS,
        follow_redirects=False,
        trust_env=False,
    )


class PoliteClient:
    """Call read actions on one portal, one request at a time."""

    def __init__(
        self,
        http: httpx2.Client,
        *,
        api_base: str = TORONTO_API_BASE,
        pause: float = SECONDS_BETWEEN_REQUESTS,
        sleep: Callable[[float], None] = time.sleep,
        on_request: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        if not api_base.startswith("https://"):
            raise ValueError("the portal must be reached over HTTPS")
        self._http = http
        self._api_base = api_base.rstrip("/")
        self._pause = pause
        self._sleep = sleep
        self._on_request = on_request
        self._sent_before = False

    def get(self, action: str, params: Params) -> Reply:
        """Return the portal's answer to one action call.

        A busy or failing portal is asked again up to `MAX_RETRIES` times. If
        it still answers with an error status, that answer is returned for the
        caller to judge; if it does not answer at all, `PortalUnreachableError`
        is raised.
        """
        if not ACTION_NAME.fullmatch(action):
            raise ValueError(f"not an action name: {action!r}")
        wait = self._pause if self._sent_before else 0.0
        attempt = 0
        while True:
            if wait:
                self._sleep(wait)
            self._sent_before = True
            last_attempt = attempt == MAX_RETRIES
            backoff = FIRST_RETRY_WAIT_SECONDS * RETRY_WAIT_FACTOR**attempt
            attempt += 1
            try:
                reply, retry_after = self._send(action, params)
            except httpx2.TransportError as error:
                self._log(action, params, status=None, size=0)
                if last_attempt:
                    raise PortalUnreachableError(
                        f"{action}: no answer after {attempt} attempts ({type(error).__name__})"
                    ) from error
                wait = backoff
                continue
            self._log(action, params, status=reply.status, size=len(reply.body))
            if reply.status not in RETRYABLE_STATUSES or last_attempt:
                return reply
            wait = min(max(backoff, retry_after), LONGEST_WAIT_SECONDS)

    def _send(self, action: str, params: Params) -> tuple[Reply, float]:
        """Send one request; return the answer and the wait the portal asked for, if any."""
        url = f"{self._api_base}/{action}"
        with self._http.stream("GET", url, params=dict(params)) as response:
            body = bytearray()
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > MAX_RESPONSE_BYTES:
                    raise ResponseTooLargeError(
                        f"{action}: the answer is larger than {MAX_RESPONSE_BYTES} bytes"
                    )
            reply = Reply(
                status=response.status_code,
                content_type=response.headers.get("content-type", ""),
                body=bytes(body),
            )
            return reply, seconds_requested(response.headers.get("retry-after"))

    def _log(self, action: str, params: Params, *, status: int | None, size: int) -> None:
        if self._on_request is not None:
            self._on_request(
                {
                    "at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "action": action,
                    "params": dict(params),
                    "status": status,
                    "bytes": size,
                }
            )


def seconds_requested(retry_after: str | None) -> float:
    """Read a `Retry-After` header given in seconds; any other form counts as no request."""
    if retry_after is None or not retry_after.strip().isdigit():
        return 0.0
    return float(retry_after.strip())
