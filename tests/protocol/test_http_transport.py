"""The HTTP transport of the real server: loopback only, Host and Origin checked."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import httpx2
import pytest

from ckan_reader_mcp.server import (
    HTTP_PATH,
    LOOPBACK_HOSTS,
    SERVER_NAME,
    NonLoopbackHostError,
    build_server,
    http_transport_options,
)
from tests.support.loopback import serve_on_loopback

INITIALIZE_REQUEST = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "raw-http-test", "version": "0"},
    },
}


@asynccontextmanager
async def served_endpoint() -> AsyncGenerator[str]:
    """Serve the real server on loopback and yield the address of its endpoint."""
    app = build_server().streamable_http_app(
        host="127.0.0.1", **http_transport_options("127.0.0.1")
    )
    async with serve_on_loopback(app) as base_address:
        yield f"{base_address}{HTTP_PATH}"


async def post_initialize(endpoint: str, headers: dict[str, str]) -> httpx2.Response:
    """Send a handshake request with extra headers and return the raw response."""
    accept = {"Accept": "application/json, text/event-stream"}
    async with httpx2.AsyncClient() as client:
        return await client.post(endpoint, json=INITIALIZE_REQUEST, headers=accept | headers)


@pytest.mark.anyio
async def test_request_from_a_foreign_origin_is_refused() -> None:
    async with served_endpoint() as endpoint:
        response = await post_initialize(endpoint, {"Origin": "https://attacker.example"})
    assert response.status_code == 403


@pytest.mark.anyio
async def test_request_for_a_foreign_host_is_refused() -> None:
    # A DNS-rebinding page reaches the loopback port under its own host name.
    async with served_endpoint() as endpoint:
        response = await post_initialize(endpoint, {"Host": "attacker.example"})
    assert response.status_code == 421


@pytest.mark.anyio
@pytest.mark.parametrize("headers", [{}, {"Origin": "http://localhost:5173"}])
async def test_local_request_is_answered(headers: dict[str, str]) -> None:
    # Clients that are not browsers send no Origin header at all.
    async with served_endpoint() as endpoint:
        response = await post_initialize(endpoint, headers)
    assert response.status_code == 200
    assert response.json()["result"]["serverInfo"]["name"] == SERVER_NAME


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10", "portal.example", "", "127.0.0.2"])
def test_bind_address_outside_the_loopback_list_is_refused(host: str) -> None:
    with pytest.raises(NonLoopbackHostError):
        http_transport_options(host)


@pytest.mark.parametrize("host", LOOPBACK_HOSTS)
def test_loopback_bind_keeps_host_and_origin_checks_on(host: str) -> None:
    security = http_transport_options(host)["transport_security"]
    assert security.enable_dns_rebinding_protection is True
    assert security.validate_host is True
    assert security.validate_origin is True
    assert all(
        "127.0.0.1" in entry or "localhost" in entry or "[::1]" in entry
        for entry in security.allowed_hosts + security.allowed_origins
    )
