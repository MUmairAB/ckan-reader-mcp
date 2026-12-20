"""The real server answers over every kind of connection a client can make."""

import pytest

from ckan_reader_mcp import __version__
from ckan_reader_mcp.server import SERVER_NAME, build_server
from tests.support.connections import CONNECTIONS, connect

pytestmark = pytest.mark.anyio
MODULE_ARGUMENTS = ["-m", "ckan_reader_mcp"]


@pytest.mark.parametrize(("connection", "revision"), CONNECTIONS.items())
async def test_server_identifies_itself(connection: str, revision: str) -> None:
    async with connect(connection, build_server, MODULE_ARGUMENTS) as client:
        assert client.protocol_version == revision
        assert client.server_info is not None
        assert client.server_info.name == SERVER_NAME
        assert client.server_info.version == __version__


@pytest.mark.parametrize("connection", CONNECTIONS)
async def test_server_lists_no_tools_yet(connection: str) -> None:
    # The portal tools are not written yet. This test is replaced by the tool
    # listing checks when they are.
    async with connect(connection, build_server, MODULE_ARGUMENTS) as client:
        assert (await client.list_tools()).tools == []
