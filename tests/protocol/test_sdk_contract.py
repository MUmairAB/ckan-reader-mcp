"""SDK behaviour the server depends on, checked through every kind of connection.

These tests use a small probe server. They fail when an SDK upgrade changes
something the project's design assumes, which is the point of keeping them.
"""

import json
from contextlib import AbstractAsyncContextManager

import pytest
from mcp import Client
from mcp.types import TextContent

from tests.support.connections import CONNECTIONS, connect
from tests.support.probe_server import INTERNAL_DETAIL, build_probe_server

pytestmark = pytest.mark.anyio
PROBE_SCRIPT = "tests/support/probe_server.py"


def probe(connection: str) -> AbstractAsyncContextManager[Client]:
    """Connect to the probe server."""
    return connect(connection, build_probe_server, [PROBE_SCRIPT])


def text_of(result: object) -> str:
    """Join the text blocks of a tool result."""
    blocks = getattr(result, "content", [])
    return "\n".join(block.text for block in blocks if isinstance(block, TextContent))


@pytest.mark.parametrize(("connection", "revision"), CONNECTIONS.items())
async def test_client_uses_the_expected_protocol_revision(connection: str, revision: str) -> None:
    async with probe(connection) as client:
        assert client.protocol_version == revision
        assert client.server_info is not None
        assert client.server_info.name == "probe"


@pytest.mark.parametrize("connection", CONNECTIONS)
async def test_listing_carries_schemas_and_the_read_only_hint(connection: str) -> None:
    async with probe(connection) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    echo = tools["echo"]
    assert echo.title == "Echo text"
    assert echo.annotations is not None
    assert echo.annotations.read_only_hint is True
    assert echo.annotations.open_world_hint is False
    assert echo.input_schema["required"] == ["text"]
    assert echo.input_schema["properties"]["repeat"]["maximum"] == 3
    assert echo.output_schema is not None
    assert set(echo.output_schema["properties"]) == {"text", "length"}


@pytest.mark.parametrize("connection", CONNECTIONS)
async def test_structured_result_is_also_returned_as_json_text(connection: str) -> None:
    async with probe(connection) as client:
        result = await client.call_tool("echo", {"text": "ab", "repeat": 2})
    assert result.is_error is False
    assert result.structured_content == {"text": "abab", "length": 4}
    assert json.loads(text_of(result)) == result.structured_content


@pytest.mark.parametrize("connection", CONNECTIONS)
async def test_tool_error_reaches_the_client_as_a_failed_result(connection: str) -> None:
    async with probe(connection) as client:
        result = await client.call_tool("echo", {"text": ""})
    assert result.is_error is True
    assert "text must not be empty" in text_of(result)


@pytest.mark.parametrize("connection", CONNECTIONS)
async def test_out_of_range_argument_fails_with_the_validation_library_wording(
    connection: str,
) -> None:
    # The SDK rejects the call before the tool runs and passes on the validation
    # library's own message, which ends in a link. The project's tools therefore
    # check their own bounds, so that the model gets a sentence it can act on.
    async with probe(connection) as client:
        result = await client.call_tool("echo", {"text": "ab", "repeat": 9})
    assert result.is_error is True
    message = text_of(result)
    assert "repeat" in message
    assert "errors.pydantic.dev" in message


@pytest.mark.parametrize("connection", CONNECTIONS)
async def test_unexpected_failure_withholds_the_exception_text(connection: str) -> None:
    async with probe(connection) as client:
        result = await client.call_tool("crash", {})
    assert result.is_error is True
    assert INTERNAL_DETAIL not in text_of(result)


@pytest.mark.parametrize("connection", CONNECTIONS)
async def test_unknown_tool_is_reported_as_a_failed_result(connection: str) -> None:
    async with probe(connection) as client:
        result = await client.call_tool("no_such_tool", {})
    assert result.is_error is True
    assert "no_such_tool" in text_of(result)
