"""The check of the live portals works, tried here on the recorded one."""

from collections.abc import Callable
from functools import partial
from typing import Any

import httpx2
import pytest
from mcp import Client

from ckan_reader_mcp.config import CANADA, TORONTO, PortalSettings
from scripts import live_check
from scripts.live_check import LiveCheckError, check, check_live
from tests.support.recorded_answers import toronto_portal, toronto_server
from tests.support.side_effects import noted_side_effects
from tests.support.unread import arriving

WORDS = live_check.WORDS[TORONTO.key]


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Keep the waits between requests instead of waiting."""
    kept: list[float] = []

    async def note(seconds: float) -> None:
        kept.append(seconds)

    async def pass_over(_seconds: float) -> None:
        """Skip the waits the server has of its own; its tests are elsewhere."""

    monkeypatch.setattr(live_check.anyio, "sleep", note)
    monkeypatch.setattr(live_check, "LivePortal", partial(live_check.LivePortal, sleep=pass_over))
    return kept


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[httpx2.Request]:
    """Put the recorded portal behind the HTTP client and keep what it is asked.

    The third request fails, as a busy portal's may, and has to be repeated.
    """
    requests: list[httpx2.Request] = []

    async def answer(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        if len(requests) == 3:
            return httpx2.Response(503)
        action = request.url.path.rpartition("/")[2]
        reply = await toronto_portal().get(action, dict(request.url.params))
        return arriving(
            reply.body, status=reply.status, headers={"content-type": reply.content_type}
        )

    def build(_settings: PortalSettings) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(transport=httpx2.MockTransport(answer))

    monkeypatch.setattr(live_check, "build_http_client", build)
    monkeypatch.setitem(live_check.WORDS, CANADA.key, WORDS)
    return requests


@pytest.mark.anyio
@pytest.mark.parametrize(("settings", "pause"), [(TORONTO, 1.0), (CANADA, 20.0)])
async def test_every_request_waits_its_turn_also_a_repeated_one(
    settings: PortalSettings, pause: float, waits: list[float], asked: list[httpx2.Request]
) -> None:
    with noted_side_effects() as noted:
        said = await check_live(settings)

    assert "15 columns and 802 rows" in said
    assert settings.page_of("parks-drinking-fountains") in said
    assert said.endswith(f"({len(asked)} requests)")
    assert asked[2].url == asked[3].url
    assert {request.url.host for request in asked} == {settings.host}
    assert waits == [pause] * (len(asked) - 1)
    assert noted == []


@pytest.mark.anyio
async def test_a_search_without_a_table_and_a_refused_call_fail() -> None:
    async with Client(toronto_server()) as client:
        with pytest.raises(LiveCheckError, match="no dataset with a table"):
            await check(client, TORONTO, "zeppelin")
        with pytest.raises(LiveCheckError, match="search_datasets: "):
            await check(client, TORONTO, "")


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "change", "reason"),
    [
        ("get_dataset", lambda told: told["source"].update(page="https://x.example"), "page"),
        ("get_dataset", lambda told: told["tables"].clear(), "no table"),
        ("describe_table", lambda told: told["columns"].clear(), "no columns"),
        ("describe_table", lambda told: told.update(rows=801), "row counts differ"),
        ("query_table", lambda told: told.update(total=801), "row counts differ"),
        ("aggregate_table", lambda told: told.update(value=801), "row counts differ"),
    ],
)
async def test_a_result_that_does_not_fit_the_others_fails(
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    change: Callable[[dict[str, Any]], None],
    reason: str,
) -> None:
    ask = live_check.ask

    async def altered(client: Client, name: str, **arguments: Any) -> dict[str, Any]:
        told = await ask(client, name, **arguments)
        if name == tool:
            change(told)
        return told

    monkeypatch.setattr(live_check, "ask", altered)
    async with Client(toronto_server()) as client:
        with pytest.raises(LiveCheckError, match=reason):
            await check(client, TORONTO, WORDS)


def test_a_failed_check_is_told_by_the_exit_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def fails(_: object) -> str:
        raise LiveCheckError("the row counts differ")

    monkeypatch.setattr(live_check, "check_live", fails)

    assert live_check.main(["canada"]) == 1
    assert capsys.readouterr().out == "canada: FAILED, the row counts differ\n"


def test_both_portals_are_asked_if_none_is_named(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def passes(settings: PortalSettings) -> str:
        return settings.title

    monkeypatch.setattr(live_check, "check_live", passes)

    assert live_check.main([]) == 0
    assert capsys.readouterr().out == (
        f"toronto: ok, {TORONTO.title}\ncanada: ok, {CANADA.title}\n"
    )


def test_an_unknown_portal_is_refused() -> None:
    with pytest.raises(SystemExit):
        live_check.main(["ottawa"])
