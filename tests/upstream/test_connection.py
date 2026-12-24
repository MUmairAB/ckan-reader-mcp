"""Connections go to public addresses only, and TLS still checks the name."""

import datetime
import ipaddress
import ssl
from collections.abc import Sequence
from pathlib import Path

import anyio
import httpx2
import pytest
from anyio.abc import ByteStream, SocketAttribute, SocketStream
from anyio.streams.tls import TLSStream
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from ckan_reader_mcp.errors import ForbiddenAddressError
from ckan_reader_mcp.upstream import connection
from ckan_reader_mcp.upstream.connection import MOST_ADDRESSES, PublicAddressTransport, is_public

pytestmark = pytest.mark.anyio
PUBLIC = "93.184.216.34"
NAME = "portal.example"


@pytest.mark.parametrize(
    "address", [PUBLIC, "2606:4700::1111", "2a00:1450::1", "64:ff9b::5db8:d822"]
)
def test_a_public_address_is_accepted(address: str) -> None:
    assert is_public(address)


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.1.1",
        "255.255.255.255",
        "::1",
        "::",
        "fe80::1",
        "fd00::1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
        "64:ff9b::a00:1",
        "2002:a00:1::",
        "4000::1",
        "8000::1",
        "::93.184.216.34",
        "fec0::1",
        "not an address",
    ],
)
def test_any_other_address_is_not(address: str) -> None:
    assert not is_public(address)


class Inner(httpx2.AsyncBaseTransport):
    """Notes each request it is handed and answers, or fails for the addresses it is told to."""

    def __init__(
        self,
        unreachable: Sequence[str] = (),
        failure: type[httpx2.TransportError] = httpx2.ConnectError,
    ) -> None:
        self.requests: list[httpx2.Request] = []
        self._unreachable = unreachable
        self._failure = failure

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if request.url.host in self._unreachable:
            raise self._failure("refused")
        return httpx2.Response(200, content=b"{}")


async def ask(inner: Inner, addresses: Sequence[str], url: str = f"https://{NAME}/api") -> int:
    async def resolver(_host: str) -> Sequence[str]:
        return addresses

    transport = PublicAddressTransport(NAME, inner, resolver)
    async with httpx2.AsyncClient(transport=transport) as http:
        return (await http.get(url)).status_code


async def test_the_connection_is_made_to_the_address_that_was_checked() -> None:
    inner = Inner()

    assert await ask(inner, [PUBLIC]) == 200

    (request,) = inner.requests
    assert request.url.host == PUBLIC
    assert request.headers["host"] == NAME
    assert request.extensions["sni_hostname"] == NAME


@pytest.mark.parametrize(
    "addresses",
    [
        ["10.0.0.1"],
        ["127.0.0.1"],
        [PUBLIC, "192.168.0.1"],
        ["::1", PUBLIC],
        [*(f"93.184.216.{number}" for number in range(MOST_ADDRESSES)), "10.0.0.1"],
        [],
    ],
)
async def test_a_name_that_leads_to_a_private_address_is_refused(addresses: list[str]) -> None:
    inner = Inner()

    with pytest.raises(ForbiddenAddressError):
        await ask(inner, addresses)
    assert inner.requests == []


async def test_a_request_without_tls_is_refused() -> None:
    inner = Inner()

    with pytest.raises(ForbiddenAddressError):
        await ask(inner, [PUBLIC], url=f"http://{NAME}/api")
    assert inner.requests == []


async def test_a_second_host_is_refused_even_at_a_public_address() -> None:
    """Connections are kept by address, so one opened for the portal would serve it."""
    inner = Inner()

    with pytest.raises(ForbiddenAddressError):
        await ask(inner, [PUBLIC], url="https://other.example/api")
    assert inner.requests == []


async def test_an_international_name_is_looked_up_and_verified_as_it_is_sent() -> None:
    inner = Inner()
    looked_up: list[str] = []

    async def resolver(host: str) -> Sequence[str]:
        looked_up.append(host)
        return [PUBLIC]

    transport = PublicAddressTransport("xn--bcher-kva.example", inner, resolver)
    async with httpx2.AsyncClient(transport=transport) as http:
        await http.get("https://xn--bcher-kva.example/")

    assert looked_up == ["xn--bcher-kva.example"]
    assert inner.requests[0].extensions["sni_hostname"] == "xn--bcher-kva.example"
    assert inner.requests[0].headers["host"] == "xn--bcher-kva.example"


async def test_every_address_of_a_name_is_returned_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """If one were left out it would not be checked."""
    asked: list[tuple[object, ...]] = []

    async def getaddrinfo(*arguments: object, **_options: object) -> list[tuple[object, ...]]:
        asked.append(arguments)
        found = [("::1", 443, 0, 0), (PUBLIC, 443), (PUBLIC, 443), ("10.0.0.1", 443)]
        return [(0, 0, 0, "", address) for address in found]

    monkeypatch.setattr(connection.anyio, "getaddrinfo", getaddrinfo)

    assert await connection.resolve(NAME) == ["::1", PUBLIC, "10.0.0.1"]
    assert asked == [(NAME, 443)]


@pytest.mark.parametrize("failure", [httpx2.ConnectError, httpx2.ConnectTimeout])
async def test_the_next_address_is_tried_when_one_cannot_be_reached(
    failure: type[httpx2.TransportError],
) -> None:
    inner = Inner(unreachable=["2606:4700::1111"], failure=failure)

    assert await ask(inner, ["2606:4700::1111", PUBLIC]) == 200
    assert [request.url.host for request in inner.requests] == ["2606:4700::1111", PUBLIC]


async def test_only_a_few_addresses_are_tried() -> None:
    addresses = [f"93.184.216.{number}" for number in range(1, 9)]
    inner = Inner(unreachable=addresses)

    with pytest.raises(httpx2.ConnectError):
        await ask(inner, addresses)
    assert len(inner.requests) == MOST_ADDRESSES


IPV4 = [f"93.184.216.{number}" for number in range(1, 5)]
IPV6 = [f"2606:4700::{number}" for number in range(1, 5)]


@pytest.mark.parametrize(
    ("addresses", "tried"),
    [
        (IPV6 + IPV4, [*IPV6[:2], IPV4[0]]),
        (IPV4 + IPV6, [*IPV4[:2], IPV6[0]]),
        ([*IPV6[:2], *IPV4], [*IPV6[:2], IPV4[0]]),
        ([IPV6[0], *IPV4, IPV6[1]], [IPV6[0], *IPV4[:2]]),
        (IPV4, IPV4[:3]),
        (IPV4[:2], IPV4[:2]),
    ],
)
async def test_an_address_of_each_version_is_tried(addresses: list[str], tried: list[str]) -> None:
    """A network that reaches one version only may still be given the other one first."""
    inner = Inner(unreachable=addresses)

    with pytest.raises(httpx2.ConnectError):
        await ask(inner, addresses)
    assert [request.url.host for request in inner.requests] == tried


async def test_a_name_that_cannot_be_resolved_is_a_connection_failure() -> None:
    async def resolver(_host: str) -> Sequence[str]:
        raise OSError("unknown name")

    transport = PublicAddressTransport(NAME, Inner(), resolver)
    async with httpx2.AsyncClient(transport=transport) as http:
        with pytest.raises(httpx2.ConnectError):
            await http.get(f"https://{NAME}/")


def write_certificate(directory: Path, name: str) -> tuple[Path, Path]:
    """Write a self-signed certificate for a host name and its key."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    certificate_file, key_file = directory / "certificate.pem", directory / "key.pem"
    certificate_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return certificate_file, key_file


@pytest.mark.parametrize(
    ("certified", "is_trusted", "is_accepted"),
    [(NAME, True, True), ("other.example", True, False), (NAME, False, False)],
    ids=["right name", "another name", "unknown issuer"],
)
async def test_the_certificate_is_checked_against_the_name_and_not_the_address(
    certified: str,
    is_trusted: bool,
    is_accepted: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real TLS exchange on loopback, which is let through for this test only.

    For the unknown issuer the transport makes its own inner one, as the server
    does, so the test also shows that this one verifies certificates, and that
    the environment cannot name another issuer to trust.
    """
    certificate_file, key_file = write_certificate(tmp_path, certified)
    monkeypatch.setenv("SSL_CERT_FILE", str(certificate_file))
    served = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    served.load_cert_chain(certificate_file, key_file)
    names_asked_for: list[str | None] = []
    served.sni_callback = lambda _socket, name, _context: names_asked_for.append(name)

    async def answer(stream: ByteStream) -> None:
        async with stream:
            await stream.receive()
            await stream.send(b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\n\r\n{}")

    async def handle(raw: SocketStream) -> None:
        try:
            await answer(await TLSStream.wrap(raw, ssl_context=served))
        except (ssl.SSLError, anyio.BrokenResourceError, anyio.EndOfStream):
            await raw.aclose()

    listener = await anyio.create_tcp_listener(local_host="127.0.0.1")
    port = listener.extra(SocketAttribute.local_port)
    trusted = ssl.create_default_context(cafile=str(certificate_file))
    monkeypatch.setattr(
        connection, "is_public", lambda text: ipaddress.ip_address(text).is_loopback
    )

    async def resolver(_host: str) -> Sequence[str]:
        return ["127.0.0.1"]

    inner = httpx2.AsyncHTTPTransport(verify=trusted) if is_trusted else None
    transport = PublicAddressTransport(NAME, inner, resolver)
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(listener.serve, handle)
        async with httpx2.AsyncClient(transport=transport) as http:
            if is_accepted:
                assert (await http.get(f"https://{NAME}:{port}/")).status_code == 200
            else:
                with pytest.raises(httpx2.ConnectError, match="certificate"):
                    await http.get(f"https://{NAME}:{port}/")
        tasks.cancel_scope.cancel()
    assert names_asked_for == [NAME]
