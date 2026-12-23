"""Open connections to public addresses only.

A host name on the allowlist can still lead to a private address, through a
mistake in its DNS records or on purpose. So the name is resolved here, every
address it has is checked, and the connection is made to an address that was
checked, not to the name again. TLS still verifies the certificate against
the name.
"""

import ipaddress
import socket
from collections.abc import Awaitable, Callable, Sequence

import anyio
import httpx2

from ckan_reader_mcp.errors import ForbiddenAddressError

HTTPS_PORT = 443
# A host with many addresses is tried at a few of them, not at all.
MOST_ADDRESSES = 3
# The prefix under which IPv6-only networks reach IPv4 addresses (RFC 6052).
NAT64_PREFIX = ipaddress.ip_network("64:ff9b::/96")

type Address = ipaddress.IPv4Address | ipaddress.IPv6Address
type Resolver = Callable[[str], Awaitable[Sequence[str]]]


def is_public(text: str) -> bool:
    """Return whether an IP address belongs to the public internet.

    An IPv6 address that carries an IPv4 address is judged by both.
    """
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    return all(
        candidate.is_global and not candidate.is_multicast
        for candidate in [address, *_carried_addresses(address)]
    )


def _carried_addresses(address: Address) -> list[ipaddress.IPv4Address]:
    """Return the IPv4 addresses inside an IPv6 address, in each form that has one."""
    if isinstance(address, ipaddress.IPv4Address):
        return []
    carried = [address.ipv4_mapped, address.sixtofour, *(address.teredo or ())]
    if address in NAT64_PREFIX:
        carried.append(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
    return [inner for inner in carried if inner is not None]


async def resolve(host: str) -> Sequence[str]:
    """Return the addresses of a host in the order the system prefers them."""
    found = await anyio.getaddrinfo(host, HTTPS_PORT, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(entry[4][0]) for entry in found))


class PublicAddressTransport(httpx2.AsyncBaseTransport):
    """An HTTPS transport that connects to a host only if all its addresses are public."""

    def __init__(
        self, inner: httpx2.AsyncBaseTransport | None = None, resolver: Resolver = resolve
    ) -> None:
        self._inner = inner or httpx2.AsyncHTTPTransport(trust_env=False)
        self._resolver = resolver

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        """Send a request to an address of its host that was checked."""
        host = request.url.host
        if request.url.scheme != "https":
            raise ForbiddenAddressError
        try:
            addresses = await self._resolver(host)
        except OSError as error:
            raise httpx2.ConnectError(
                "the host name cannot be resolved", request=request
            ) from error
        if not addresses or not all(is_public(address) for address in addresses):
            raise ForbiddenAddressError
        failure: httpx2.TransportError | None = None
        for address in addresses[:MOST_ADDRESSES]:
            # The Host header was set from the name and stays; `sni_hostname` is
            # the name that TLS asks for and checks the certificate against.
            pinned = httpx2.Request(
                request.method,
                request.url.copy_with(host=address),
                headers=request.headers,
                stream=request.stream,
                extensions={**request.extensions, "sni_hostname": host},
            )
            try:
                return await self._inner.handle_async_request(pinned)
            except (httpx2.ConnectError, httpx2.ConnectTimeout) as error:
                failure = error
        assert failure is not None
        raise failure

    async def aclose(self) -> None:
        """Close the connections."""
        await self._inner.aclose()
