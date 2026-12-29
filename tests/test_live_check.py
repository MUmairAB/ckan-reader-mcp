"""The check of the live portals works, tried here on the recorded one."""

import pytest
from mcp import Client

from ckan_reader_mcp.config import TORONTO
from ckan_reader_mcp.server import build_server
from ckan_reader_mcp.upstream.ckan import CkanClient
from scripts import live_check
from scripts.live_check import LiveCheckError, PacedPortal, check
from tests.support.recorded_answers import toronto_portal, toronto_server

pytestmark = pytest.mark.anyio


async def test_a_portal_that_answers_passes() -> None:
    async with Client(toronto_server()) as client:
        said = await check(client, TORONTO, live_check.WORDS["toronto"])

    assert "15 columns and 802 rows" in said
    assert TORONTO.page_of("parks-drinking-fountains") in said


async def test_a_search_without_a_table_and_a_refused_call_fail() -> None:
    async with Client(toronto_server()) as client:
        with pytest.raises(LiveCheckError, match="no dataset with a table"):
            await check(client, TORONTO, "zeppelin")
        with pytest.raises(LiveCheckError, match="search_datasets: "):
            await check(client, TORONTO, "")


async def test_requests_are_held_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []

    async def note(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr(live_check.anyio, "sleep", note)
    portal = PacedPortal(toronto_portal(), 20.0)
    async with Client(build_server({"toronto": CkanClient(TORONTO, portal)})) as client:
        await check(client, TORONTO, live_check.WORDS["toronto"])

    assert portal.requests > 1
    assert waits == [20.0] * (portal.requests - 1)


def test_a_failed_check_is_told_by_the_exit_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def fails(_: object) -> str:
        raise LiveCheckError("the row counts differ")

    monkeypatch.setattr(live_check, "check_live", fails)

    assert live_check.main(["canada"]) == 1
    assert capsys.readouterr().out == "canada: FAILED, the row counts differ\n"


def test_an_unknown_portal_is_refused() -> None:
    with pytest.raises(SystemExit):
        live_check.main(["ottawa"])
