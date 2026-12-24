"""The sets of tools that are compared, each as a server over one portal.

A model meets no other server than these, and the leakage tests go through
this list.
"""

from collections.abc import Callable, Mapping

from mcp.server import MCPServer

from ckan_reader_mcp.config import TORONTO
from ckan_reader_mcp.server import build_server
from ckan_reader_mcp.upstream.ckan import CkanClient
from ckan_reader_mcp.upstream.portal import Portal
from eval.harness.passthrough import build_passthrough_server

type BuildServer = Callable[[Portal], MCPServer]


def build_designed_server(portal: Portal) -> MCPServer:
    """Create the published server over a portal, as `--snapshot` starts it.

    Answers are not kept between calls, so that every table a call reads is
    seen at the portal.
    """
    return build_server({TORONTO.key: CkanClient(TORONTO, portal)})


SERVERS: Mapping[str, BuildServer] = {
    "designed": build_designed_server,
    "passthrough": build_passthrough_server,
}
