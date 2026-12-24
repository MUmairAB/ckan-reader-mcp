"""Open the portals a server reads: live ones, or a recorded one in their place."""

from collections.abc import AsyncGenerator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from ckan_reader_mcp.config import BUILT_IN_PORTALS, PortalSettings
from ckan_reader_mcp.upstream.cache import AnswerCache
from ckan_reader_mcp.upstream.ckan import CkanClient
from ckan_reader_mcp.upstream.frozen import FrozenPortal
from ckan_reader_mcp.upstream.snapshot import Snapshot, SnapshotError
from ckan_reader_mcp.upstream.transport import LivePortal, build_http_client

# The clients of a server by the names of their portals, the default one first.
type Clients = dict[str, CkanClient]


@asynccontextmanager
async def live_clients(portals: Sequence[PortalSettings]) -> AsyncGenerator[Clients]:
    """Open a client for each portal and close their connections at the end.

    Each has connections, a pace and a memory of its own, which all calls of
    the server share. Nothing is sent until a tool asks for something.
    """
    async with AsyncExitStack() as connections:
        clients: Clients = {}
        for settings in portals:
            http = await connections.enter_async_context(build_http_client(settings))
            clients[settings.key] = CkanClient(settings, LivePortal(settings, http), AnswerCache())
        yield clients


def snapshot_clients(directory: Path) -> Clients:
    """Return a client for the recorded portal in a directory. It opens no connection."""
    snapshot = Snapshot(directory)
    for settings in BUILT_IN_PORTALS:
        if settings.api_base == snapshot.manifest.api_base:
            return {settings.key: CkanClient(settings, FrozenPortal(snapshot))}
    raise SnapshotError("the snapshot was recorded from a portal this version does not know")
