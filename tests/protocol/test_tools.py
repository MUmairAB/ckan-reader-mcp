"""What the five tools accept and how they refuse, as a client sees it."""

import json
import logging
from collections.abc import Mapping
from typing import Any

import anyio
import pytest
from mcp import Client
from mcp.types import CallToolResult, TextContent

from ckan_reader_mcp import tools
from ckan_reader_mcp.config import CANADA, TORONTO
from ckan_reader_mcp.server import build_server
from ckan_reader_mcp.upstream.ckan import CkanClient
from ckan_reader_mcp.upstream.portal import PortalReply
from tests.support.portals import TABLE, SayingPortal, said
from tests.support.recorded_answers import toronto_server

pytestmark = pytest.mark.anyio
MEETINGS = "947a2b82-4062-4f82-a29c-ae55665d95e7"
MARK = "marker-7f3a91"


def text_of(result: CallToolResult) -> str:
    (block,) = result.content
    assert isinstance(block, TextContent)
    return block.text


async def call(tool: str, arguments: Mapping[str, Any]) -> CallToolResult:
    async with Client(toronto_server()) as client:
        return await client.call_tool(tool, dict(arguments))


async def refusal(tool: str, arguments: Mapping[str, Any]) -> str:
    """Return what a failed call says after the words the SDK puts before it."""
    result = await call(tool, arguments)
    prefix = f"Error executing tool {tool}: "
    assert result.is_error is True
    assert result.structured_content is None
    assert text_of(result).startswith(prefix)
    return text_of(result).removeprefix(prefix)


async def test_every_parameter_is_described_in_a_flat_schema() -> None:
    """Many clients and small models cannot follow a reference to another part of a schema."""
    async with Client(toronto_server()) as client:
        listed = (await client.list_tools()).tools

    for tool in listed:
        assert set(tool.input_schema) == {"type", "properties", "required"}
        for name, parameter in tool.input_schema["properties"].items():
            assert parameter["description"].endswith("."), name
            assert parameter["type"] in ("string", "integer", "boolean", "array", "object")
            assert parameter.get("default", 0) is not None
            assert parameter.keys().isdisjoint({"$ref", "anyOf", "title"})
        assert tool.input_schema["properties"]["portal"]["enum"] == ["toronto"]


async def test_the_listing_states_what_can_be_left_out_and_every_bound() -> None:
    """The SDK does not enforce these, so nothing but this test would notice a wrong one."""
    offset = {"default": 0, "minimum": 0}
    portal = {"default": "toronto", "enum": ["toronto"]}
    async with Client(toronto_server()) as client:
        listed = (await client.list_tools()).tools

    stated = {
        tool.name: {
            name: {
                key: value for key, value in schema.items() if key not in ("type", "description")
            }
            for name, schema in tool.input_schema["properties"].items()
        }
        for tool in listed
    }

    assert stated == {
        "search_datasets": {
            "query": {},
            "limit": {"default": 5, "minimum": 1, "maximum": 10},
            "offset": offset,
            "portal": portal,
        },
        "get_dataset": {"dataset_id": {}, "offset": offset, "portal": portal},
        "describe_table": {"table_id": {}, "offset": offset, "portal": portal},
        "query_table": {
            "table_id": {},
            "filters": {},
            "search": {},
            "columns": {"items": {"type": "string"}},
            "sort_by": {},
            "descending": {"default": False},
            "limit": {"default": 10, "minimum": 0, "maximum": 50},
            "offset": offset,
            "portal": portal,
        },
        "aggregate_table": {
            "table_id": {},
            "operation": {"enum": ["count", "sum", "average", "minimum", "maximum"]},
            "column": {},
            "group_by": {},
            "filters": {},
            "top": {"default": 10, "minimum": 1, "maximum": 50},
            "offset": offset,
            "portal": portal,
        },
    }
    assert {tool.name: tool.input_schema["required"] for tool in listed} == {
        "search_datasets": ["query"],
        "get_dataset": ["dataset_id"],
        "describe_table": ["table_id"],
        "query_table": ["table_id"],
        "aggregate_table": ["table_id", "operation"],
    }


@pytest.mark.parametrize(("length", "shown"), [(40, "x" * 40), (41, "one argument")])
async def test_a_long_name_of_an_unknown_argument_is_not_repeated(length: int, shown: str) -> None:
    said_so = await refusal("query_table", {"table_id": MEETINGS, "x" * length: 1})

    assert said_so.startswith(f"{shown}: this tool has no argument with that name.")


@pytest.mark.parametrize(
    ("tool", "arguments", "argument"),
    [
        ("search_datasets", {}, "query"),
        ("search_datasets", {"query": None}, "query"),
        ("search_datasets", {"query": ""}, "query"),
        ("search_datasets", {"query": ["parks"]}, "query"),
        ("search_datasets", {"query": 1.5}, "query"),
        ("search_datasets", {"query": True}, "query"),
        ("search_datasets", {"query": "x" * 201}, "query"),
        ("search_datasets", {"query": "parks", "limit": 0}, "limit"),
        ("search_datasets", {"query": "parks", "limit": 11}, "limit"),
        ("search_datasets", {"query": "parks", "limit": "many"}, "limit"),
        ("search_datasets", {"query": "parks", "offset": -1}, "offset"),
        ("search_datasets", {"query": "parks", "portal": "https://data.example.org"}, "portal"),
        ("get_dataset", {}, "dataset_id"),
        ("get_dataset", {"dataset_id": "../../etc/passwd"}, "dataset_id"),
        ("get_dataset", {"dataset_id": "no-such-dataset"}, "dataset_id"),
        ("get_dataset", {"dataset_id": "parks", "offset": 1.5}, "offset"),
        ("describe_table", {}, "table_id"),
        ("describe_table", {"table_id": "Meetings"}, "table_id"),
        ("describe_table", {"table_id": TABLE}, "table_id"),
        ("describe_table", {"table_id": MEETINGS, "offset": "x"}, "offset"),
        ("query_table", {}, "table_id"),
        ("query_table", {"table_id": MEETINGS, "limit": 51}, "limit"),
        ("query_table", {"table_id": MEETINGS, "limit": -1}, "limit"),
        ("query_table", {"table_id": MEETINGS, "filters": "Term"}, "filters"),
        ("query_table", {"table_id": MEETINGS, "filters": {"Nowhere": 1}}, "filters"),
        ("query_table", {"table_id": MEETINGS, "columns": ["Nowhere"]}, "columns"),
        ("query_table", {"table_id": MEETINGS, "sort_by": "Nowhere"}, "sort_by"),
        ("query_table", {"table_id": MEETINGS, "descending": "down"}, "descending"),
        ("query_table", {"table_id": MEETINGS, "search": {"Term": "x"}}, "search"),
        ("aggregate_table", {"operation": "count"}, "table_id"),
        ("aggregate_table", {"table_id": MEETINGS}, "operation"),
        ("aggregate_table", {"table_id": MEETINGS, "operation": "median"}, "operation"),
        ("aggregate_table", {"table_id": MEETINGS, "operation": "sum"}, "column"),
        ("aggregate_table", {"table_id": MEETINGS, "operation": "count", "top": 51}, "top"),
        (
            "aggregate_table",
            {"table_id": MEETINGS, "operation": "count", "group_by": "Nowhere"},
            "group_by",
        ),
        ("query_table", {"table_id": MEETINGS, "where": "x"}, "where"),
        ("query_table", {"table_id": MEETINGS, "<b>no name</b>": "x"}, "one argument"),
    ],
)
async def test_a_call_that_cannot_be_used_names_the_argument(
    tool: str, arguments: dict[str, Any], argument: str
) -> None:
    said_so = await refusal(tool, arguments)

    assert said_so.startswith(f"{argument}: ")
    assert "\n" not in said_so
    assert "http" not in said_so
    assert "<b>" not in said_so


async def test_a_missing_argument_says_where_to_get_it() -> None:
    assert await refusal("query_table", {}) == "table_id: is needed. A table_id from get_dataset."


async def test_an_unknown_argument_lists_the_ones_there_are() -> None:
    """The SDK drops it without a word, and the answer would be one to another question."""
    said_so = await refusal("get_dataset", {"dataset_id": "parks", "rows": 5})

    assert said_so.endswith("It takes dataset_id, offset, portal.")


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("search_datasets", {"query": "parks", "limit": 1}),
        ("search_datasets", {"query": "parks", "limit": 10, "offset": 10_000_000}),
        ("search_datasets", {"query": 2020}),
        ("query_table", {"table_id": MEETINGS, "limit": 0}),
        ("query_table", {"table_id": MEETINGS, "limit": 50}),
        ("query_table", {"table_id": MEETINGS, "limit": "3", "descending": "true"}),
        ("query_table", {"table_id": MEETINGS.upper(), "filters": {}, "columns": []}),
        ("aggregate_table", {"table_id": MEETINGS, "operation": "count", "top": 1}),
        ("aggregate_table", {"table_id": MEETINGS, "operation": "count", "top": 50}),
    ],
)
async def test_arguments_at_their_bounds_are_accepted(tool: str, arguments: dict[str, Any]) -> None:
    result = await call(tool, arguments)

    assert result.is_error is False, text_of(result)


async def test_an_argument_that_is_null_counts_as_not_given() -> None:
    """Models send null for what they leave out."""
    optional = ("filters", "search", "columns", "sort_by", "descending", "limit", "offset")

    result = await call("query_table", {"table_id": MEETINGS} | dict.fromkeys(optional))

    assert text_of(result) == text_of(await call("query_table", {"table_id": MEETINGS}))


async def test_filters_and_groups_reach_the_calculation() -> None:
    per_body = {"table_id": MEETINGS, "operation": "count", "group_by": "Decision Body"}
    everything = (await call("aggregate_table", per_body)).structured_content
    assert everything is not None
    first = everything["groups"][0]

    only_first = {"filters": {"Decision Body": first["group"]}}
    chosen = await call("aggregate_table", per_body | only_first)

    assert chosen.structured_content is not None
    assert everything["group_count"] > 1
    assert chosen.structured_content["groups"] == [first]


async def test_the_word_null_is_searched_for_like_any_other() -> None:
    """The SDK would read it as JSON, and every row would match."""
    result = await call("query_table", {"table_id": MEETINGS, "search": "null"})

    assert result.structured_content is not None
    assert result.structured_content["total"] == 0


async def test_filters_and_columns_written_as_text_are_read() -> None:
    """Some clients send lists and objects that way."""
    first = (await call("query_table", {"table_id": MEETINGS, "limit": 1})).structured_content
    assert first is not None
    as_objects = {"filters": {"Term": first["rows"][0]["Term"]}, "columns": ["Term"]}
    as_text = {name: json.dumps(value) for name, value in as_objects.items()}

    result = await call("query_table", {"table_id": MEETINGS} | as_text)

    assert result.structured_content is not None
    assert result.structured_content["total"] > 0
    assert text_of(result) == text_of(
        await call("query_table", {"table_id": MEETINGS} | as_objects)
    )


async def test_a_call_goes_to_the_portal_it_names_and_to_the_first_one_otherwise() -> None:
    none_found = said({"count": 0, "results": []})
    portals = {each.key: SayingPortal(package_search=none_found) for each in (TORONTO, CANADA)}
    server = build_server(
        {each.key: CkanClient(each, portals[each.key]) for each in (TORONTO, CANADA)}
    )

    async with Client(server) as client:
        listed = (await client.list_tools()).tools
        named = await client.call_tool("search_datasets", {"query": "b", "portal": "canada"})
        unnamed = await client.call_tool("search_datasets", {"query": "a"})

    choice = listed[0].input_schema["properties"]["portal"]
    assert (choice["enum"], choice["default"]) == (["toronto", "canada"], "toronto")
    assert [params["q"] for _, params in portals["canada"].asked] == ["b"]
    assert [params["q"] for _, params in portals["toronto"].asked] == ["a"]
    assert '"portal":"Government of Canada Open Data"' in text_of(named)
    assert '"portal":"City of Toronto Open Data"' in text_of(unnamed)


async def test_a_call_that_takes_too_long_in_all_is_given_up_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class SilentPortal:
        async def get(self, action: str, params: Mapping[str, str]) -> PortalReply:
            await anyio.sleep_forever()
            raise AssertionError("not reached")

    monkeypatch.setattr(tools, "CALL_SECONDS", 0.05)
    async with Client(build_server({"toronto": CkanClient(TORONTO, SilentPortal())})) as client:
        result = await client.call_tool("search_datasets", {"query": "parks"})

    assert result.is_error is True
    assert "did not answer in time" in text_of(result)


async def test_the_log_of_a_failed_call_holds_no_argument_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)

    await refusal("search_datasets", {"query": "parks", "limit": MARK})
    await refusal("query_table", {"table_id": MEETINGS, "filters": {MARK: MARK}})
    await refusal("query_table", {"table_id": MEETINGS, "columns": [MARK]})

    assert "search_datasets" in caplog.text
    assert MARK not in caplog.text
