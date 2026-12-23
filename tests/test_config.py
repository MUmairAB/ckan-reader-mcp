"""Only public HTTPS portals can be configured, and their addresses come from configuration."""

import pytest

from ckan_reader_mcp.config import (
    BUILT_IN_PORTALS,
    CANADA,
    DEFAULT_PORTAL,
    LONGEST_HOST_NAME,
    TORONTO,
    PortalConfigurationError,
    PortalSettings,
    added_portal,
)


def test_two_portals_are_built_in_and_toronto_is_the_default() -> None:
    assert [portal.key for portal in BUILT_IN_PORTALS] == ["toronto", "canada"]
    assert DEFAULT_PORTAL == "toronto"
    assert TORONTO.host == "ckan0.cf.opendata.inter.prod-toronto.ca"
    assert CANADA.host == "open.canada.ca"


def test_a_page_address_is_built_from_configuration_with_the_id_escaped() -> None:
    assert TORONTO.page_of("bicycle-shops") == "https://open.toronto.ca/dataset/bicycle-shops/"
    assert CANADA.page_of("../x?y#z") == ("https://open.canada.ca/data/en/dataset/..%2Fx%3Fy%23z")


def test_an_added_portal_gets_ckans_usual_addresses() -> None:
    portal = added_portal("example", "https://data.example.org/catalogue/")

    assert portal.api_base == "https://data.example.org/catalogue/api/3/action"
    assert portal.page_of("parks") == "https://data.example.org/catalogue/dataset/parks"
    assert portal.host == "data.example.org"
    assert portal.licences == {}


@pytest.mark.parametrize(
    "address",
    [
        "http://data.example.org",
        "ftp://data.example.org",
        "data.example.org",
        "",
        "https://",
        "https://user@data.example.org",
        "https://user:secret@data.example.org",
        "https://@data.example.org",
        "https://data.example.org:8443",
        "https://data.example.org:99999",
        "https://data.example.org?x=1",
        "https://data.example.org/#part",
        "https://localhost",
        "https://intranet",
        "https://127.0.0.1",
        "https://127.1",
        "https://10.0.0.8/ckan",
        "https://2130706433",
        "https://0x7f000001",
        "https://0x7f.1",
        "https://[::1]",
        "https://[2606:4700::1111]",
        "https://data.example.org.",
        "https://data.example.org\\@10.0.0.1",
        "https://data_portal.example.org",
        "https://dåta.example.org",
        "https://data.example.org%2f.example.net",
        "https://data.example.org/a b",
        "https://data.exam\tple.org",
        "https://data.example.org\n",
        "https://data.example.org/\x7f",
        "https://data.example.org/d\u00e5ta",
        f"https://{'a' * 60}.{'b' * 60}.{'c' * 60}.{'d' * 60}.{'e' * 10}",
    ],
)
def test_an_address_that_is_not_a_public_https_site_is_refused(address: str) -> None:
    with pytest.raises(PortalConfigurationError):
        added_portal("example", address)


def test_a_host_name_may_be_as_long_as_names_can_be() -> None:
    name = f"{'a' * 60}.{'b' * 60}.{'c' * 60}.{'d' * 60}.{'e' * 9}"

    assert len(name) == LONGEST_HOST_NAME
    assert added_portal("example", f"https://{name}").host == name


@pytest.mark.parametrize("key", ["", "Example", "a b", "-x", "../x", "x" * 31, "é"])
def test_a_portals_name_is_a_plain_word(key: str) -> None:
    with pytest.raises(PortalConfigurationError):
        added_portal(key, "https://data.example.org")


def test_the_rules_hold_for_every_portal_not_only_added_ones() -> None:
    with pytest.raises(PortalConfigurationError):
        PortalSettings(
            key="inside",
            title="Inside",
            api_base="https://192.168.0.10/api/3/action",
            home_page="https://192.168.0.10/",
            dataset_page="https://192.168.0.10/dataset/{dataset}",
        )
