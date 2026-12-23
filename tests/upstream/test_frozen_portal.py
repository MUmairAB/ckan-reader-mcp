"""What the frozen portal does where it cannot or does not follow the recorded one."""

import json
from typing import Any

import pytest

from ckan_reader_mcp.upstream.portal import Portal, PortalReply
from tests.support.recorded_answers import toronto_portal, toronto_snapshot

MEETINGS = "947a2b82-4062-4f82-a29c-ae55665d95e7"


async def ask(action: str, **params: str) -> PortalReply:
    portal: Portal = toronto_portal()
    return await portal.get(action, params)


def error_of(reply: PortalReply) -> dict[str, Any]:
    return json.loads(reply.body)["error"]


@pytest.mark.anyio
async def test_a_table_the_snapshot_leaves_out_is_not_found() -> None:
    left_out = next(iter(toronto_snapshot().manifest.tables_left_out))

    for action in ("datastore_search", "datastore_info"):
        reply = await ask(action, resource_id=left_out)
        assert reply.status == 404
        assert reply.content_type == "text/html"


@pytest.mark.anyio
async def test_a_path_is_no_way_out_of_the_snapshot() -> None:
    for resource_id in ("../manifest", "/etc/hosts", f"{MEETINGS}/../{MEETINGS}"):
        assert (await ask("datastore_search", resource_id=resource_id)).status == 404


@pytest.mark.anyio
async def test_writing_actions_are_unknown() -> None:
    for action in ("datastore_upsert", "package_create", "resource_delete", "__class__"):
        reply = await ask(action, id=MEETINGS)
        assert reply.status == 400
        assert json.loads(reply.body) == f"Bad request - Action name not known: {action}"


@pytest.mark.anyio
async def test_another_search_language_is_refused_only_when_there_is_a_search() -> None:
    refused = await ask("datastore_search", resource_id=MEETINGS, q="audit", language="german")
    without_search = await ask("datastore_search", resource_id=MEETINGS, language="german")

    assert refused.status == 409
    assert "english" in error_of(refused)["language"][0]
    assert without_search.status == 200


@pytest.mark.anyio
@pytest.mark.parametrize("option", ["defType", "qf", "mm", "bf", "fq_list"])
async def test_a_search_option_that_is_not_supported_is_refused_by_name(option: str) -> None:
    reply = await ask("package_search", q="bicycle", **{option: "title"})

    assert reply.status == 409
    assert error_of(reply)[option] == ["The frozen portal does not support this search option"]


@pytest.mark.anyio
async def test_options_for_signed_in_users_change_nothing() -> None:
    plain = await ask("package_search", q="bicycle", rows="3")
    signed_in = await ask("package_search", q="bicycle", rows="3", include_private="true")

    assert signed_in == plain


@pytest.mark.anyio
async def test_now_is_the_time_of_the_recording() -> None:
    reply = await ask("package_search", fq="metadata_modified:[NOW TO *]", rows="0")

    assert json.loads(reply.body)["result"]["count"] == 0


@pytest.mark.anyio
async def test_the_same_request_gets_the_same_bytes() -> None:
    first = await ask("datastore_search", resource_id=MEETINGS, q="council", limit="50")
    second = await ask("datastore_search", resource_id=MEETINGS, q="council", limit="50")

    assert first == second


@pytest.mark.anyio
async def test_tied_rows_come_in_id_order() -> None:
    reply = await ask("datastore_search", resource_id=MEETINGS, sort="Term asc", fields="_id")

    records = json.loads(reply.body)["result"]["records"]
    assert [record["_id"] for record in records] == list(range(1, 101))


@pytest.mark.anyio
async def test_an_error_page_is_this_projects_own() -> None:
    page = (await ask("package_show", id="no-such-dataset")).body.decode()

    assert "stands in for the error page" in page
    assert "<img" not in page


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("filters", "message"),
    [
        ('{"Meeting No.": [[1]]}', "operator does not exist: numeric = text[]"),
        ('{"Meeting No.": "one"}', 'invalid input syntax for type numeric: "one"'),
        ('{"Meeting Date": "someday"}', 'invalid input syntax for type timestamp: "someday"'),
        ('{"Meeting Date": "2011-02-30"}', 'date/time field value out of range: "2011-02-30"'),
    ],
)
async def test_a_filter_value_the_column_cannot_hold_is_refused(filters: str, message: str) -> None:
    error = error_of(await ask("datastore_search", resource_id=MEETINGS, filters=filters))

    assert error["query"] == ["Invalid query"]
    assert error["info"] == {"orig": [f"{message}\n"]}


@pytest.mark.anyio
@pytest.mark.parametrize("day", ["2011-02-22", "Feb 22, 2011", "February 22 2011", "22 feb 2011"])
async def test_a_date_filter_reads_the_name_of_a_month_and_its_short_form(day: str) -> None:
    reply = await ask(
        "datastore_search", resource_id=MEETINGS, filters=json.dumps({"Meeting Date": day})
    )

    records = json.loads(reply.body)["result"]["records"]
    assert [record["Meeting Date"] for record in records] == ["2011-02-22T00:00:00"]
