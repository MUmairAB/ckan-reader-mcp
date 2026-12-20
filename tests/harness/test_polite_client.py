"""The recording client is slow, bounded and stays on one portal."""

import httpx2
import pytest

from eval.harness import polite_client
from eval.harness.polite_client import (
    FIRST_RETRY_WAIT_SECONDS,
    LONGEST_WAIT_SECONDS,
    MAX_RETRIES,
    SECONDS_BETWEEN_REQUESTS,
    TORONTO_API_BASE,
    USER_AGENT,
    PoliteClient,
    PortalUnreachableError,
    ResponseTooLargeError,
    build_http_client,
    seconds_requested,
)
from tests.harness.fake_portal import Handler


class Recorder:
    """Collect what a client under test sends, waits for and logs."""

    def __init__(self, handler: Handler) -> None:
        self.requests: list[httpx2.Request] = []
        self.sleeps: list[float] = []
        self.log: list[dict[str, object]] = []
        self._handler = handler
        http = httpx2.Client(transport=httpx2.MockTransport(self._handle))
        self.client = PoliteClient(http, sleep=self.sleeps.append, on_request=self.log.append)

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self._handler(request)


def answers(*responses: httpx2.Response | Exception) -> Handler:
    """Return a handler that gives each response in turn."""
    remaining = list(responses)

    def handle(_request: httpx2.Request) -> httpx2.Response:
        response = remaining.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    return handle


def test_a_call_is_a_get_to_the_action_address_with_its_parameters() -> None:
    recorder = Recorder(answers(httpx2.Response(200, content=b"{}")))

    reply = recorder.client.get("package_search", {"rows": 100, "sort": "name asc"})

    (request,) = recorder.requests
    assert request.method == "GET"
    assert str(request.url.copy_with(query=None)) == f"{TORONTO_API_BASE}/package_search"
    assert dict(request.url.params) == {"rows": "100", "sort": "name asc"}
    assert (reply.status, reply.body) == (200, b"{}")
    assert recorder.sleeps == []


def test_the_client_names_the_project_and_follows_no_redirect() -> None:
    with build_http_client() as http:
        assert http.headers["user-agent"] == USER_AGENT == "ckan-reader-mcp snapshot recorder"
        assert http.follow_redirects is False
        assert http.trust_env is False


def test_a_redirect_is_returned_and_not_followed() -> None:
    redirect = httpx2.Response(302, headers={"location": "https://elsewhere.example/"})
    recorder = Recorder(answers(redirect))

    assert recorder.client.get("package_search", {}).status == 302
    assert len(recorder.requests) == 1


def test_requests_after_the_first_wait_their_turn() -> None:
    recorder = Recorder(answers(*(httpx2.Response(200) for _ in range(3))))

    for _ in range(3):
        recorder.client.get("status_show", {})

    assert recorder.sleeps == [SECONDS_BETWEEN_REQUESTS, SECONDS_BETWEEN_REQUESTS]


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_a_busy_portal_is_asked_again_after_a_growing_wait(status: int) -> None:
    recorder = Recorder(
        answers(httpx2.Response(status), httpx2.Response(status), httpx2.Response(200))
    )

    assert recorder.client.get("status_show", {}).status == 200
    assert recorder.sleeps == [FIRST_RETRY_WAIT_SECONDS, FIRST_RETRY_WAIT_SECONDS * 3]
    assert [entry["status"] for entry in recorder.log] == [status, status, 200]


def test_the_wait_the_portal_asks_for_is_honoured_up_to_a_limit() -> None:
    recorder = Recorder(
        answers(
            httpx2.Response(429, headers={"retry-after": "30"}),
            httpx2.Response(429, headers={"retry-after": "86400"}),
            httpx2.Response(200),
        )
    )

    recorder.client.get("status_show", {})

    assert recorder.sleeps == [30.0, LONGEST_WAIT_SECONDS]


def test_a_portal_that_stays_busy_is_given_up_on_and_its_last_answer_returned() -> None:
    recorder = Recorder(answers(*(httpx2.Response(503) for _ in range(MAX_RETRIES + 1))))

    assert recorder.client.get("status_show", {}).status == 503
    assert len(recorder.requests) == MAX_RETRIES + 1


@pytest.mark.parametrize("status", [400, 404, 409])
def test_a_refusal_is_not_retried(status: int) -> None:
    recorder = Recorder(answers(httpx2.Response(status)))

    assert recorder.client.get("status_show", {}).status == status
    assert len(recorder.requests) == 1


def test_a_portal_that_never_answers_raises_after_every_retry() -> None:
    failures = [httpx2.ConnectTimeout("no answer") for _ in range(MAX_RETRIES + 1)]
    recorder = Recorder(answers(*failures))

    with pytest.raises(PortalUnreachableError, match="status_show: no answer after 4 attempts"):
        recorder.client.get("status_show", {})
    assert len(recorder.sleeps) == MAX_RETRIES
    assert [entry["status"] for entry in recorder.log] == [None] * (MAX_RETRIES + 1)


def test_a_dropped_connection_is_retried() -> None:
    recorder = Recorder(answers(httpx2.ReadError("dropped"), httpx2.Response(200)))

    assert recorder.client.get("status_show", {}).status == 200


def test_an_oversized_answer_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(polite_client, "MAX_RESPONSE_BYTES", 10)
    recorder = Recorder(answers(httpx2.Response(200, content=b"x" * 11)))

    with pytest.raises(ResponseTooLargeError):
        recorder.client.get("status_show", {})


@pytest.mark.parametrize("action", ["", "../admin", "package_search?x=1", "Package", "a/b"])
def test_only_a_plain_action_name_is_accepted(action: str) -> None:
    recorder = Recorder(answers())

    with pytest.raises(ValueError, match="not an action name"):
        recorder.client.get(action, {})
    assert recorder.requests == []


def test_a_portal_without_https_is_refused() -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        PoliteClient(httpx2.Client(), api_base="http://portal.example/api/3/action")


@pytest.mark.parametrize(
    ("header", "seconds"),
    [(None, 0.0), ("7", 7.0), (" 12 ", 12.0), ("Wed, 21 Oct 2026 07:28:00 GMT", 0.0), ("-1", 0.0)],
)
def test_retry_after_is_read_only_as_whole_seconds(header: str | None, seconds: float) -> None:
    assert seconds_requested(header) == seconds
