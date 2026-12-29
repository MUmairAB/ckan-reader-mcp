"""The limits a reader is told are the ones the code has."""

import re

import anyio
import pytest

from ckan_reader_mcp import aggregate, bounds, catalog, tables, tools
from ckan_reader_mcp.config import BUILT_IN_PORTALS
from ckan_reader_mcp.upstream import cache, connection, transport
from eval.harness import agent
from tests.support.raw_requests import CURRENT_REVISION, HANDSHAKE_REVISION
from tests.support.recorded_answers import PROJECT_ROOT, toronto_server

MIB = 1024 * 1024
PAGE = (PROJECT_ROOT / "docs" / "upstream.md").read_text(encoding="utf-8")
ARCHITECTURE = (PROJECT_ROOT / "docs" / "architecture.md").read_text(encoding="utf-8")
README = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "stated",
    [
        f"at most {transport.MAX_REDIRECTS}, only to the same host",
        f"{transport.CONNECT_SECONDS:.0f} seconds to connect to an address and "
        f"{transport.CONNECT_SECONDS:.0f} more to agree on encryption",
        f"at most {connection.MOST_ADDRESSES} of a host are tried",
        f"{transport.READ_SECONDS:.0f} between two parts of an answer",
        f"{transport.TOTAL_SECONDS:.0f} for a request with everything it leads to",
        f"{transport.MAX_RESPONSE_BYTES // MIB} MiB, before and after decompression",
        f"at most {aggregate.SCAN_BYTES // MIB} MiB for one calculation",
        f"at most {transport.MAX_RETRIES}, after status 429 or 5xx",
        f"followed up to {transport.LONGEST_WAIT_SECONDS:.0f} seconds",
        f"at most {transport.CONCURRENT_REQUESTS} requests at a time",
        f"at least {transport.SECONDS_BETWEEN_REQUESTS} seconds apart",
        f"for {cache.LIFETIME_SECONDS / 60:.0f} minutes, up to {cache.MAX_KEPT_BYTES // MIB} MiB",
        f"at most {bounds.RESULT_CHARACTERS:,} characters of JSON",
        f"| 1 to {catalog.MOST_DATASETS} |",
        f"| Summary of a dataset in a search | {catalog.SUMMARY_CHARACTERS} characters |",
        f"| Description of a dataset | {catalog.DESCRIPTION_CHARACTERS} characters |",
        f"| Columns listed per call | {tables.COLUMNS_LISTED} |",
        f"| 0 to {tables.MOST_ROWS}, fewer if they do not fit |",
        f"| {tables.CELL_CHARACTERS[0]} characters, less if no row would fit otherwise |",
        f"| 1 to {aggregate.MOST_GROUPS}, fewer if they do not fit |",
        f"| {aggregate.GROUP_CHARACTERS[0]} characters, less if no group would fit otherwise |",
        f"| {aggregate.SCAN_ROWS:,}, within {aggregate.SCAN_SECONDS:.0f} seconds |",
        f"not answered within {tools.CALL_SECONDS:.0f} seconds",
        *(f"`{portal.api_base}`" for portal in BUILT_IN_PORTALS),
        *(f"`{action}`" for action in sorted(transport.READ_ACTIONS)),
    ],
)
def test_a_limit_is_stated_as_it_is(stated: str) -> None:
    assert stated in PAGE


def test_the_readme_names_every_tool_and_the_room_for_a_result() -> None:
    listed = re.findall(r"^\| `(\w+)` \|", README, re.MULTILINE)

    assert listed == [tool.name for tool in anyio.run(toronto_server().list_tools)]
    assert f"at most {bounds.RESULT_CHARACTERS:,} characters" in README


@pytest.mark.parametrize(
    ("page", "stated"),
    [
        (
            ARCHITECTURE,
            f"A result is at most {bounds.RESULT_CHARACTERS:,} characters, an answer of a portal "
            f"at most {transport.MAX_RESPONSE_BYTES // MIB} MiB, and a call takes at most "
            f"{tools.CALL_SECONDS:.0f} seconds.",
        ),
        (ARCHITECTURE, f"If there are more than {aggregate.SCAN_ROWS:,}, it refuses"),
        (
            ARCHITECTURE,
            f"supports revision {CURRENT_REVISION} of the Model Context Protocol. Clients "
            f"that still open with `initialize` are served up to revision "
            f"{HANDSHAKE_REVISION}.",
        ),
        (
            README,
            f"supports revision {CURRENT_REVISION} of the protocol, and clients that still "
            f"open with `initialize`, up to revision {HANDSHAKE_REVISION}.",
        ),
        (
            README,
            f"a description at {catalog.DESCRIPTION_CHARACTERS} characters and a cell at "
            f"{tables.CELL_CHARACTERS[0]}",
        ),
        (README, f"A calculation reads at most {aggregate.SCAN_ROWS:,} rows."),
    ],
)
def test_the_other_pages_state_the_same_limits(page: str, stated: str) -> None:
    assert stated in page


def test_the_size_of_canadas_catalogue_is_told_the_same_way_twice() -> None:
    said = "Canada's catalogue had 6,491 tables for its 48,596 datasets on 20 December 2026"

    assert said in README
    assert said in PAGE


def test_the_designed_tools_get_no_more_room_than_the_baseline() -> None:
    assert bounds.RESULT_CHARACTERS == agent.RESULT_CHARACTERS
