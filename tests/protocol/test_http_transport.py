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
    build_http_app,
    http_transport_options,
)
from tests.support.loopback import serve_on_loopback
from tests.support.raw_requests import ACCEPT_HEADERS, OPENING_REQUESTS, server_name_in
from tests.support.recorded_answers import toronto_server

pytestmark = pytest.mark.anyio
GENERATIONS = list(OPENING_REQUESTS)


@asynccontextmanager
async def served_endpoint() -> AsyncGenerator[str]:
    """Serve the real server on loopback and yield the address of its endpoint."""
    async with serve_on_loopback(build_http_app(toronto_server(), "127.0.0.1")) as base_address:
        yield f"{base_address}{HTTP_PATH}"


async def post_opening_request(
    address: str, generation: str, headers: dict[str, str]
) -> httpx2.Response:
    """Send a client's first request with extra headers and return the raw response."""
    generation_headers, body = OPENING_REQUESTS[generation]
    async with httpx2.AsyncClient() as client:
        return await client.post(
            address, json=body, headers=ACCEPT_HEADERS | generation_headers | headers
        )


@pytest.mark.parametrize("generation", GENERATIONS)
@pytest.mark.parametrize(
    "origin",
    [
        "https://attacker.example",
        "null",
        # Names that merely contain an allowed one.
        "http://localhost.attacker.example:8000",
        "http://attacker.example/localhost:8000",
    ],
)
async def test_request_from_a_foreign_origin_is_refused(generation: str, origin: str) -> None:
    async with served_endpoint() as endpoint:
        response = await post_opening_request(endpoint, generation, {"Origin": origin})
    assert response.status_code == 403


@pytest.mark.parametrize("generation", GENERATIONS)
@pytest.mark.parametrize("host", ["attacker.example", "localhost.attacker.example:{port}"])
async def test_request_for_a_foreign_host_is_refused(generation: str, host: str) -> None:
    # A DNS-rebinding page reaches the loopback port under its own host name.
    async with served_endpoint() as endpoint:
        port = httpx2.URL(endpoint).port
        response = await post_opening_request(
            endpoint, generation, {"Host": host.format(port=port)}
        )
    assert response.status_code == 421


@pytest.mark.parametrize("generation", GENERATIONS)
@pytest.mark.parametrize(
    "headers",
    [
        # Clients that are not browsers send no Origin header at all.
        {},
        {"Origin": "http://localhost:5173"},
        {"Origin": "http://[::1]:3000"},
        # A page or server on port 80 leaves the port out.
        {"Origin": "http://localhost"},
        {"Host": "localhost"},
    ],
)
async def test_local_request_is_answered(generation: str, headers: dict[str, str]) -> None:
    async with served_endpoint() as endpoint:
        response = await post_opening_request(endpoint, generation, headers)
    assert response.status_code == 200
    assert server_name_in(response.json()) == SERVER_NAME


async def test_no_redirect_is_built_from_an_unchecked_host_header() -> None:
    async with served_endpoint() as endpoint:
        response = await post_opening_request(
            f"{endpoint}/", "current", {"Host": "attacker.example"}
        )
    assert response.status_code == 404
    assert "location" not in response.headers


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10", "portal.example", "", "127.0.0.2"])
def test_bind_address_outside_the_loopback_list_is_refused(host: str) -> None:
    with pytest.raises(NonLoopbackHostError):
        http_transport_options(host)
    with pytest.raises(NonLoopbackHostError):
        build_http_app(toronto_server(), host)


@pytest.mark.parametrize("host", LOOPBACK_HOSTS)
def test_host_and_origin_allowlists_name_only_this_machine(host: str) -> None:
    security = http_transport_options(host)["transport_security"]
    assert security.enable_dns_rebinding_protection is True
    assert security.validate_host is True
    assert security.validate_origin is True
    # Written out in full: an entry added to either list has to be added here too.
    assert security.allowed_hosts == [
        "127.0.0.1",
        "127.0.0.1:*",
        "localhost",
        "localhost:*",
        "[::1]",
        "[::1]:*",
    ]
    assert security.allowed_origins == [
        "http://127.0.0.1",
        "http://127.0.0.1:*",
        "http://localhost",
        "http://localhost:*",
        "http://[::1]",
        "http://[::1]:*",
    ]
