"""The frozen portal answers odd requests too, soon and without failing itself."""

import asyncio
import json
import re
import threading
from typing import NoReturn

import pytest

from ckan_reader_mcp.upstream.frozen.actions import TOO_DEEP
from ckan_reader_mcp.upstream.frozen.parameters import MOST_CHARACTERS, NOT_TEXT, TOO_LONG
from ckan_reader_mcp.upstream.portal import PortalReply
from tests.support.recorded_answers import toronto_portal, toronto_snapshot

MEETINGS = "947a2b82-4062-4f82-a29c-ae55665d95e7"
MAINS = "bde72afc-16c8-4c19-a6c3-3114c3de7b35"
# A column of the type float8.
LENGTH = "Sewer Pressurized Measured Length"
# Far above what any of these requests takes, and far below a hang.
SECONDS = 20


def filled(unit: str, before: str = "", after: str = "") -> str:
    """Return the longest text the portal reads, made of one repeated part."""
    room = MOST_CHARACTERS - len(before) - len(after)
    return before + (unit * room)[:room] + after


def refuse_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not JSON")


def ask(action: str, params: dict[str, str]) -> PortalReply:
    """Send a request and give up on it, not on the test run, if it takes too long."""
    replies: list[PortalReply] = []

    def run() -> None:
        replies.append(asyncio.run(toronto_portal().get(action, params)))

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(SECONDS)
    assert replies, "no answer, or an exception"
    return replies[0]


@pytest.mark.parametrize(
    "params",
    [
        {"q": filled("a_")},
        {"q": filled("-1.")},
        {"q": filled("|a", "a"), "plain": "false"},
        {"q": filled(" <-> a", "a"), "plain": "false"},
        {"sort": filled(" ", "a", "b")},
        {"filters": filled("1,", '{"_id": [', "1]}")},
        {"limit": "9" * MOST_CHARACTERS, "offset": "9" * MOST_CHARACTERS},
    ],
    ids=lambda params: next(iter(params.values()))[:12],
)
def test_a_long_row_search_is_answered(params: dict[str, str]) -> None:
    assert ask("datastore_search", {"resource_id": MEETINGS, **params}).status in (200, 409)


@pytest.mark.parametrize(
    "params",
    [
        {"q": filled(" ", "parks", "x")},
        {"q": filled("\n", "parks", "x")},
        {"q": filled("- ", "parks ", "x")},
        {"q": filled("aA1")},
        {"fq": filled("*e", "collection_method:", "*Z")},
        {"fq": filled("?*", "text:", "Z")},
        {"fq": filled("*", "text:", "Z")},
        {"fq": filled("?", "notes:*", "Z*")},
        {"fq": filled("title:park OR ", "", "title:park")},
        {"fq": filled("-1DAY", "metadata_modified:[NOW", " TO NOW]")},
        {"sort": filled("name desc,", "", "name asc")},
    ],
    ids=lambda params: next(iter(params.values()))[:24],
)
def test_a_long_dataset_search_is_answered(params: dict[str, str]) -> None:
    assert ask("package_search", {**params, "rows": "1"}).status in (200, 400, 409)


@pytest.mark.parametrize(
    ("table", "filters", "says"),
    [
        (MEETINGS, {"_id": 10**400}, None),
        (MAINS, {LENGTH: 10**400}, "out of range for type double precision"),
        (MAINS, {LENGTH: "1e999"}, '"1e999" is out of range for type double precision'),
        (MEETINGS, {"Meeting No.": "1e9999999999999999999999"}, "value overflows numeric format"),
    ],
)
def test_a_number_beyond_its_type_is_refused_or_not_found(
    table: str, filters: dict[str, object], says: str | None
) -> None:
    reply = ask("datastore_search", {"resource_id": table, "filters": json.dumps(filters)})
    body = json.loads(reply.body)

    if says is None:
        assert body["result"]["total"] == 0
    else:
        assert reply.status == 409
        assert says in body["error"]["info"]["orig"][0]


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_an_answer_never_repeats_what_json_cannot_hold(number: str) -> None:
    filtered = ask("datastore_search", {"resource_id": MEETINGS, "filters": f'{{"_id": {number}}}'})
    searched = ask(
        "datastore_search", {"resource_id": MEETINGS, "q": f'{{"Decision Body": {number}}}'}
    )
    counted = ask("package_search", {"facet.field": f"[{number}]"})

    assert json.loads(filtered.body)["error"]["filters"] == ["Cannot parse JSON"]
    assert counted.status == 409
    for reply in (filtered, searched, counted):
        json.loads(reply.body, parse_constant=refuse_constant)


@pytest.mark.parametrize(
    ("step", "is_read"),
    [
        ("-2025YEARS", True),
        ("-2026YEARS", False),
        ("+7973YEARS", True),
        ("+7974YEARS", False),
        ("-24311MONTHS", True),
        ("-24312MONTHS", False),
        ("-9999999DAYS", False),
        ("-" + "9" * 30 + "HOURS", False),
    ],
)
def test_a_date_is_moved_within_the_years_there_are(step: str, is_read: bool) -> None:
    reply = ask("package_search", {"fq": f"metadata_modified:[NOW{step} TO *]", "rows": "0"})
    body = json.loads(reply.body)

    if is_read:
        assert body["result"]["count"] == (528 if step.startswith("-") else 0)
    else:
        assert reply.status == 409
        assert "Date out of range" in body["error"]["message"]


@pytest.mark.parametrize("weight", ["1" + "0" * 38, "9" * 400])
def test_a_weight_no_score_can_hold_is_refused(weight: str) -> None:
    reply = ask("package_search", {"q": f"title:park^{weight}", "fl": "name,score"})

    assert reply.status == 409
    assert "weights this large" in json.loads(reply.body)["error"]["message"]


@pytest.mark.parametrize(
    ("action", "params"),
    [
        ("datastore_search", {"resource_id": MEETINGS, "q": "b " * 999}),
        ("datastore_search", {"resource_id": MEETINGS, "q": "!" * 1_999 + "a", "plain": "false"}),
        ("package_search", {"fq": "(" * 999 + "a" + ")" * 999}),
    ],
)
def test_a_query_too_deep_to_read_is_refused(action: str, params: dict[str, str]) -> None:
    reply = ask(action, params)

    assert reply.status == 409
    assert json.loads(reply.body)["error"]["query"] == [TOO_DEEP]


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("q", "a" * (MOST_CHARACTERS + 1), TOO_LONG),
        ("q", "\ud800", NOT_TEXT),
        ("\ud800", "q", NOT_TEXT),
    ],
    ids=["too long", "value", "name"],
)
def test_what_no_request_would_carry_is_refused_by_name(
    name: str, value: str, message: str
) -> None:
    for action in ("datastore_search", "package_search", "package_show"):
        reply = ask(action, {"id": MEETINGS, name: value})

        assert reply.status == 409
        assert json.loads(reply.body)["error"][name] == [message]


@pytest.mark.parametrize(
    ("pattern", "expression"),
    [
        ("Bicycle*", "Bicycle.*"),
        ("*Bicycle*", ".*Bicycle.*"),
        ("*bicycle*", ".*bicycle.*"),
        ("*s", ".*s"),
        ("????s", "....s"),
        ("*a?e*", ".*a.e.*"),
        ("*a*??n*s", ".*a.*..n.*s"),
        ("B*s*s", "B.*s.*s"),
        ("*", ".*"),
        ("**?", ".+"),
    ],
)
def test_a_wildcard_is_compared_with_the_whole_value(pattern: str, expression: str) -> None:
    titles = [dataset["title"] for dataset in toronto_snapshot().datasets]

    reply = ask("package_search", {"fq": f"title_string:{pattern}", "rows": "0"})

    fitting = [title for title in titles if re.fullmatch(expression, title)]
    assert json.loads(reply.body)["result"]["count"] == len(fitting)
