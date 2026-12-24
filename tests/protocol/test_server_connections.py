"""The real server answers over every kind of connection a client can make."""

import json
from contextlib import AbstractAsyncContextManager
from typing import Any

import jsonschema
import pytest
from mcp import Client
from mcp.types import TextContent

from ckan_reader_mcp import __version__
from ckan_reader_mcp.bounds import RESULT_CHARACTERS
from ckan_reader_mcp.server import SERVER_NAME
from tests.support.connections import CONNECTIONS, connect
from tests.support.recorded_answers import SNAPSHOT_DIRECTORY, toronto_server

pytestmark = pytest.mark.anyio
TOOLS = {
    "search_datasets": ["query"],
    "get_dataset": ["dataset_id"],
    "describe_table": ["table_id"],
    "query_table": ["table_id"],
    "aggregate_table": ["table_id", "operation"],
}


def connected(connection: str) -> AbstractAsyncContextManager[Client]:
    """Connect to the server over the recorded portal; over stdio it is the real command."""
    return connect(
        connection, toronto_server, "ckan_reader_mcp", "--snapshot", str(SNAPSHOT_DIRECTORY)
    )


@pytest.mark.parametrize(("connection", "revision"), CONNECTIONS.items())
async def test_server_identifies_itself(connection: str, revision: str) -> None:
    async with connected(connection) as client:
        assert client.protocol_version == revision
        assert client.server_info is not None
        assert client.server_info.name == SERVER_NAME
        assert client.server_info.version == __version__


@pytest.mark.parametrize("connection", CONNECTIONS)
async def test_five_read_only_tools_are_listed(connection: str) -> None:
    async with connected(connection) as client:
        listed = (await client.list_tools()).tools

    assert {tool.name: tool.input_schema["required"] for tool in listed} == TOOLS
    for tool in listed:
        assert tool.title
        assert tool.description
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.open_world_hint is True
        assert tool.output_schema is not None
        assert {"notes", "source"} <= tool.output_schema["properties"].keys()


@pytest.mark.parametrize("connection", CONNECTIONS)
async def test_a_question_is_answered_from_search_to_figure(connection: str) -> None:
    """Every result is within its schema and is sent as text as well, whole and in bounds.

    Over stdio this is the real command, started with `--snapshot` and with the
    network blocked.
    """
    async with connected(connection) as client:
        schemas = {tool.name: tool.output_schema for tool in (await client.list_tools()).tools}

        async def read(tool: str, **arguments: Any) -> dict[str, Any]:
            result = await client.call_tool(tool, arguments)
            (block,) = result.content
            assert result.is_error is False
            assert isinstance(block, TextContent)
            assert len(block.text) <= RESULT_CHARACTERS
            assert json.loads(block.text) == result.structured_content
            jsonschema.validate(result.structured_content, schemas[tool] or False)
            return json.loads(block.text)

        found = await read("search_datasets", query="drinking fountains")
        dataset = await read("get_dataset", dataset_id=found["datasets"][0]["dataset_id"])
        table_id = dataset["tables"][0]["table_id"]
        table = await read("describe_table", table_id=table_id)
        column = table["columns"][1]["name"]
        rows = await read("query_table", table_id=table_id, columns=[column], sort_by=column)
        figure = await read(
            "aggregate_table", table_id=table_id, operation="count", group_by=column, top=1
        )

    assert table["rows"] == rows["total"] == figure["rows"] > 0
    assert figure["groups"][0]["rows"] > 0
    assert rows["source"]["dataset_id"] == found["datasets"][0]["dataset_id"]
    assert rows["source"]["attribution"].startswith("Contains information licensed under")
