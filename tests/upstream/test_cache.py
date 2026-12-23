"""Recent answers are repeated from memory, within a time and a size."""

from collections.abc import Mapping
from datetime import UTC, datetime

import pytest

from ckan_reader_mcp.upstream import cache
from ckan_reader_mcp.upstream.cache import LIFETIME_SECONDS, CachedPortal
from ckan_reader_mcp.upstream.portal import PortalReply

pytestmark = pytest.mark.anyio


class Counting:
    """A portal whose every answer is new, with a clock beside it."""

    def __init__(self, status: int = 200) -> None:
        self.asked: list[Mapping[str, str]] = []
        self.now = 0.0
        self.status = status
        self.cached = CachedPortal(self, clock=lambda: self.now)

    async def get(self, action: str, params: Mapping[str, str]) -> PortalReply:
        self.asked.append({"action": action, **params})
        body = f"{len(self.asked):010d}".encode()
        return PortalReply(self.status, "text/plain", body, datetime(2026, 1, 1, tzinfo=UTC))


async def test_the_same_request_is_answered_once_whatever_the_order_of_parameters() -> None:
    portal = Counting()

    first = await portal.cached.get("a", {"x": "1", "y": "2"})
    second = await portal.cached.get("a", {"y": "2", "x": "1"})

    assert first is second
    assert len(portal.asked) == 1


async def test_another_action_or_value_is_another_request() -> None:
    portal = Counting()

    for action, params in [("a", {"x": "1"}), ("b", {"x": "1"}), ("a", {"x": "2"}), ("a", {})]:
        await portal.cached.get(action, params)

    assert len(portal.asked) == 4


async def test_an_answer_is_asked_for_again_when_its_time_is_over() -> None:
    portal = Counting()

    await portal.cached.get("a", {})
    portal.now = LIFETIME_SECONDS - 1
    await portal.cached.get("a", {})
    assert len(portal.asked) == 1
    portal.now = LIFETIME_SECONDS
    await portal.cached.get("a", {})
    assert len(portal.asked) == 2


@pytest.mark.parametrize("status", [404, 409, 500])
async def test_a_refusal_or_failure_is_not_kept(status: int) -> None:
    portal = Counting(status)

    await portal.cached.get("a", {})
    await portal.cached.get("a", {})

    assert len(portal.asked) == 2


async def test_the_answer_used_longest_ago_makes_room(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cache, "MAX_KEPT_BYTES", 25)
    portal = Counting()

    await portal.cached.get("a", {})
    await portal.cached.get("b", {})
    await portal.cached.get("a", {})
    await portal.cached.get("c", {})  # 30 bytes in all: b has to go
    assert len(portal.asked) == 3

    await portal.cached.get("a", {})
    await portal.cached.get("c", {})
    assert len(portal.asked) == 3
    await portal.cached.get("b", {})
    assert len(portal.asked) == 4


async def test_an_answer_too_large_to_keep_is_still_given(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cache, "MAX_KEPT_BYTES", 5)
    portal = Counting()

    assert (await portal.cached.get("a", {})).body == b"0000000001"
    assert (await portal.cached.get("a", {})).body == b"0000000002"
