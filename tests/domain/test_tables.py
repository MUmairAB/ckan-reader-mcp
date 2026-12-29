"""Tables are described and queried within bounds, by names and values that were checked."""

import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from ckan_reader_mcp.aggregate import aggregate_table
from ckan_reader_mcp.bounds import RESULT_CHARACTERS, size
from ckan_reader_mcp.config import TORONTO
from ckan_reader_mcp.errors import ArgumentError, UnexpectedAnswerError, UnknownTableError
from ckan_reader_mcp.tables import (
    CELL_CHARACTERS,
    COLUMN_NOTE_CHARACTERS,
    COLUMNS_LISTED,
    CUT_CELLS_NOTE,
    CUT_REMARKS_NOTE,
    MIDNIGHT_NOTE,
    MISSING_TEXT_NOTE,
    MOST_ROWS,
    describe_table,
    query_table,
)
from ckan_reader_mcp.upstream.ckan import CkanClient
from tests.support.portals import TABLE, SayingPortal, said, small_client
from tests.support.recorded_answers import toronto_portal, toronto_snapshot

pytestmark = pytest.mark.anyio
MEETINGS = "947a2b82-4062-4f82-a29c-ae55665d95e7"
FOUNTAINS = "446a7745-78fb-4e37-b6c8-71f9967e09eb"
PERSONNEL = "87cb1925-2dda-423c-a047-8989d908841f"
KINDS = {"NAME": "text", "SIZE": "int4", "COST": "numeric", "OPENED": "date", "SEEN": "timestamp"}
THINGS = [
    ["Oak", 3, 1.5, "2020-01-31", "2020-01-31T10:00:00"],
    ["oak", 10, 2, "2021-02-01", "2021-02-01T00:00:00"],
    ["None", None, None, None, None],
    ["Ash tree", 9, 0.25, "2019-12-01", "2019-12-01T23:59:59"],
]


@pytest.fixture
def client() -> CkanClient:
    return CkanClient(TORONTO, toronto_portal())


@pytest.fixture
def things(tmp_path: Path) -> CkanClient:
    return small_client(tmp_path, KINDS, THINGS)


def saying_client(fields: dict[str, str], rows: list[dict[str, Any]], **page: Any) -> CkanClient:
    """Return a client for a portal that gives these rows to any request for rows."""
    return CkanClient(TORONTO, saying_portal(fields, rows, **page))


def saying_portal(fields: dict[str, str], rows: list[dict[str, Any]], **page: Any) -> SayingPortal:
    listed = [{"id": name, "type": kind} for name, kind in fields.items()]
    return SayingPortal(
        resource_show=said({"id": TABLE, "package_id": "x1"}),
        package_show=said({"id": "x1", "name": "x1"}),
        datastore_search=said({"fields": listed, "records": rows, "total": len(rows)} | page),
    )


async def names(client: CkanClient, **arguments: Any) -> list[Any]:
    """Return the NAME of each row found."""
    return [row["NAME"] for row in (await query_table(client, TABLE, **arguments)).rows]


async def test_a_table_is_described_by_columns_and_first_rows(client: CkanClient) -> None:
    table = await describe_table(client, PERSONNEL)

    assert (table.name, table.rows) == ("Personnel by Command", 76)
    assert [(column.name, column.type, column.note) for column in table.columns] == [
        ("YEAR", "integer", "Year"),
        ("COMMAND", "text", "Command associated with the personnel"),
        ("COUNT_", "text", "Total Count"),
    ]
    assert table.sample_rows[0] == {"YEAR": 2014, "COMMAND": "Board", "COUNT_": "7"}
    assert len(table.sample_rows) == 3
    assert (table.next_offset, table.notes) == (None, [])
    assert table.source.dataset_id == "police-annual-statistical-report-personnel-by-command"


async def test_every_recorded_table_fits_and_lists_every_column(client: CkanClient) -> None:
    for table_id, kept in toronto_snapshot().manifest.tables.items():
        recorded = toronto_snapshot().table(table_id)
        assert recorded is not None
        listed: list[str] = []
        offset: int | None = 0
        while offset is not None:
            page = await describe_table(client, table_id, offset=offset)
            assert size(page) <= RESULT_CHARACTERS
            listed += [column.name for column in page.columns]
            offset = page.next_offset
        assert page.rows == kept.rows
        assert listed == [field["id"] for field in recorded.fields if field["id"] != "_id"]


async def test_the_rows_of_every_recorded_table_fit_and_join(client: CkanClient) -> None:
    """The first two pages of each table, each cut where it has to be."""
    for table_id in toronto_snapshot().manifest.tables:
        recorded = toronto_snapshot().table(table_id)
        assert recorded is not None
        first = await query_table(client, table_id, limit=MOST_ROWS)
        assert size(first) <= RESULT_CHARACTERS
        assert first.total == len(recorded.records)
        assert first.rows
        if len(first.rows) < first.total:
            assert first.next_offset == len(first.rows)
            then = await query_table(client, table_id, limit=1, offset=first.next_offset)
            ordered = sorted(recorded.records)
            whole = dict(
                zip(
                    [field["id"] for field in recorded.fields],
                    ordered[first.next_offset],
                    strict=True,
                )
            )
            for name, cell in then.rows[0].items():
                assert cell == whole[name] or str(whole[name]).startswith(cell.rstrip("…"))


async def test_a_wide_table_lists_its_columns_in_pages(tmp_path: Path) -> None:
    wide = {f"COLUMN {number}": "text" for number in range(120)}
    client = small_client(
        tmp_path, wide, [["x" * 300] * 120], remarks=dict.fromkeys(wide, "y" * 300)
    )

    first = await describe_table(client, TABLE)

    assert size(first) <= RESULT_CHARACTERS
    assert 0 < len(first.columns) <= COLUMNS_LISTED
    assert first.next_offset == len(first.columns)
    assert first.sample_rows == []
    assert first.notes == [
        CUT_REMARKS_NOTE,
        f"{len(first.columns)} of 120 columns listed. For more, call again with "
        f"offset {len(first.columns)}.",
        "Some sample rows did not fit. query_table shows rows.",
    ]
    past = await describe_table(client, TABLE, offset=120)
    assert (past.columns, past.sample_rows, past.next_offset) == ([], [], None)
    assert past.notes == ["offset is past the last column. There are 120."]


@pytest.mark.parametrize(("length", "is_cut"), [(120, False), (121, True)])
async def test_a_remark_that_was_cut_is_pointed_out(
    tmp_path: Path, length: int, is_cut: bool
) -> None:
    remark = f"  {'y' * 60}\n{'z' * (length - 61)} "
    client = small_client(tmp_path, {"A": "text"}, [["a"]], remarks={"A": remark})

    table = await describe_table(client, TABLE)

    note = table.columns[0].note
    assert note is not None
    assert len(note) == COLUMN_NOTE_CHARACTERS
    assert note.endswith("…") == is_cut
    assert table.notes == ([CUT_REMARKS_NOTE] if is_cut else [])


async def test_a_cut_remark_is_pointed_out_on_its_own_page_only(tmp_path: Path) -> None:
    names = [f"C{number}" for number in range(COLUMNS_LISTED + 2)]
    remarks = dict.fromkeys(names, "short") | {names[0]: "y" * 300}
    client = small_client(tmp_path, dict.fromkeys(names, "int4"), [], remarks=remarks)

    first = await describe_table(client, TABLE)
    then = await describe_table(client, TABLE, offset=COLUMNS_LISTED)

    assert CUT_REMARKS_NOTE in first.notes
    assert (len(then.columns), then.notes) == (2, [])


@pytest.mark.parametrize(("columns", "characters"), [(15, 200), (30, 80), (70, 30)])
async def test_long_cells_are_cut_further_before_a_column_is_left_out(
    tmp_path: Path, columns: int, characters: int
) -> None:
    wide = {f"C{number}": "text" for number in range(columns)}
    client = small_client(tmp_path, wide, [["x" * 300] * columns] * 2)

    found = await query_table(client, TABLE)

    assert characters in CELL_CHARACTERS
    assert found.rows[0] == dict.fromkeys(wide, "x" * (characters - 1) + "…")
    assert CUT_CELLS_NOTE in found.notes
    assert size(found) <= RESULT_CHARACTERS


async def test_a_row_that_is_too_wide_loses_columns_and_says_so(tmp_path: Path) -> None:
    wide = {f"COLUMN {number}": "text" for number in range(120)}
    client = small_client(tmp_path, wide, [["x" * 300] * 120, ["y" * 300] * 120])

    found = await query_table(client, TABLE)

    assert size(found) <= RESULT_CHARACTERS
    assert found.total == 2
    ((shown),) = [len(row) for row in found.rows]
    assert 0 < shown < 120
    assert f"Only the first {shown} of 120 columns fit. Name the ones you need in columns." in (
        found.notes
    )
    named = await query_table(client, TABLE, columns=["COLUMN 119"])
    assert [row["COLUMN 119"][:1] for row in named.rows] == ["x", "y"]


async def test_filters_select_rows_and_count_them_all(client: CkanClient) -> None:
    meeting = {"Decision Body": "Executive Committee", "Meeting Date": "2011-09-19"}
    found = await query_table(client, MEETINGS, filters=meeting)

    assert found.total == 1
    assert found.rows[0]["No. of Agenda Items"] == 16
    assert "_id" not in found.rows[0]
    assert (found.next_offset, found.notes) == (None, [])


async def test_limit_zero_only_counts(client: CkanClient) -> None:
    found = await query_table(client, PERSONNEL, filters={"YEAR": 2020}, limit=0)

    assert (found.total, found.rows, found.next_offset, found.notes) == (8, [], None, [])


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        ({"NAME": "Oak"}, ["Oak"]),
        ({"NAME": ["Oak", "oak"]}, ["Oak", "oak"]),
        ({"name": "Oak"}, ["Oak"]),
        ({"SIZE": 10}, ["oak"]),
        ({"SIZE": "10"}, ["oak"]),
        ({"SIZE": 10.0}, ["oak"]),
        ({"SIZE": [3, "9"]}, ["Oak", "Ash tree"]),
        ({"COST": 1.5}, ["Oak"]),
        ({"COST": "2.0"}, ["oak"]),
        ({"OPENED": "2020-01-31"}, ["Oak"]),
        ({"OPENED": "2020-01-31T00:00:00"}, ["Oak"]),
        ({"SEEN": "2021-02-01"}, ["oak"]),
        ({"SEEN": "2020-01-31 10:00"}, ["Oak"]),
        ({"SEEN": "2020-01-31T10:00:00.000000"}, ["Oak"]),
        ({"SEEN": "2020-01-31T10:00:00Z"}, ["Oak"]),
        ({"SEEN": "2020-01-31T10:00-0000"}, ["Oak"]),
        ({"SEEN": "2020-01-31T10:00:00.000+00:00"}, ["Oak"]),
        ({"SEEN": "2020-01-31T10:00:00.5"}, []),
        ({"NAME": ""}, []),
        ({"NAME": ["", "Oak"]}, ["Oak"]),
        ({"NAME": "Oak", "SIZE": 9}, []),
        ({}, ["Oak", "oak", "None", "Ash tree"]),
        (None, ["Oak", "oak", "None", "Ash tree"]),
    ],
)
async def test_a_filter_is_compared_as_its_column_is(
    things: CkanClient, filters: Any, expected: list[str]
) -> None:
    assert await names(things, filters=filters) == expected


@pytest.mark.parametrize(
    ("filters", "problem"),
    [
        ({"COLOUR": "red"}, "filter 1: this table has no column with that name"),
        ({"NAME": "Oak", "_id": 1}, "filter 2: this table has no column with that name"),
        ({"SIZE": "large"}, "filter 1: this column holds numbers"),
        ({"SIZE": True}, "filter 1: this column holds numbers"),
        ({"SIZE": None}, "filter 1: null is no value to look for"),
        ({"SIZE": [3, None]}, "filter 1: null is no value to look for"),
        ({"SIZE": "9" * 41}, "filter 1: this column holds numbers"),
        ({"SIZE": "9" * 5000}, "filter 1: this column holds numbers"),
        ({"SIZE": float("nan")}, "filter 1: this column holds numbers"),
        ({"SIZE": float("inf")}, "filter 1: this column holds numbers"),
        ({"SIZE": 10**400}, "filter 1: this column holds numbers"),
        ({"SIZE": {"$gt": 3}}, "filter 1: this column holds numbers"),
        ({"SIZE": [3, [4]]}, "filter 1: this column holds numbers"),
        ({"OPENED": 2020}, "filter 1: this column holds dates, so the value must be a full date"),
        ({"OPENED": "2020"}, "filter 1: this column holds dates, so the value must be a full"),
        ({"OPENED": ""}, "filter 1: this column holds dates, so"),
        ({"SEEN": "2020-02-30"}, "filter 1: this column holds dates with a time"),
        ({"SEEN": "2020-01-31T10:00:00+99:00"}, "filter 1: this column holds dates with a time"),
        ({"SEEN": "2020-01-31T10:00:00 UTC"}, "filter 1: this column holds dates with a time"),
        ({"SEEN": "2020-01-31T10:00:00+05:00"}, "filter 1: this column's times have no time zone"),
        ({"OPENED": "2020-01-31T00:00-04"}, "filter 1: this column's times have no time zone"),
        ({"NAME": None}, "filter 1: null is no value to look for"),
        ({"NAME": "Oak", "name": "oak"}, "filter 2: an earlier filter names the same column"),
        ({"NAME": {"a": 1}}, "filter 1: this column holds text"),
        ({"NAME": "a\0b"}, "filter 1: this column holds text"),
        ({"NAME": "\ud800"}, "filter 1: this column holds text"),
        ({"NAME": []}, "filter 1: a list must have from 1 to 20 values"),
        ({"NAME": ["x"] * 21}, "filter 1: a list must have from 1 to 20 values"),
        ({"NAME": "x" * 2000}, "are too long"),
        ({f"C{number}": 1 for number in range(11)}, "must be an object of at most 10 columns"),
        ("NAME=Oak", "must be an object"),
        ([["NAME", "Oak"]], "must be an object"),
    ],
)
async def test_a_filter_that_cannot_be_used_is_explained(
    things: CkanClient, filters: Any, problem: str
) -> None:
    with pytest.raises(ArgumentError) as refused:
        await query_table(things, TABLE, filters=filters)
    assert str(refused.value).startswith(f"filters: {problem}")


@pytest.mark.parametrize(
    ("arguments", "name", "problem"),
    [
        ({"columns": ["NAME", "COLOUR"]}, "columns", "item 2: this table has no column"),
        ({"columns": "NAME"}, "columns", "must be a list"),
        ({"columns": [None]}, "columns", "item 1: this table has no column"),
        ({"columns": ["NAME"] * 51}, "columns", "must be a list of at most 50"),
        ({"sort_by": "COLOUR"}, "sort_by", "this table has no column"),
        ({"sort_by": 'NAME" desc, "SIZE'}, "sort_by", "this table has no column"),
        ({"sort_by": ["NAME"]}, "sort_by", "this table has no column"),
        ({"descending": "yes"}, "descending", "must be true or false"),
        ({"limit": -1}, "limit", "must be a whole number from 0 to 50"),
        ({"limit": 51}, "limit", "must be a whole number from 0 to 50"),
        ({"offset": -1}, "offset", "must be a whole number from 0 to 10,000,000"),
        ({"search": "!!"}, "search", "must contain at least one word"),
        ({"search": {"NAME": "Oak"}}, "search", "must be text"),
        ({"search": "x" * 201}, "search", "must be text of at most 200"),
    ],
)
async def test_any_other_argument_that_cannot_be_used_is_explained(
    things: CkanClient, arguments: dict[str, Any], name: str, problem: str
) -> None:
    with pytest.raises(ArgumentError) as refused:
        await query_table(things, TABLE, **arguments)
    assert refused.value.argument == name
    assert str(refused.value).startswith(f"{name}: {problem}")


@pytest.mark.parametrize(
    "table_id",
    ["../../etc/passwd", "/datastore/dump/x", "Personnel by Command", f"{TABLE}?x", "", None, 5],
)
async def test_what_cannot_be_a_table_id_is_not_sent(table_id: Any) -> None:
    portal = SayingPortal()

    with pytest.raises(ArgumentError, match=r"^table_id: must be a table's ID as get_dataset"):
        await query_table(CkanClient(TORONTO, portal), table_id)
    assert portal.asked == []


async def test_an_unknown_table_points_to_its_dataset(client: CkanClient) -> None:
    with pytest.raises(UnknownTableError, match="Call get_dataset"):
        await describe_table(client, "00000000-0000-4000-8000-000000000000")


@pytest.mark.parametrize(
    ("call", "answers"),
    [
        (lambda client: query_table(client, TABLE), 1),
        (lambda client: aggregate_table(client, TABLE, "count"), 1),
        (lambda client: aggregate_table(client, TABLE, "sum", "A"), 1),
        (lambda client: aggregate_table(client, TABLE, "sum", "A"), 2),
    ],
    ids=["rows", "count", "first page", "second page"],
)
async def test_a_table_that_goes_away_while_it_is_read_is_an_unknown_table(
    call: Callable[[CkanClient], Awaitable[Any]], answers: int
) -> None:
    """The first answer with rows belongs to looking the table up."""
    page = {"fields": [{"id": "A", "type": "int4"}], "records": [{"A": 1}], "total": 9}
    replies = [said(page)] * answers + [said(None, 404)]
    portal = SayingPortal(
        resource_show=said({"id": TABLE, "package_id": "x1"}),
        package_show=said({"id": "x1", "name": "x1"}),
        datastore_search=lambda _params: replies.pop(0),
    )

    with pytest.raises(UnknownTableError):
        await call(CkanClient(TORONTO, portal))
    assert replies == []


async def test_a_file_that_is_no_table_is_an_unknown_table(client: CkanClient) -> None:
    file_id = next(
        resource["id"]
        for dataset in toronto_snapshot().datasets
        for resource in dataset["resources"]
        if not resource["datastore_active"]
    )

    with pytest.raises(UnknownTableError):
        await query_table(client, file_id)


async def test_a_search_finds_whole_words_as_written(client: CkanClient) -> None:
    """The portal's own search finds nothing for most words; "committee" is one of them."""
    committees = await query_table(client, MEETINGS, search="Committee", limit=1)
    fountain = await query_table(client, FOUNTAINS, search="leaking", columns=["LOCATION"])

    assert committees.total == 325
    assert fountain.rows == [{"LOCATION": "Thomson Memorial Park"}]


async def test_a_search_with_no_result_says_how_it_works(client: CkanClient) -> None:
    found = await query_table(client, FOUNTAINS, search="leak", filters={"Status": "0"})

    assert found.total == 0
    assert found.notes == [
        "No row matches. A filter matches a whole value, upper and lower case included. To see "
        "which values a column has, use aggregate_table with operation count and group_by. "
        "search finds whole words only, and a row must hold all of them. Another form of a word, "
        "such as its plural, may not match. Words joined by a slash count as one."
    ]


async def test_a_filter_with_no_result_is_not_told_how_a_search_works(client: CkanClient) -> None:
    found = await query_table(client, FOUNTAINS, filters={"LOCATION": "zebra"})

    assert found.total == 0
    assert "A filter matches a whole value" in found.notes[0]
    assert "search finds whole words" not in found.notes[0]


async def test_a_day_that_a_search_does_not_find_is_found_as_the_note_says(
    client: CkanClient,
) -> None:
    """A model that writes the day in words finds nothing, and has to learn how to ask."""
    in_words = await query_table(client, MEETINGS, search="19 September 2011")
    as_told = await query_table(client, MEETINGS, search="2011-09-19")

    assert in_words.total == 0
    assert in_words.notes[0].endswith(" Write a day as 2024-01-31.")
    assert as_told.total == 1


async def test_a_day_is_found_where_the_column_holds_times_of_day(client: CkanClient) -> None:
    """A filter with the day alone finds none of these rows, and its note says what does."""
    by_filter = await query_table(client, FOUNTAINS, filters={"PostedDate": "2026-11-05"})
    as_told = await query_table(client, FOUNTAINS, search="2026-11-05", columns=["PostedDate"])

    assert by_filter.total == 0
    assert "set search of query_table to the day" in by_filter.notes[-1]
    assert as_told.total == 87
    assert as_told.rows[0]["PostedDate"].startswith("2026-11-05T")


@pytest.mark.parametrize(
    ("search", "is_told"),
    [
        ("January 31, 2024", True),
        ("31 jan 2024", True),
        ("Sept. 5", True),
        ("5 May", True),
        ("31/01/2024", True),
        ("2024-1-5", True),
        ("2024-01-31", False),
        ("2024", False),
        ("Marine 5", False),
        ("24 Mayfair", False),
        ("416-392-1234", False),
        ("leak", False),
    ],
)
async def test_how_to_write_a_day_is_said_only_after_a_search_for_one(
    client: CkanClient, search: str, is_told: bool
) -> None:
    found = await query_table(client, MEETINGS, search=f"zebra {search}")

    assert found.total == 0
    assert found.notes[0].endswith("Write a day as 2024-01-31.") is is_told


@pytest.mark.parametrize(
    ("kind", "is_told"), [("date", True), ("timestamp", True), ("text", False), ("int4", False)]
)
async def test_how_to_write_a_day_is_said_only_of_a_table_with_dates(
    tmp_path: Path, kind: str, is_told: bool
) -> None:
    client = small_client(tmp_path, {"A": "text", "B": kind}, [["x", None]])

    found = await query_table(client, TABLE, search="31 January 2024")

    assert found.total == 0
    assert ("Write a day as" in found.notes[0]) is is_told


async def test_words_joined_by_a_slash_count_as_one(tmp_path: Path) -> None:
    """As the note and the public page say; the database reads them as a path."""
    client = small_client(tmp_path, {"A": "text"}, [["Victim/Suspect"], ["Victim, Suspect"]])

    assert (await query_table(client, TABLE, search="victim")).total == 1
    assert (await query_table(client, TABLE, search="victim/suspect")).total == 1


async def test_empty_text_can_be_looked_for(tmp_path: Path) -> None:
    client = small_client(tmp_path, {"A": "text"}, [[""], ["None"], [None], ["x"]])

    assert (await query_table(client, TABLE, filters={"A": ""})).rows == [{"A": ""}]


async def test_a_yes_or_no_column_is_filtered_by_true_and_false() -> None:
    portal = saying_portal({"OPEN": "bool"}, [{"OPEN": True}])
    client = CkanClient(TORONTO, portal)

    assert (await query_table(client, TABLE, filters={"OPEN": True})).rows == [{"OPEN": True}]
    assert portal.asked[-1][1]["filters"] == '{"OPEN": true}'
    assert (await describe_table(client, TABLE)).columns[0].type == "boolean"
    for value in ("true", "yes", 1):
        with pytest.raises(ArgumentError, match=r"^filters: filter 1: this column holds true or"):
            await query_table(client, TABLE, filters={"OPEN": value})


@pytest.mark.parametrize(
    ("filters", "first_seen", "is_noted"),
    [
        ({"SEEN": "2021-02-01"}, "2020-01-31T10:00:00", True),
        ({"SEEN": "2021-02-01"}, "2020-01-31T00:00:00", False),
        ({"SEEN": ["2021-02-01T00:00:00", "2021-02-01"]}, "2020-01-31T10:00:00", True),
        ({"SEEN": "2021-02-01T00:00:00"}, "2020-01-31T10:00:00", False),
        ({"SEEN": "2021-02-02"}, "2020-01-31T00:00:00", True),
        ({"SEEN": "2021-02-02T00:00:00"}, "2020-01-31T10:00:00", False),
        ({"OPENED": "2021-02-02"}, "2020-01-31T10:00:00", False),
        ({"OPENED": "2021-02-01"}, "2020-01-31T10:00:00", False),
        ({"OPENED": "2021-02-01", "SEEN": "2021-02-01"}, "2020-01-31T10:00:00", True),
    ],
)
async def test_a_date_alone_on_a_column_with_times_is_explained(
    tmp_path: Path, filters: Any, first_seen: str, is_noted: bool
) -> None:
    """It is if no row matches, or if the table's first rows show other times of day."""
    rows = [["2020-01-31", first_seen], ["2021-02-01", "2021-02-01T00:00:00"]]
    client = small_client(tmp_path, {"OPENED": "date", "SEEN": "timestamp"}, rows)

    found = await query_table(client, TABLE, filters=filters)

    assert (MIDNIGHT_NOTE in found.notes) == is_noted


async def test_a_search_cannot_be_turned_into_another_kind_of_query() -> None:
    portal = SayingPortal(
        resource_show=said({"id": TABLE, "package_id": "x1"}),
        package_show=said({"id": "x1", "name": "x1"}),
        datastore_search=said({"fields": [{"id": "A", "type": "text"}], "records": [], "total": 0}),
    )

    await query_table(CkanClient(TORONTO, portal), TABLE, search='{"A": "x"} | !y:* 2.95 SL-040-5')

    sent = portal.asked[-1][1]
    assert sent["q"] == "A : x | !y:* 2.95 SL-040-5"
    assert (sent["plain"], sent["language"]) == ("true", "simple")


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"sort_by": "SIZE"}, ["Oak", "Ash tree", "oak", "None"]),
        ({"sort_by": "SIZE", "descending": True}, ["oak", "Ash tree", "Oak", "None"]),
        ({"sort_by": "opened", "descending": True}, ["oak", "Oak", "Ash tree", "None"]),
        ({"descending": True}, ["Oak", "oak", "None", "Ash tree"]),
    ],
)
async def test_rows_without_a_value_come_last_in_either_direction(
    things: CkanClient, arguments: dict[str, Any], expected: list[str]
) -> None:
    assert await names(things, **arguments) == expected


async def test_numbers_sorted_as_text_are_pointed_out(client: CkanClient) -> None:
    found = await query_table(client, PERSONNEL, sort_by="COUNT_", descending=True, limit=2)
    by_name = await query_table(client, PERSONNEL, sort_by="COMMAND", limit=2)

    assert any("sorted as text" in note for note in found.notes)
    assert by_name.notes == []


@pytest.mark.parametrize(
    ("cells", "limit", "is_noted"),
    [
        (["99A", "994", "x", "6807"], 1, True),
        (["12", "13", "14", "z"], 1, True),
        (["None", "n/a", "x", "10"], 50, True),
        ([None, None, "1,200"], 1, True),
        (["None", "n/a", "x", "9 Main St"], 50, False),
        ([], 50, False),
    ],
)
async def test_one_number_among_other_text_is_enough_to_point_it_out(
    tmp_path: Path, cells: list[Any], limit: int, is_noted: bool
) -> None:
    """Whether it stands in the table's first three rows or only on the page that is shown."""
    client = small_client(tmp_path, {"A": "text"}, [[cell] for cell in cells])

    found = await query_table(client, TABLE, sort_by="A", descending=True, limit=limit)

    assert any("sorted as text" in note for note in found.notes) == is_noted


async def test_numbers_sorted_as_text_are_pointed_out_if_their_column_is_not_shown(
    tmp_path: Path,
) -> None:
    rows = [["a", "n/a"], ["b", "x"], ["c", "y"], ["d", "8"], ["e", "70"]]
    client = small_client(tmp_path, {"NAME": "text", "A": "text"}, rows)

    found = await query_table(client, TABLE, columns=["NAME"], sort_by="A", limit=2)

    assert found.rows == [{"NAME": "e"}, {"NAME": "d"}]
    assert found.notes == [
        "sort_by names a text column, so its numbers were sorted as text: 9 counts as higher than "
        "10. If at least half of its values are numbers, aggregate_table finds the highest or "
        "lowest."
    ]


async def test_a_direction_without_a_column_to_sort_by_is_pointed_out(things: CkanClient) -> None:
    found = await query_table(things, TABLE, descending=True)
    sorted_rows = await query_table(
        things, TABLE, sort_by="SIZE", descending=True, columns=["SIZE"]
    )

    assert "descending has no effect without sort_by." in found.notes
    assert sorted_rows.notes == []


async def test_a_column_with_a_comma_in_its_name_can_be_read_but_not_sorted_by(
    tmp_path: Path,
) -> None:
    kinds = {"Measles, Mumps": "int4", "SCHOOL": "text"}
    client = small_client(tmp_path, kinds, [[95, "A"], [90, "B"]])

    found = await query_table(client, TABLE, columns=["Measles, Mumps"])

    assert found.rows == [{"Measles, Mumps": 95}, {"Measles, Mumps": 90}]
    assert (await query_table(client, TABLE, filters={"Measles, Mumps": 90})).total == 1
    with pytest.raises(ArgumentError, match=r"^sort_by: the portal cannot sort by this column"):
        await query_table(client, TABLE, sort_by="Measles, Mumps")


async def test_a_name_that_fits_two_columns_must_be_exact(tmp_path: Path) -> None:
    client = small_client(tmp_path, {"Name": "text", "NAME": "text"}, [["a", "b"]])

    assert (await query_table(client, TABLE, columns=["NAME"])).rows == [{"NAME": "b"}]
    with pytest.raises(ArgumentError):
        await query_table(client, TABLE, columns=["name"])


async def test_pages_of_rows_join_and_the_last_one_ends(things: CkanClient) -> None:
    first = await query_table(things, TABLE, limit=3)
    last = await query_table(things, TABLE, limit=3, offset=3)
    past = await query_table(things, TABLE, offset=9)

    assert (len(first.rows), first.next_offset) == (3, 3)
    assert (len(last.rows), last.next_offset) == (1, None)
    assert (past.rows, past.next_offset) == ([], None)
    assert past.notes == ["offset is past the last matching row. There are 4."]


async def test_rows_that_do_not_fit_are_announced(client: CkanClient) -> None:
    found = await query_table(client, FOUNTAINS, limit=50)

    shown = len(found.rows)
    assert shown < 50
    assert found.next_offset == shown
    assert found.notes[-1] == (
        f"{shown} of the 50 rows asked for fit. For the next ones, call again with offset "
        f"{shown}. With fewer columns, more rows fit."
    )
    narrow = await query_table(client, FOUNTAINS, columns=["ASSET_ID"], limit=50)
    assert len(narrow.rows) == 50


async def test_missing_values_and_cut_cells_are_pointed_out(tmp_path: Path) -> None:
    client = small_client(tmp_path, {"A": "text"}, [["None"], ["x" * 500], [" spaced  out "]])

    found = await query_table(client, TABLE)

    assert [row["A"] for row in found.rows] == ["None", "x" * 199 + "…", " spaced  out "]
    assert found.notes == [MISSING_TEXT_NOTE, CUT_CELLS_NOTE]


async def test_a_table_without_rows_is_described(tmp_path: Path) -> None:
    client = small_client(tmp_path, KINDS, [])

    table = await describe_table(client, TABLE)

    assert (table.rows, table.sample_rows, table.notes) == (0, [], [])
    rows = await query_table(client, TABLE)
    figure = await aggregate_table(client, TABLE, "sum", "SIZE")
    assert (rows.total, figure.value) == (0, None)
    assert rows.notes == figure.notes == ["The table has no rows."]


async def test_cells_that_are_no_scalars_are_shown_as_text() -> None:
    cell = {"b": [1, None]}
    portal = SayingPortal(
        resource_show=said({"id": TABLE, "package_id": "x1"}),
        package_show=said({"id": "x1", "name": "x1"}),
        datastore_search=said(
            {"fields": [{"id": "A", "type": "json"}], "records": [{"A": cell}], "total": 1}
        ),
    )
    client = CkanClient(TORONTO, portal)

    found = await query_table(client, TABLE)
    assert (found.rows, found.notes) == ([{"A": json.dumps(cell)}], [])
    assert (await describe_table(client, TABLE)).columns[0].type == "other"


async def test_a_value_may_end_like_a_cut_one(tmp_path: Path) -> None:
    client = small_client(tmp_path, {"A": "text"}, [["to be continued…"]])

    found = await query_table(client, TABLE)

    assert (found.rows, found.notes) == ([{"A": "to be continued…"}], [])


async def test_a_column_with_time_zones_is_compared_with_them() -> None:
    portal = saying_portal({"SEEN": "timestamptz"}, [])
    moment = "2020-01-31T10:00:00.5-05:00"

    await query_table(CkanClient(TORONTO, portal), TABLE, filters={"SEEN": moment})

    assert json.loads(portal.asked[-1][1]["filters"]) == {"SEEN": moment}


async def test_a_cut_cell_that_is_no_scalar_is_pointed_out() -> None:
    client = saying_client({"A": "json"}, [{"A": {"b": "x" * 300}}])

    found = await query_table(client, TABLE)

    assert found.rows[0]["A"].endswith("x…")
    assert found.notes == [CUT_CELLS_NOTE]


async def test_a_portal_that_sends_more_rows_than_asked_for_is_held_to_the_limit() -> None:
    rows = {"fields": [{"id": "A", "type": "int4"}], "records": [{"A": 1}] * 9, "total": 9}
    portal = SayingPortal(
        resource_show=said({"id": TABLE, "package_id": "x1"}),
        package_show=said({"id": "x1", "name": "x1"}),
        datastore_search=said(rows),
    )

    found = await query_table(CkanClient(TORONTO, portal), TABLE, limit=2)

    assert found.rows == [{"A": 1}] * 2
    assert found.next_offset == 2


async def test_an_estimated_total_is_not_passed_off_as_a_count() -> None:
    page = {
        "fields": [{"id": "A", "type": "text"}],
        "records": [],
        "total": 5,
        "total_was_estimated": True,
    }
    portal = SayingPortal(
        resource_show=said({"id": TABLE, "package_id": "x1"}),
        package_show=said({"id": "x1", "name": "x1"}),
        datastore_search=said(page),
    )

    found = await query_table(CkanClient(TORONTO, portal), TABLE, limit=0)

    assert found.notes == ["The portal estimated the total; it is not an exact count."]
    rows = saying_client({"A": "text"}, [{"A": "a"}], total_was_estimated=True)
    assert (await query_table(rows, TABLE)).notes == found.notes


async def test_a_table_that_belongs_to_no_dataset_cannot_be_attributed() -> None:
    portal = SayingPortal(
        resource_show=said({"id": TABLE}),
        datastore_search=said({"fields": [], "records": [], "total": 0}),
    )

    with pytest.raises(UnexpectedAnswerError):
        await query_table(CkanClient(TORONTO, portal), TABLE)
