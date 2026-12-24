"""The portals the server may read, and nothing else it may contact.

The list is fixed when the server starts. Toronto and Canada are built in; an
operator can add a portal by its address. A tool can choose among the
configured portals by name and has no way to name another address.

The two built-in entries were checked against the live portals on 20 and 23
December 2026: the API base, the form of a dataset's page and the licence.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit

API_PATH = "/api/3/action"
PORTAL_KEY = re.compile(r"[a-z][a-z0-9-]{0,29}")
# A public host name: at least two labels, the last of which starts with a
# letter. That leaves out `localhost` and every way of writing an IPv4 address
# (127.0.0.1, 127.1, 0x7f.1, 2130706433). Where a name leads is checked again
# when it is connected to, in `upstream/connection.py`.
HOST_NAME = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]")
LONGEST_HOST_NAME = 253


class PortalConfigurationError(ValueError):
    """A portal the server must not be configured with."""


@dataclass(frozen=True)
class Licence:
    """A licence data is offered under, and the statement it asks to be credited with."""

    name: str
    url: str
    attribution: str


@dataclass(frozen=True)
class PortalSettings:
    """One portal: where its API is, how its pages are addressed and what its licences are.

    `dataset_page` is an address with `{dataset}` in the place of a dataset's
    ID. `licences` is keyed by the licence IDs the portal's records use.
    `search_language` is the search configuration to ask for when rows are
    searched; empty leaves the choice to the portal, which is right wherever
    the portal treats the words of a search like the words it has stored.
    """

    key: str
    title: str
    api_base: str
    home_page: str
    dataset_page: str
    licences: Mapping[str, Licence] = field(default_factory=dict)
    search_language: str = ""

    def __post_init__(self) -> None:
        if not PORTAL_KEY.fullmatch(self.key):
            raise PortalConfigurationError(
                "a portal's name must be lower-case letters, digits and hyphens, at most 30"
            )
        check_address(self.api_base)

    @property
    def host(self) -> str:
        """The one host this portal's requests go to."""
        return urlsplit(self.api_base).hostname or ""

    def page_of(self, dataset_id: str) -> str:
        """Return the address of a dataset's page, built here and not taken from the portal."""
        return self.dataset_page.format(dataset=quote(dataset_id, safe=""))


def check_address(address: str) -> None:
    """Refuse an address that is not a plain HTTPS address of a public host name."""
    # Reading an address drops tabs and line ends without a word.
    if not address.isascii() or not address.isprintable() or " " in address:
        raise PortalConfigurationError("a portal's address must be plain characters without spaces")
    try:
        parts = urlsplit(address)
        port = parts.port
    except ValueError:
        raise PortalConfigurationError("the portal's address cannot be read") from None
    if parts.scheme != "https":
        raise PortalConfigurationError("a portal must be reached over HTTPS")
    if parts.username is not None or parts.password is not None:
        raise PortalConfigurationError("a portal's address must not contain a user name")
    if parts.query or parts.fragment or "?" in address or "#" in address:
        raise PortalConfigurationError("a portal's address must end with its path")
    if port not in (None, 443):
        raise PortalConfigurationError("a portal must be reached on the standard HTTPS port")
    host = parts.netloc.removesuffix(":443")
    if len(host) > LONGEST_HOST_NAME or not HOST_NAME.fullmatch(host):
        raise PortalConfigurationError(
            "a portal's address must have a public host name in lower case, not an IP address"
        )


def added_portal(key: str, address: str) -> PortalSettings:
    """Describe a portal an operator adds by the address of its site.

    CKAN serves its API and its dataset pages at the same places below that
    address on every portal that has not moved them.
    """
    site = address.rstrip("/")
    check_address(site)
    return PortalSettings(
        key=key,
        title=f"{urlsplit(site).hostname} (CKAN)",
        api_base=f"{site}{API_PATH}",
        home_page=f"{site}/dataset",
        dataset_page=site.replace("{", "%7B").replace("}", "%7D") + "/dataset/{dataset}",
    )


def portal_from_text(text: str) -> PortalSettings:
    """Read a portal an operator adds, written as NAME=ADDRESS."""
    key, separator, address = text.partition("=")
    if not separator:
        raise PortalConfigurationError("a portal is added as NAME=ADDRESS")
    return added_portal(key, address)


def with_added(added: Sequence[PortalSettings]) -> tuple[PortalSettings, ...]:
    """Return the built-in portals and the added ones; each needs a name of its own."""
    portals = (*BUILT_IN_PORTALS, *added)
    if len({portal.key for portal in portals}) < len(portals):
        raise PortalConfigurationError("two portals have the same name")
    return portals


TORONTO = PortalSettings(
    key="toronto",
    title="City of Toronto Open Data",
    api_base="https://ckan0.cf.opendata.inter.prod-toronto.ca/api/3/action",
    home_page="https://open.toronto.ca/",
    dataset_page="https://open.toronto.ca/dataset/{dataset}/",
    licences={
        "open-government-licence-toronto": Licence(
            name="Open Government Licence \u2013 Toronto",
            url="https://open.toronto.ca/open-data-licence/",
            attribution=(
                "Contains information licensed under the Open Government Licence \u2013 Toronto."
            ),
        )
    },
    # This portal stores words as they are written but reduces the words of a
    # search to their English stems, so that "committee" finds nothing. The
    # `simple` configuration leaves the words of a search as they are, too.
    search_language="simple",
)
CANADA = PortalSettings(
    key="canada",
    title="Government of Canada Open Data",
    api_base="https://open.canada.ca/data/api/3/action",
    home_page="https://open.canada.ca/data/en/dataset",
    dataset_page="https://open.canada.ca/data/en/dataset/{dataset}",
    licences={
        "ca-ogl-lgo": Licence(
            name="Open Government Licence \u2013 Canada",
            url="https://open.canada.ca/en/open-government-licence-canada",
            attribution=(
                "Contains information licensed under the Open Government Licence \u2013 Canada."
            ),
        )
    },
)
BUILT_IN_PORTALS = (TORONTO, CANADA)
DEFAULT_PORTAL = TORONTO.key
