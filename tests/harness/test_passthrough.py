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
SCHOOLS_TABLE = "199bba5c-242e-4968-ae7f-2e2147eaf235"
PERSONNEL_TABLE = "87cb1925-2dda-423c-a047-8989d908841f"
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
    assert notice == (
        f"The whole answer has {len(whole):,} characters; at most 4,000 are shown. "
        "Ask for fewer rows or fields. For the total, ask with limit 0.]"
    )
    assert '"total"' in whole
    assert '"total"' not in text


async def test_a_record_that_is_cut_says_how_to_get_its_tables() -> None:
    name = "parks-drinking-fountains"
    record, _ = await ask("package_show", {"id": name})
    example = re.search(r"call package_search with (\{.*\})\.\]$", record)
    assert example is not None
    assert FOUNTAINS_TABLE not in record

    params = json.loads(example.group(1).replace("NAME OF THE DATASET", name))
    as_told, is_error = await ask("package_search", params)

    assert not is_error
    assert FOUNTAINS_TABLE in as_told
    assert "[Cut here." not in as_told


@pytest.mark.parametrize(
    ("action", "params", "advice"),
    [
        ("package_search", {"q": "parks"}, "Ask for fewer rows, or for only the fields you need"),
        ("package_list", {}, "are shown. Ask for less.]"),
    ],
)
async def test_every_answer_that_is_cut_says_what_to_do(
    action: str, params: dict[str, Any], advice: str
) -> None:
    text, _ = await ask(action, params)

    assert len(text) == RESULT_CHARACTERS
    assert advice in text.partition("[Cut here.")[2]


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
    says(
        "distinct: true to drop repeated rows, but only within the page returned",
        "or with distinct the number of all different ones",
        "q: words, most of which a dataset must contain, so use few",
    )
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


def says(*statements: str) -> None:
    """Check that the description still makes the statements that a test shows to be true."""
    for statement in statements:
        assert " ".join(statement.split()) in " ".join(DESCRIPTION.split())


async def rows_found(table: str, **params: Any) -> int:
    return (await result_of("datastore_search", resource_id=table, **params, limit=0))["total"]


async def test_a_search_for_rows_works_as_the_description_says() -> None:
    """The portal keeps words as written but looks for their stems, unless it is told not to."""
    says(
        "q: words that a row must all have.",
        'As plain text it looks in whole rows; always give language: "simple" with that, or it '
        "misses many words the rows contain.",
        "As an object from column name to words, as one text and not a list, it looks in that "
        "column, and also finds other forms of the words, such as the plural.",
        'Without language: "simple", common words',
        "with it, only the words as written are found.",
    )
    in_rows = "Executive Committee"
    assert await rows_found(MEETINGS_TABLE, q=in_rows) == 0
    assert await rows_found(MEETINGS_TABLE, q=in_rows, language="simple") == 44
    # Every word has to be there, in any order.
    assert await rows_found(MEETINGS_TABLE, q="Committee Executive", language="simple") == 44
    assert await rows_found(MEETINGS_TABLE, q=f"{in_rows} zebra", language="simple") == 0

    # In one column other forms are found, and with language "simple" they are not.
    plural = {"Decision Body": "committees"}
    assert await rows_found(MEETINGS_TABLE, q=plural) == 325
    assert await rows_found(MEETINGS_TABLE, q=plural, language="simple") == 0
    elsewhere = {"Term": "committee"}
    assert await rows_found(MEETINGS_TABLE, q=elsewhere) == 0


@pytest.mark.parametrize("word", ["S", "no", "other", "all"])
async def test_common_words_are_ignored_as_the_description_says(word: str) -> None:
    says(
        "common words such as no, other or all and some single letters are ignored, and a search "
        "for them alone finds nothing"
    )
    table, column = SCHOOLS_TABLE, "TCDSB_LEVEL"
    secondary = await rows_found(table, filters={column: "S"})
    assert secondary == 31

    assert await rows_found(table, q={column: word}) == 0
    if word == "S":
        assert await rows_found(table, q={column: word}, language="simple") == secondary
    # Beside another word it makes no difference: the search is not narrowed by it.
    alone = await rows_found(MEETINGS_TABLE, q={"Decision Body": "executive"})
    assert await rows_found(MEETINGS_TABLE, q={"Decision Body": f"executive {word}"}) == alone > 0


async def test_a_filter_takes_the_exact_value_or_a_list_as_the_description_says() -> None:
    says(
        "filters: an object from column name to exact value, upper and lower case included, or to "
        "a list of values."
    )
    column = "TCDSB_LEVEL"
    assert await rows_found(SCHOOLS_TABLE, filters={column: "s"}) == 0
    levels = await result_of(
        "datastore_search", resource_id=SCHOOLS_TABLE, fields=column, distinct=True, limit=10
    )
    first, second = [row[column] for row in levels["records"] if row[column]][:2]
    one = await rows_found(SCHOOLS_TABLE, filters={column: first})
    other = await rows_found(SCHOOLS_TABLE, filters={column: second})
    assert await rows_found(SCHOOLS_TABLE, filters={column: [first, second]}) == one + other


async def test_numbers_in_a_text_column_sort_as_text_as_the_description_says() -> None:
    says(
        "A column of type text sorts as text even if it holds numbers, so the largest number does "
        "not come first."
    )
    column = "COUNT_"
    recorded = toronto_snapshot().table(PERSONNEL_TABLE)
    assert recorded is not None
    (place,) = [n for n, field in enumerate(recorded.fields) if field["id"] == column]
    assert recorded.fields[place]["type"] == "text"
    largest = max(int(row[place]) for row in recorded.records if (row[place] or "").isdigit())

    sort = f"{column} desc nulls last"
    found = await result_of(
        "datastore_search", resource_id=PERSONNEL_TABLE, sort=sort, limit=1, fields=column
    )

    assert (found["records"], largest) == ([{column: "94"}], 5031)


async def test_the_forms_of_rows_are_as_the_description_says() -> None:
    says(
        "csv is usually the shortest, but has no header, and its values stand in the order of "
        "fields."
    )
    request = {"resource_id": MEETINGS_TABLE, "limit": 5, "fields": "Term,Decision Body"}
    sizes = {}
    for form in ("objects", "lists", "csv"):
        text, is_error = await ask("datastore_search", {**request, "records_format": form})
        assert not is_error
        sizes[form] = len(text)
    assert sizes["csv"] < sizes["lists"] < sizes["objects"]

    rows = await result_of("datastore_search", **request)
    as_csv = await result_of("datastore_search", **request, records_format="csv")
    (first, *_) = rows["records"]
    assert as_csv["records"].splitlines()[0] == f"{first['Term']},{first['Decision Body']}"


async def test_a_page_starts_and_ends_as_the_description_says() -> None:
    says(
        "limit and offset: page size (100 if not given) and offset.",
        "rows and start: page size and offset.",
    )
    table = {"resource_id": LICENCES_TABLE, "fields": "_id", "sort": "_id"}
    whole = await result_of("datastore_search", **table)
    second = await result_of("datastore_search", **table, limit=2, offset=1)
    assert len(whole["records"]) == 100
    assert second["records"] == whole["records"][1:3]

    names = {"fl": "name", "q": "parks"}
    several = await result_of("package_search", **names, rows=4)
    middle = await result_of("package_search", **names, rows=2, start=1)
    assert middle["results"] == several["results"][1:3]


async def test_the_catalogue_is_searched_as_the_description_says() -> None:
    says(
        "no colon, which would make the word before it the name of a field.",
        "fq: a filter such as title:parks.",
        'sort: such as "metadata_modified desc".',
        "facet.field: a list of fields to count values of.",
    )
    in_title = await result_of("package_search", fq="title:parks", fl="name,title", rows=50)
    assert in_title["count"] == len(in_title["results"]) > 1
    assert all("park" in found["title"].casefold() for found in in_title["results"])

    newest = await result_of(
        "package_search", sort="metadata_modified desc", fl="name,metadata_modified", rows=5
    )
    moments = [found["metadata_modified"] for found in newest["results"]]
    assert moments == sorted(moments, reverse=True)
    changed_last = max(toronto_snapshot().datasets, key=lambda each: each["metadata_modified"])
    assert newest["results"][0]["name"] == changed_last["name"]

    fields = {"facet.field": ["organization", "res_format"]}
    counted = await result_of("package_search", q="drinking water", rows=0, **fields)
    assert set(counted["search_facets"]) == {"organization", "res_format"}

    title = "Parks Drinking Water Sources"
    assert (await result_of("package_search", q=title, rows=0))["count"] > 0
    with_colon = title.replace("Parks", "Parks:")
    assert (await result_of("package_search", q=with_colon, rows=0))["count"] == 0


async def test_empty_values_come_first_in_desc_as_the_description_says() -> None:
    says(
        'sort: such as "COLUMN desc nulls last"; without "nulls last", desc puts empty values '
        "first."
    )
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
    says(
        '"total" is the number of all matching rows',
        "It stands at the end and is lost when the answer is cut, so ask for a count with limit 0.",
    )
    request = {"resource_id": LICENCES_TABLE, "limit": 0}
    watched = WatchedPortal(toronto_portal())

    async with Client(build_passthrough_server(watched)) as client:
        await client.call_tool(TOOL_NAME, {"action": "datastore_search", "params": request})
    result = await result_of("datastore_search", **request)

    assert result["records"] == []
    assert result["total"] == 588
    assert watched.tables_read == [LICENCES_TABLE]
