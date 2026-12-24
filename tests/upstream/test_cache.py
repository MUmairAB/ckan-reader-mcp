"""Answers are kept for a while, within a time and a size, and only those that could be read."""

from collections.abc import Mapping
from datetime import UTC, datetime

import pytest

from ckan_reader_mcp.config import CANADA, TORONTO
from ckan_reader_mcp.errors import ReaderError
from ckan_reader_mcp.upstream import cache
from ckan_reader_mcp.upstream.cache import LIFETIME_SECONDS, AnswerCache
from ckan_reader_mcp.upstream.ckan import CkanClient, NotAtPortalError, RowQuery
from ckan_reader_mcp.upstream.portal import PortalReply
from tests.support.portals import RETRIEVED, TABLE, SayingPortal, said

MOMENT = datetime(2026, 1, 1, tzinfo=UTC)
ROWS = {"fields": [{"id": "A", "type": "text"}], "records": [{"A": "x"}], "total": 1}


class Clock:
    """A clock that is set by hand."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def ten_bytes(text: str = "") -> PortalReply:
    return PortalReply(200, "text/plain", text.ljust(10).encode(), MOMENT)


def test_an_answer_is_found_whatever_the_order_of_parameters() -> None:
    answers = AnswerCache()
    reply = ten_bytes()

    answers.keep("p", "a", {"x": "1", "y": "2"}, reply)

    assert answers.find("p", "a", {"y": "2", "x": "1"}) is reply


@pytest.mark.parametrize(
    ("portal", "action", "params"),
    [("p", "b", {"x": "1"}), ("p", "a", {"x": "2"}), ("p", "a", {}), ("q", "a", {"x": "1"})],
)
def test_another_portal_action_or_value_is_another_request(
    portal: str, action: str, params: Mapping[str, str]
) -> None:
    answers = AnswerCache()

    answers.keep("p", "a", {"x": "1"}, ten_bytes())

    assert answers.find(portal, action, params) is None


def test_an_answer_is_dropped_when_its_time_is_over() -> None:
    clock = Clock()
    answers = AnswerCache(clock=clock)
    answers.keep("p", "a", {}, ten_bytes())

    clock.now = LIFETIME_SECONDS - 1
    assert answers.find("p", "a", {}) is not None
    clock.now = LIFETIME_SECONDS
    assert answers.find("p", "a", {}) is None


def test_the_answer_used_longest_ago_makes_room(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cache, "MAX_KEPT_BYTES", 25)
    answers = AnswerCache()

    answers.keep("p", "a", {}, ten_bytes())
    answers.keep("p", "b", {}, ten_bytes())
    answers.find("p", "a", {})
    answers.keep("p", "c", {}, ten_bytes())  # 30 bytes in all: b has to go

    assert [name for name in "abc" if answers.find("p", name, {})] == ["a", "c"]


def test_a_newer_answer_takes_the_place_of_the_older(monkeypatch: pytest.MonkeyPatch) -> None:
    """If the older one still counted, there would be no room for `b`."""
    monkeypatch.setattr(cache, "MAX_KEPT_BYTES", 25)
    answers = AnswerCache()
    newest = ten_bytes("newest")

    for reply in (ten_bytes(), ten_bytes(), newest):
        answers.keep("p", "a", {}, reply)
    answers.keep("p", "b", {}, ten_bytes())

    assert answers.find("p", "a", {}) is newest
    assert answers.find("p", "b", {}) is not None


def test_an_answer_that_is_too_large_is_not_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cache, "MAX_KEPT_BYTES", 9)
    answers = AnswerCache()

    answers.keep("p", "a", {}, ten_bytes())

    assert answers.find("p", "a", {}) is None


@pytest.mark.anyio
async def test_a_client_asks_its_portal_once_and_says_what_it_kept() -> None:
    portal = SayingPortal(datastore_search=said(ROWS))
    client = CkanClient(TORONTO, portal, AnswerCache())
    query = RowQuery(TABLE, limit=1)

    first, second = await client.rows(query), await client.rows(query)

    assert len(portal.asked) == 1
    assert (first.was_kept, second.was_kept) == (False, True)
    assert first.value == second.value
    assert second.retrieved_at == RETRIEVED
    assert first.size == second.size == len(said(ROWS).body)


@pytest.mark.anyio
async def test_two_portals_that_share_a_cache_are_told_apart() -> None:
    answers = AnswerCache()
    query = RowQuery(TABLE, limit=1)
    totals = {}

    for total, settings in enumerate((TORONTO, CANADA), start=1):
        portal = SayingPortal(datastore_search=said(ROWS | {"total": total}))
        client = CkanClient(settings, portal, answers)
        for _ in range(2):
            totals[settings.key] = (await client.rows(query)).value.total
        assert len(portal.asked) == 1

    assert totals == {"toronto": 1, "canada": 2}


@pytest.mark.anyio
async def test_a_client_can_ask_past_what_it_kept() -> None:
    portal = SayingPortal(datastore_search=said(ROWS))
    client = CkanClient(TORONTO, portal, AnswerCache())
    query = RowQuery(TABLE, limit=1)

    await client.rows(query)
    answer = await client.rows(query, fresh=True)

    assert len(portal.asked) == 2
    assert not answer.was_kept


@pytest.mark.anyio
@pytest.mark.parametrize(
    "bad",
    [
        said(None, 404),
        said(None, 409),
        said(None, 500),
        PortalReply(200, "text/html", b"<html>Down for maintenance</html>", RETRIEVED),
        said({"fields": []}),
    ],
    ids=["not found", "refused", "failed", "a page", "another form"],
)
async def test_only_an_answer_that_could_be_read_is_kept(bad: PortalReply) -> None:
    """A portal's maintenance page, sent as a success, must not outlast the maintenance."""
    replies = [bad, said(ROWS)]
    client = CkanClient(
        TORONTO, SayingPortal(datastore_search=lambda _params: replies.pop(0)), AnswerCache()
    )
    query = RowQuery(TABLE, limit=1)

    with pytest.raises((ReaderError, NotAtPortalError)):
        await client.rows(query)

    assert (await client.rows(query)).value.total == 1
