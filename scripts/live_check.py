"""Ask the live portals one question through all five tools, to see that they still answer.

Usage: python -m scripts.live_check [toronto] [canada]

The tests run against recorded answers, so they do not notice when a portal
changes. This command does. It only reads, and it is slow on purpose: requests
to Toronto's portal start a second apart, and those to Canada's 20 seconds, the
delay its robots.txt asks for. Run it by hand and never from CI.
"""

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from typing import Any

import anyio
from mcp import Client
from mcp.types import TextContent

from ckan_reader_mcp.config import BUILT_IN_PORTALS, CANADA, TORONTO, PortalSettings
from ckan_reader_mcp.server import build_server
from ckan_reader_mcp.upstream.cache import AnswerCache
from ckan_reader_mcp.upstream.ckan import CkanClient
from ckan_reader_mcp.upstream.portal import Portal, PortalReply
from ckan_reader_mcp.upstream.transport import LivePortal, build_http_client

SECONDS_BETWEEN_REQUESTS = {TORONTO.key: 1.0, CANADA.key: 20.0}
# Words that find a dataset with a table on each portal.
WORDS = {TORONTO.key: "parks drinking water", CANADA.key: "food recalls"}


class LiveCheckError(Exception):
    """A portal, or the server over it, did not answer as expected."""


class PacedPortal:
    """A portal that is asked only so often, and counts how often it was."""

    def __init__(self, portal: Portal, pause: float) -> None:
        self._portal = portal
        self._pause = pause
        self.requests = 0

    async def get(self, action: str, params: Mapping[str, str]) -> PortalReply:
        """Wait, unless this is the first request, and pass it on."""
        if self.requests:
            await anyio.sleep(self._pause)
        self.requests += 1
        return await self._portal.get(action, params)


def expect(is_so: bool, otherwise: str) -> None:
    """Stop the check if something is not as it should be."""
    if not is_so:
        raise LiveCheckError(otherwise)


async def ask(client: Client, tool: str, **arguments: Any) -> dict[str, Any]:
    """Call a tool and return its result, which must not be an error."""
    result = await client.call_tool(tool, arguments)
    (block,) = result.content
    text = block.text if isinstance(block, TextContent) else ""
    expect(not result.is_error, f"{tool}: {text}")
    return dict(json.loads(text))


async def check(client: Client, settings: PortalSettings, words: str) -> str:
    """Go from a search to a count, and return a line on what was found."""
    found = await ask(client, "search_datasets", query=words, limit=10)
    with_table = [each for each in found["datasets"] if each["tables"]]
    expect(bool(with_table), "the search found no dataset with a table")
    dataset = await ask(client, "get_dataset", dataset_id=with_table[0]["dataset_id"])
    expect(bool(dataset["tables"]), "the dataset lists no table")
    page = settings.page_of(dataset["dataset_id"])
    expect(dataset["source"]["page"] == page, "the result names another page")
    table = dataset["tables"][0]["table_id"]
    described = await ask(client, "describe_table", table_id=table)
    expect(bool(described["columns"]), "the table has no columns")
    rows = await ask(client, "query_table", table_id=table, limit=1)
    counted = await ask(client, "aggregate_table", table_id=table, operation="count")
    expect(described["rows"] == rows["total"] == counted["value"], "the row counts differ")
    return (
        f"{found['total']} datasets for {words!r}; {len(described['columns'])} columns and "
        f"{counted['value']} rows in the first table of {page}"
    )


async def check_live(settings: PortalSettings) -> str:
    """Check one live portal at its own pace."""
    async with build_http_client(settings) as http:
        portal = PacedPortal(LivePortal(settings, http), SECONDS_BETWEEN_REQUESTS[settings.key])
        server = build_server({settings.key: CkanClient(settings, portal, AnswerCache())})
        async with Client(server) as client:
            said = await check(client, settings, WORDS[settings.key])
    return f"{said} ({portal.requests} requests)"


def main(argv: Sequence[str] | None = None) -> int:
    """Check the portals named, or both."""
    portals = {settings.key: settings for settings in BUILT_IN_PORTALS}
    parser = argparse.ArgumentParser(description="Ask the live portals one question each.")
    parser.add_argument("portals", nargs="*", metavar="PORTAL", help=", ".join(portals))
    chosen = parser.parse_args(argv).portals or list(portals)
    if unknown := set(chosen) - portals.keys():
        parser.error(f"unknown portal: {', '.join(sorted(unknown))}")
    has_failed = False
    for name in chosen:
        try:
            print(f"{name}: ok, {anyio.run(check_live, portals[name])}", flush=True)
        except LiveCheckError as error:
            has_failed = True
            print(f"{name}: FAILED, {error}", flush=True)
    return int(has_failed)


if __name__ == "__main__":
    sys.exit(main())
