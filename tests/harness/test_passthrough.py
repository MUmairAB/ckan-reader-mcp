"""The passthrough baseline hands on what the portal says, cut to size, and says when it did."""

import json
import re
from typing import Any

import pytest
from mcp import Client

from eval.harness.agent import RESULT_CHARACTERS, WatchedPortal
from eval.harness.passthrough import (
    DESCRIPTION,
    EXAMPLE,
    FIND_TABLES,
    GIVEN_TWICE,
    LOOK_AT_A_ROW,
    NO_ACTION,
    NOT_AN_OBJECT,
    TOOL_NAME,
    build_passthrough_server,
    query_text,
)
from tests.support.recorded_answers import toronto_portal, toronto_snapshot

pytestmark = pytest.mark.anyio
LICENCES_TABLE = "4d985c1d-9c7e-4f74-9864-73214f45eb4a"
MEETINGS_TABLE = "947a2b82-4062-4f82-a29c-ae55665d95e7"
PILLARS_TABLE = "2ee41858-5bbd-4073-98bf-7d46430bb1b9"
FOUNTAINS_TABLE = "446a7745-78fb-4e37-b6c8-71f9967e09eb"
DEAD_FOUNTAINS_TABLE = "b470ba3d-9510-4277-aa13-c3b75fde7c56"
ONE_ROW = {"resource_id": LICENCES_TABLE, "limit": 1}


async def ask(action: str, params: Any = None) -> tuple[str, bool]:
    """Call the baseline's tool; return the text and whether it is an error."""
    arguments = {"action": action} | ({} if params is None else {"params": params})
    async with Client(build_passthrough_server(toronto_portal())) as client:
        result = await client.call_tool(TOOL_NAME, arguments)
    (block,) = result.content
    assert block.type == "text"
    return block.text, bool(result.is_error)


async def portal_says(action: str, params: dict[str, str]) -> str:
    return (await toronto_portal().get(action, params)).body.decode()


async def test_the_server_has_one_read_only_tool() -> None:
    async with Client(build_passthrough_server(toronto_portal())) as client:
        (tool,) = (await client.list_tools()).tools

    assert tool.name == TOOL_NAME
    assert tool.description == DESCRIPTION
    assert tool.annotations is not None
    assert tool.annotations.read_only_hint
    assert set(tool.input_schema["properties"]) == {"action", "params"}


@pytest.mark.parametrize(
    ("action", "params"),
    [
        ("datastore_search", {"resource_id": LICENCES_TABLE, "limit": "1"}),
        ("datastore_info", {"id": LICENCES_TABLE}),
        ("resource_show", {"id": LICENCES_TABLE}),
        ("package_search", {"q": "bicycle", "rows": "3", "fl": "name"}),
        ("package_list", {"limit": "3"}),
        ("datastore_search", {"resource_id": LICENCES_TABLE, "sort": "MONTH"}),
        ("package_show", {"id": "no-such-dataset"}),
        ("package_delete", {}),
    ],
)
async def test_the_portals_own_words_are_passed_on_and_no_others(
    action: str, params: dict[str, str]
) -> None:
    reply = await toronto_portal().get(action, params)
    status = "" if reply.status == 200 else f"HTTP {reply.status}\n"

    text, is_error = await ask(action, params)

    assert text == status + reply.body.decode()
    assert is_error is (reply.status != 200)


async def test_a_long_answer_is_cut_to_the_size_allowed_and_says_so() -> None:
    whole = await portal_says("datastore_search", {"resource_id": LICENCES_TABLE})

    text, is_error = await ask("datastore_search", {"resource_id": LICENCES_TABLE})

    assert not is_error
    assert len(text) == RESULT_CHARACTERS
    kept, _, notice = text.partition("\n[Cut here. ")
    assert whole.startswith(kept)
    assert f"The whole answer has {len(whole):,} characters" in notice


@pytest.mark.parametrize(
    ("action", "params", "status", "says"),
    [
        ("datastore_search", {}, 409, "Missing value"),
        ("datastore_search", {**ONE_ROW, "filters": {"YEAR": 2015}}, 409, "YEAR"),
        ("datastore_search", {"resource_id": "marriages"}, 404, "Page not found"),
        ("package_show", {"id": "../../etc/passwd"}, 404, "Page not found"),
        ("datastore_search_sql", {"sql": "select 1"}, 404, "Page not found"),
        ("package_delete", {"id": "tcdsb-schools"}, 400, "Action name not known"),
        ("../package_show", {"id": "tcdsb-schools"}, 400, "Action name not known"),
    ],
)
async def test_what_the_portal_refuses_is_an_error(
    action: str, params: dict[str, Any], status: int, says: str
) -> None:
    text, is_error = await ask(action, params)

    assert is_error
    assert text.startswith(f"HTTP {status}\n")
    assert says in text


@pytest.mark.parametrize(
    ("name", "value", "text"),
    [
        ("q", "parks", "parks"),
        ("limit", 5, "5"),
        ("distinct", True, "true"),
        (
            "filters",
            {"YEAR": 2015, "Name": ["Café", None]},
            '{"YEAR": 2015, "Name": ["Café", null]}',
        ),
        ("facet.field", ["organization"], '["organization"]'),
        ("fields", ["Decision Body", "Term"], "Decision Body,Term"),
        ("fields", "Decision Body,Term", "Decision Body,Term"),
        ("sort", ["Term desc", "_id"], "Term desc,_id"),
        ("fl", ["name", "title"], "name,title"),
    ],
)
def test_parameters_are_written_as_the_portal_reads_them(name: str, value: Any, text: str) -> None:
    assert query_text(name, value) == text


async def test_parameters_may_come_as_json_text_and_empty_ones_are_left_out() -> None:
    expected = await ask("datastore_search", ONE_ROW)

    assert await ask("datastore_search", json.dumps(ONE_ROW)) == expected
    assert await ask("datastore_search", {**ONE_ROW, "sort": None}) == expected


@pytest.mark.parametrize(
    ("arguments", "says"),
    [
        ({"params": {"q": "parks"}}, NO_ACTION),
        ({"action": None, "params": {}}, NO_ACTION),
        ({"action": 7}, NO_ACTION),
        ({"params": {"action": ["package_search"]}}, NO_ACTION),
        ({"action": "datastore_search", "params": ONE_ROW, "limit": 2}, f"{GIVEN_TWICE} limit"),
        (
            {"action": "package_show", "params": {"action": "package_search", "id": "x"}},
            f"{GIVEN_TWICE} action",
        ),
        (
            {"action": "datastore_search", "params": {"params": ONE_ROW, "limit": 2}},
            f"{GIVEN_TWICE} limit",
        ),
        ({"params": {"action": "package_search", "params": ["parks"]}}, NOT_AN_OBJECT),
        ({"params": {"params": {"q": "parks"}}}, NO_ACTION),
        ({"action": "package_search", "params": '{"q": parks}'}, NOT_AN_OBJECT),
        ({"action": "package_search", "params": '["parks"]'}, NOT_AN_OBJECT),
        ({"action": "package_search", "params": ["parks"]}, NOT_AN_OBJECT),
        ({"action": "package_search", "params": 5}, NOT_AN_OBJECT),
    ],
)
async def test_a_call_of_the_wrong_shape_is_told_the_right_one(
    arguments: dict[str, Any], says: str
) -> None:
    watched = WatchedPortal(toronto_portal())

    async with Client(build_passthrough_server(watched)) as client:
        result = await client.call_tool(TOOL_NAME, arguments)

    (block,) = result.content
    assert block.type == "text"
    assert block.text == says
    assert result.is_error
    assert watched.tables_read == []
    assert watched.failure is None


async def ask_example(example: str, **filled_in: Any) -> str:
    """Make a call the description shows, with its placeholders filled in."""
    assert example in DESCRIPTION
    call = json.loads(example)
    text, is_error = await ask(call["action"], call["params"] | filled_in)
    assert not is_error
    return text


async def test_the_three_steps_in_the_description_lead_from_words_to_rows() -> None:
    found = await ask_example(FIND_TABLES, q="marriage licence")
    first_address = re.search(r"/datastore/dump/([0-9a-f-]{36})", found)
    assert first_address is not None
    table = first_address.group(1)
    assert table == LICENCES_TABLE

    looked_at = await ask_example(LOOK_AT_A_ROW, resource_id=table)
    (row,) = json.loads(looked_at)["result"]["records"]
    assert {"CIVIC_CENTRE", "TIME_PERIOD"} < set(row)

    scarborough = {"filters": {"CIVIC_CENTRE": "SC"}, "fields": "CIVIC_CENTRE,TIME_PERIOD"}
    read = await ask_example(EXAMPLE, resource_id=table, **scarborough, limit=0)
    assert json.loads(read)["result"]["total"] == 126


async def test_the_short_search_shows_the_table_that_a_whole_record_hides() -> None:
    """A record can begin with old files whose tables are gone, and be cut before the right one."""
    words = "parks drinking water"
    whole, _ = await ask("package_search", {"q": words, "rows": 3})
    short = await ask_example(FIND_TABLES, q=words)

    assert DEAD_FOUNTAINS_TABLE in whole
    assert FOUNTAINS_TABLE not in whole
    assert DEAD_FOUNTAINS_TABLE not in short
    assert FOUNTAINS_TABLE in short

    text, is_error = await ask("datastore_search", {"resource_id": DEAD_FOUNTAINS_TABLE})
    assert is_error
    assert "Page not found" in text
    await ask_example(LOOK_AT_A_ROW, resource_id=FOUNTAINS_TABLE)


@pytest.mark.parametrize(
    "arguments",
    [
        {"params": {"action": "datastore_search", **ONE_ROW}},
        {"action": None, "params": {"action": "datastore_search", **ONE_ROW}},
        {"params": json.dumps({"action": "datastore_search", **ONE_ROW})},
        {"action": "datastore_search", **ONE_ROW},
        {"action": "datastore_search", "params": {"resource_id": LICENCES_TABLE}, "limit": 1},
        {"action": "datastore_search", "params": {"action": "datastore_search", **ONE_ROW}},
        {"action": "datastore_search", "params": ONE_ROW, "limit": 1, "q": None},
        {"params": {"action": "datastore_search", "params": ONE_ROW}},
        {"action": "datastore_search", "params": {"params": ONE_ROW}},
        {"params": {"action": "datastore_search", "params": json.dumps(ONE_ROW)}},
        {"params": {"params": ONE_ROW, "limit": 1}, "action": "datastore_search"},
        {"action": "datastore_search", "params": {"params": None, **ONE_ROW}},
    ],
)
async def test_a_call_that_can_be_read_in_one_way_only_is_taken(arguments: dict[str, Any]) -> None:
    """Models mix up what goes inside `params`; that is no fault of the portal's API."""
    async with Client(build_passthrough_server(toronto_portal())) as client:
        result = await client.call_tool(TOOL_NAME, arguments)

    (block,) = result.content
    assert block.type == "text"
    assert (block.text, bool(result.is_error)) == await ask("datastore_search", ONE_ROW)
    assert not result.is_error


async def result_of(action: str, **params: Any) -> dict[str, Any]:
    """Return the `result` of a request whose answer is short enough to be whole."""
    text, is_error = await ask(action, params)
    assert not is_error
    return json.loads(text)["result"]


async def test_what_the_description_warns_of_is_so() -> None:
    """The portal's surprises are told to the model, so they have to be real."""
    as_text = await result_of(
        "datastore_search", resource_id=MEETINGS_TABLE, q="committee", limit=0
    )
    in_column = {"Decision Body": "committees"}
    by_column = await result_of(
        "datastore_search", resource_id=MEETINGS_TABLE, q=in_column, limit=0
    )
    assert as_text["total"] == 0
    assert by_column["total"] == 325

    areas = {"resource_id": PILLARS_TABLE, "fields": ["BIA"], "distinct": True}
    first_page = await result_of("datastore_search", **areas)
    everything = await result_of("datastore_search", **areas, limit=1000)
    assert len(first_page["records"]) < len(everything["records"]) == first_page["total"]

    few = await result_of("package_search", q="parks water", rows=0)
    many = await result_of("package_search", q="parks water zebra", rows=0)
    none = await result_of("package_search", q="parks zebra", rows=0)
    assert few["count"] == many["count"] > none["count"] == 0


async def test_empty_values_come_first_in_desc_as_the_description_says() -> None:
    snapshot = toronto_snapshot()
    table, column = next(
        (table_id, field["id"])
        for table_id in snapshot.manifest.tables
        if (recorded := snapshot.table(table_id)) is not None
        for place, field in enumerate(recorded.fields)
        if field["type"] == "numeric" and None in {row[place] for row in recorded.records}
    )
    request = {"resource_id": table, "fields": [column], "limit": 1}

    plain = await result_of("datastore_search", **request, sort=f"{column} desc")
    nulls_last = await result_of("datastore_search", **request, sort=f"{column} desc nulls last")

    assert plain["records"] == [{column: None}]
    assert nulls_last["records"] != [{column: None}]


async def test_table_addresses_are_as_reliable_as_the_description_says() -> None:
    addressed = {
        resource["id"]
        for dataset in toronto_snapshot().datasets
        for resource in dataset["resources"]
        if (resource.get("url") or "").endswith(f"/datastore/dump/{resource['id']}")
    }
    tables = set(toronto_snapshot().manifest.tables)
    assert len(tables & addressed) > 0.9 * len(tables)
    assert addressed - tables

    text, is_error = await ask("datastore_search", {"resource_id": min(addressed - tables)})
    assert is_error
    assert "Page not found" in text


async def test_every_action_the_description_lists_is_answered() -> None:
    actions = re.findall(r"^- (\w+) ", DESCRIPTION, re.MULTILINE)
    schools = next(
        dataset for dataset in toronto_snapshot().datasets if dataset["name"] == "tcdsb-schools"
    )
    params = {
        "package_search": {"q": "parks", "rows": 1, "fl": "name,title,notes,res_name,res_url"},
        "package_show": {"id": schools["name"]},
        "datastore_search": {**ONE_ROW, "records_format": "csv", "distinct": True},
        "datastore_info": {"id": LICENCES_TABLE},
        "resource_show": {"id": schools["resources"][0]["id"]},
        "package_list": {"limit": 3, "offset": 3},
    }

    assert set(actions) == set(params)
    for action in actions:
        text, is_error = await ask(action, params[action])
        assert not is_error, text


async def test_a_count_without_any_row_is_given_and_is_a_reading_of_the_table() -> None:
    request = {"resource_id": LICENCES_TABLE, "limit": 0}
    watched = WatchedPortal(toronto_portal())

    async with Client(build_passthrough_server(watched)) as client:
        await client.call_tool(TOOL_NAME, {"action": "datastore_search", "params": request})
    result = await result_of("datastore_search", **request)

    assert result["records"] == []
    assert result["total"] == 588
    assert watched.tables_read == [LICENCES_TABLE]
