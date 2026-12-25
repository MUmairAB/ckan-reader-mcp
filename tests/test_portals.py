"""The portals a server reads are opened together and closed together."""

import json
import shutil
from pathlib import Path

import httpx2
import pytest

from ckan_reader_mcp import portals
from ckan_reader_mcp.config import BUILT_IN_PORTALS, PortalSettings
from ckan_reader_mcp.portals import live_clients, snapshot_clients
from ckan_reader_mcp.upstream.ckan import NotAtPortalError
from ckan_reader_mcp.upstream.snapshot import MANIFEST_FILE, SnapshotError
from tests.support.recorded_answers import SNAPSHOT_DIRECTORY

pytestmark = pytest.mark.anyio


async def test_each_live_portal_has_connections_and_a_memory_of_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: dict[str, httpx2.AsyncClient] = {}
    real = portals.build_http_client

    def noted(settings: PortalSettings) -> httpx2.AsyncClient:
        opened[settings.key] = real(settings)
        return opened[settings.key]

    monkeypatch.setattr(portals, "build_http_client", noted)
    async with live_clients(BUILT_IN_PORTALS) as clients:
        assert list(clients) == [settings.key for settings in BUILT_IN_PORTALS]
        assert [client.settings for client in clients.values()] == list(BUILT_IN_PORTALS)
        caches = [client._cache for client in clients.values()]
        assert None not in caches
        assert len(set(map(id, caches))) == len(clients)
        assert not any(http.is_closed for http in opened.values())

    assert opened.keys() == clients.keys()
    assert all(http.is_closed for http in opened.values())


async def test_a_snapshot_answers_for_the_portal_it_was_recorded_from() -> None:
    ((key, client),) = snapshot_clients(SNAPSHOT_DIRECTORY).items()

    assert key == client.settings.key == "toronto"
    with pytest.raises(NotAtPortalError):
        await client.dataset("no-such-dataset")


def test_a_snapshot_of_an_unknown_portal_is_refused(tmp_path: Path) -> None:
    """It would be served under another portal's name and licence."""
    copy = shutil.copytree(
        SNAPSHOT_DIRECTORY, tmp_path / "copy", ignore=shutil.ignore_patterns("tables")
    )
    manifest = json.loads((copy / MANIFEST_FILE).read_bytes())
    manifest["api_base"] = "https://data.example.org/api/3/action"
    (copy / MANIFEST_FILE).write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(SnapshotError, match="a portal this version does not know"):
        snapshot_clients(copy)
