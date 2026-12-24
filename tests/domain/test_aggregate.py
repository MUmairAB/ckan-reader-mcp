"""Figures are exact, cover every matching row, or are not given."""

import tracemalloc
from collections import Counter
from collections.abc import Mapping
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import anyio
import pytest

from ckan_reader_mcp import aggregate
from ckan_reader_mcp.aggregate import (
    CUT_GROUPS_NOTE,
    GROUP_CHARACTERS,
    MOST_GROUPS,
    OPERATIONS,
    aggregate_table,
)
from ckan_reader_mcp.bounds import RESULT_CHARACTERS, size
from ckan_reader_mcp.config import TORONTO
from ckan_reader_mcp.errors import (
    AnswerTooLargeError,
    ArgumentError,
    PortalTimeoutError,
    ResultTooLargeError,
    TableChangedError,
    TableTooLargeError,
    UnexpectedAnswerError,
)
from ckan_reader_mcp.results import Aggregate
from ckan_reader_mcp.tables import MIDNIGHT_NOTE, query_table
from ckan_reader_mcp.upstream.cache import AnswerCache
from ckan_reader_mcp.upstream.ckan import CkanClient
from ckan_reader_mcp.upstream.portal import PortalReply
from eval.harness.questions import load_questions
from eval.questions.references import REFERENCES, Source
from eval.questions.references.reading import rows_of
from tests.support.portals import RETRIEVED, TABLE, SayingPortal, said, small_client
from tests.support.recorded_answers import toronto_portal, toronto_snapshot

pytestmark = pytest.mark.anyio
PERSONNEL = "87cb1925-2dda-423c-a047-8989d908841f"
PILLARS = "2ee41858-5bbd-4073-98bf-7d46430bb1b9"
SCHOOLS = "199bba5c-242e-4968-ae7f-2e2147eaf235"
FOUNTAINS = "446a7745-78fb-4e37-b6c8-71f9967e09eb"
NO_NAME_NOTE = (
    "One group is of rows that have no value in group_by: null, an empty text or the text "
    '"None". group_count includes it.'
)
KINDS = {"KIND": "text", "SIZE": "numeric", "FIGURE": "text", "DAY": "date", "MONTH": "text"}
THINGS = [
    ["a", 0.1, "1,200", "2020-05-01", "2020-05"],
    ["a", 0.2, "7", "2019-05-01", "2019-11"],
    ["b", 5, "None", None, "2021-01"],
    ["None", None, "n/a", "2022-01-01", None],
    ["b", -2, "9", "2021-01-01", "2018-02"],
]


@pytest.fixture
def client() -> CkanClient:
    return CkanClient(TORONTO, toronto_portal())


@pytest.fixture
def things(tmp_path: Path) -> CkanClient:
    return small_client(tmp_path, KINDS, THINGS)


def reference(question_id: str) -> Any:
    """Work an answer out with the question's own script, which reads the snapshot directly."""
    (question,) = [each for each in load_questions("development") if each.id == question_id]
    snapshot = toronto_snapshot()
    (dataset,) = [each for each in snapshot.datasets if each["name"] == question.dataset]
    assert question.support.table is not None
    table = snapshot.table(question.support.table)
    assert table is not None
    return REFERENCES[question_id](Source(dataset, rows_of(table))).value


async def test_a_sum_equals_the_reference_script(client: CkanClient) -> None:
    result = await aggregate_table(client, PERSONNEL, "sum", "COUNT_", filters={"YEAR": 2022})

    assert result.value == reference("dev-12")
    assert (result.rows, result.rows_used, result.notes) == (6, 6, [])


async def test_the_largest_groups_equal_the_reference_scripts(client: CkanClient) -> None:
    areas = await aggregate_table(client, PILLARS, "count", group_by="BIA")
    places = await aggregate_table(
        client, SCHOOLS, "count", group_by="MUNICIPALITY", filters={"TCDSB_LEVEL": "E"}
    )

    assert areas.groups[0].group == "None"
    assert areas.groups[1].group == reference("dev-15")
    assert NO_NAME_NOTE in areas.notes
    assert places.groups[0].group == reference("dev-18")


async def test_counts_per_group_cover_every_row_of_a_table(client: CkanClient) -> None:
    table = toronto_snapshot().table(PILLARS)
    assert table is not None
    place = [field["id"] for field in table.fields].index("STATUS")
    counted = Counter(record[place] for record in table.records)

    result = await aggregate_table(client, PILLARS, "count", group_by="STATUS", top=MOST_GROUPS)

    assert {group.group: group.value for group in result.groups} == counted
    assert sum(group.rows for group in result.groups) == result.rows == len(table.records)
    values = [group.value for group in result.groups]
    assert values == sorted(values, reverse=True)


@pytest.mark.parametrize(
    ("operation", "column", "value", "used"),
    [
        ("count", None, 5, 5),
        ("count", "SIZE", 4, 4),
        ("count", "KIND", 4, 4),
        ("sum", "SIZE", 3.3, 4),
        ("average", "SIZE", 0.825, 4),
        ("minimum", "SIZE", -2, 4),
        ("maximum", "SIZE", 5, 4),
        ("sum", "FIGURE", 1216, 3),
        ("maximum", "FIGURE", 1200, 3),
        ("minimum", "DAY", "2019-05-01", 4),
        ("maximum", "DAY", "2022-01-01", 4),
        ("maximum", "MONTH", "2021-01", 4),
    ],
)
async def test_each_operation_on_each_kind_of_column(
    things: CkanClient, operation: str, column: str | None, value: Any, used: int
) -> None:
    result = await aggregate_table(things, TABLE, operation, column)

    assert (result.value, result.rows, result.rows_used) == (value, 5, used)
    assert result.groups == []
    no_number = 1 if column == "FIGURE" else 0
    missing = 5 - used - no_number
    said = []
    if missing:
        said.append(f"{missing} of 5 rows have no value in column and are left out.")
    if no_number:
        said.append(
            "1 of 5 rows hold something other than a plain number in column, such as $5 or <5. "
            "They are left out, so the true figure may differ."
        )
    assert result.notes == said


@pytest.mark.parametrize(
    ("operation", "value", "used"),
    [("count", 6, 6), ("sum", 1196, 3), ("maximum", 1200, 3), ("minimum", -7, 3)],
)
async def test_missing_values_and_those_that_are_no_number_are_told_apart(
    tmp_path: Path, operation: str, value: int, used: int
) -> None:
    cells = ["3", "$9,000.00", None, "", "None", "< 5", " 1,200 ", "-7", "12,00"]
    client = small_client(tmp_path, {"A": "text"}, [[cell] for cell in cells])

    result = await aggregate_table(client, TABLE, operation, "A")

    assert (result.value, result.rows, result.rows_used) == (value, 9, used)
    said = ["3 of 9 rows have no value", "3 of 9 rows hold something other than a plain number"]
    assert len(result.notes) == (1 if operation == "count" else 2)
    for note, start in zip(result.notes, said, strict=False):
        assert note.startswith(start)


@pytest.mark.parametrize(
    ("cells", "highest"),
    [
        (["5", "x"], 5),
        (["5", "x", "None", "", None], 5),
        (["5", "x", "y"], None),
        (["5", "9" * 41], 5),
        (["5", "9" * 5000], 5),
        (["9" * 40], int("9" * 40)),
    ],
)
async def test_a_text_column_counts_as_numbers_if_half_of_its_values_are(
    tmp_path: Path, cells: list[Any], highest: int | None
) -> None:
    client = small_client(tmp_path, {"A": "text"}, [[cell] for cell in cells])

    if highest is None:
        with pytest.raises(ArgumentError, match="maximum needs a column that holds numbers or"):
            await aggregate_table(client, TABLE, "maximum", "A")
    else:
        assert (await aggregate_table(client, TABLE, "maximum", "A")).value == highest


async def test_a_yes_or_no_column_is_counted_and_grouped_but_not_calculated_with() -> None:
    cells: list[dict[str, Any]] = [{"OPEN": True}, {"OPEN": False}, {"OPEN": True}, {"OPEN": None}]
    client = one_page_client("bool", cells)

    groups = await aggregate_table(client, TABLE, "count", group_by="OPEN")

    assert [(group.group, group.value) for group in groups.groups] == [
        (True, 2),
        (False, 1),
        (None, 1),
    ]
    assert (await aggregate_table(client, TABLE, "count", "OPEN")).value == 3
    for operation in ("sum", "average", "minimum", "maximum"):
        with pytest.raises(ArgumentError, match=f"^column: {operation} needs a column that holds"):
            await aggregate_table(client, TABLE, operation, "OPEN")


async def test_a_figure_too_long_for_a_result_is_refused() -> None:
    client = one_page_client("numeric", [{"OPEN": 10**4000}])

    with pytest.raises(ResultTooLargeError):
        await aggregate_table(client, TABLE, "maximum", "OPEN")


def one_page_client(kind: str, rows: list[dict[str, Any]]) -> CkanClient:
    """Return a client for a portal whose one table has the column OPEN and these rows."""
    page = {"fields": [{"id": "OPEN", "type": kind}], "records": rows, "total": len(rows)}
    portal = SayingPortal(
        resource_show=said({"id": TABLE, "package_id": "x1"}),
        package_show=said({"id": "x1", "name": "x1"}),
        datastore_search=said(page),
    )
    return CkanClient(TORONTO, portal)


async def test_decimals_add_up_without_rounding(tmp_path: Path) -> None:
    client = small_client(tmp_path, {"X": "numeric"}, [[0.1]] * 30 + [[10**15]])

    assert (await aggregate_table(client, TABLE, "sum", "X")).value == float(
        Decimal(10**15) + Decimal(3)
    )


async def test_groups_carry_their_figure_and_their_rows(things: CkanClient) -> None:
    result = await aggregate_table(things, TABLE, "sum", "SIZE", group_by="KIND")

    assert [(group.group, group.value, group.rows) for group in result.groups] == [
        ("b", 3, 2),
        ("a", 0.3, 2),
        ("None", None, 1),
    ]
    assert (result.value, result.group_count, result.rows_used) == (None, 3, 4)


async def test_groups_left_out_are_announced_with_a_tie(tmp_path: Path) -> None:
    rows = [["a"], ["a"], ["b"], ["c"], ["d"]]
    client = small_client(tmp_path, {"KIND": "text"}, rows)

    result = await aggregate_table(client, TABLE, "count", group_by="KIND", top=2)

    assert [group.group for group in result.groups] == ["a", "b"]
    assert (result.group_count, result.next_offset) == (4, 2)
    assert result.notes == [
        "Groups 1 to 2 of 4 are shown, highest first. For the next ones, call again with offset 2, "
        "or with a higher top, up to 50.",
        "The next group has the same value as the last one shown.",
    ]


async def test_pages_of_groups_join_and_the_last_one_ends(tmp_path: Path) -> None:
    rows = [[name] for name in "aaabbcde"]
    client = small_client(tmp_path, {"KIND": "text"}, rows)

    async def page(offset: int) -> Aggregate:
        return await aggregate_table(client, TABLE, "count", group_by="KIND", top=2, offset=offset)

    first, second, last, past = [await page(offset) for offset in (0, 2, 4, 5)]

    names = [group.group for shown in (first, second, last) for group in shown.groups]
    assert names == ["a", "b", "c", "d", "e"]
    assert [each.next_offset for each in (first, second, last, past)] == [2, 4, None, None]
    assert {each.group_count for each in (first, second, last, past)} == {5}
    assert second.notes == [
        "Groups 3 to 4 of 5 are shown, highest first. For the next ones, call again with offset 4.",
        "The next group has the same value as the last one shown.",
    ]
    assert (last.notes, past.groups) == ([], [])
    assert past.notes == ["offset is past the last group. There are 5."]


async def test_a_higher_top_is_not_offered_past_the_limit(tmp_path: Path) -> None:
    client = small_client(tmp_path, {"N": "int4"}, [[number] for number in range(MOST_GROUPS + 1)])

    result = await aggregate_table(client, TABLE, "maximum", "N", "N", top=MOST_GROUPS)

    assert result.notes == [
        "Groups 1 to 50 of 51 are shown, highest first. For the next ones, call again with "
        "offset 50."
    ]


async def test_an_offset_is_past_the_end_only_if_there_are_groups(things: CkanClient) -> None:
    kinds = {"KIND": "z"}
    none = await aggregate_table(things, TABLE, "count", group_by="KIND", filters=kinds)
    one = await aggregate_table(
        things, TABLE, "count", group_by="KIND", filters={"KIND": "a"}, offset=1
    )

    assert (none.groups, none.group_count, len(none.notes)) == ([], 0, 1)
    assert none.notes[0].startswith("No row matches the filters.")
    assert one.notes == ["offset is past the last group. There are 1."]


async def test_a_tie_is_looked_for_at_the_end_of_the_page_shown(tmp_path: Path) -> None:
    client = small_client(tmp_path, {"KIND": "text"}, [[name] for name in "aaaabbbccdde"])

    async def notes(offset: int) -> list[str]:
        result = await aggregate_table(
            client, TABLE, "count", group_by="KIND", top=1, offset=offset
        )
        return result.notes[1:]

    tie = ["The next group has the same value as the last one shown."]
    assert [await notes(offset) for offset in range(5)] == [[], [], tie, [], []]


async def test_groups_without_a_figure_come_last_and_are_no_tie(tmp_path: Path) -> None:
    rows = [["z", None], ["y", "x"], ["b", 1], ["a", 2], ["c", None]]
    client = small_client(
        tmp_path, {"KIND": "text", "N": "text"}, [[kind, str(n)] for kind, n in rows]
    )

    result = await aggregate_table(client, TABLE, "sum", "N", "KIND", top=3)

    assert [(group.group, group.value) for group in result.groups] == [
        ("a", 2),
        ("b", 1),
        ("c", None),
    ]
    assert result.notes[-1].startswith("Groups 1 to 3 of 5 are shown")


async def test_rows_without_a_group_are_counted_as_groups_and_said_to_be(tmp_path: Path) -> None:
    rows = [[None], [""], ["None"], ["a"], ["a"]]
    client = small_client(tmp_path, {"KIND": "text"}, rows)

    result = await aggregate_table(client, TABLE, "count", group_by="KIND")

    assert [(group.group, group.value) for group in result.groups] == [
        ("a", 2),
        ("", 1),
        (None, 1),
        ("None", 1),
    ]
    assert result.group_count == 4
    assert result.notes == [
        "3 groups are of rows that have no value in group_by: null, an empty text or the text "
        '"None". group_count includes them.'
    ]
    only_first = await aggregate_table(client, TABLE, "count", group_by="KIND", top=1)
    assert only_first.notes[0] == result.notes[0]


async def test_an_offset_without_groups_is_pointed_out(things: CkanClient) -> None:
    result = await aggregate_table(things, TABLE, "count", offset=3)

    assert (result.value, result.next_offset) == (5, None)
    assert result.notes == ["offset has no effect without group_by."]


async def test_every_group_of_a_recorded_column_can_be_reached_and_filtered_by(
    client: CkanClient,
) -> None:
    """The drinking water sources by address; the longest names are kept whole."""
    table = toronto_snapshot().table(FOUNTAINS)
    assert table is not None
    place = [field["id"] for field in table.fields].index("LOCATION")
    counted = Counter(record[place] for record in table.records)

    seen: list[Any] = []
    offset: int | None = 0
    while offset is not None:
        page = await aggregate_table(
            client, FOUNTAINS, "count", group_by="LOCATION", top=MOST_GROUPS, offset=offset
        )
        assert size(page) <= RESULT_CHARACTERS
        assert page.group_count == len(counted) > 2 * MOST_GROUPS
        seen += [(group.group, group.value) for group in page.groups]
        offset = page.next_offset

    assert len(seen) == len(counted)
    assert dict(seen) == counted
    assert [value for _, value in seen] == sorted(counted.values(), reverse=True)


async def test_long_group_names_stay_whole_and_fewer_of_them_are_shown(tmp_path: Path) -> None:
    """They differ only at the end, and each can be used as a filter."""
    names = ["https://example.org/" + "x" * 374 + f"{number:06d}" for number in range(60)]
    client = small_client(tmp_path, {"KIND": "text"}, [[name] for name in names])

    result = await aggregate_table(client, TABLE, "count", group_by="KIND", top=20)

    shown = len(result.groups)
    assert size(result) <= RESULT_CHARACTERS
    assert [group.group for group in result.groups] == names[:shown]
    assert len(names[0]) == GROUP_CHARACTERS[0]
    assert 0 < shown < 20
    assert result.next_offset == shown
    assert result.notes[0] == (
        f"Groups 1 to {shown} of 60 are shown, highest first; no more fit. For the next ones, call "
        f"again with offset {shown}."
    )
    assert (await query_table(client, TABLE, filters={"KIND": names[1]}, limit=0)).total == 1


async def test_a_group_name_that_was_cut_is_pointed_out_and_ordered_as_a_whole(
    tmp_path: Path,
) -> None:
    long = "x" * 450
    rows = [[f"{long}b"], [f"{long}b"], [f"{long}a"]]
    client = small_client(tmp_path, {"KIND": "text", "N": "int4"}, [[*row, 1] for row in rows])

    result = await aggregate_table(client, TABLE, "maximum", "N", "KIND")

    assert [group.group for group in result.groups] == ["x" * 399 + "…"] * 2
    assert [group.rows for group in result.groups] == [1, 2]
    assert result.notes == [CUT_GROUPS_NOTE]


async def test_a_cut_group_name_is_pointed_out_on_its_own_page_only(tmp_path: Path) -> None:
    client = small_client(tmp_path, {"KIND": "text"}, [["a"], ["a"], ["x" * 450]])

    result = await aggregate_table(client, TABLE, "count", group_by="KIND", top=1)

    assert result.groups[0].group == "a"
    assert CUT_GROUPS_NOTE not in result.notes


async def test_group_names_are_cut_shorter_if_not_even_one_fits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(aggregate, "GROUP_CHARACTERS", (RESULT_CHARACTERS, GROUP_CHARACTERS[1]))
    client = small_client(tmp_path, {"KIND": "text"}, [["x" * RESULT_CHARACTERS], ["y"]])

    result = await aggregate_table(client, TABLE, "count", group_by="KIND")

    assert [group.group for group in result.groups] == ["x" * 99 + "…", "y"]
    assert result.notes == [CUT_GROUPS_NOTE]


async def test_values_that_are_no_scalars_are_grouped_as_they_are_shown() -> None:
    cells = [{"OPEN": {"b": [1, None]}}, {"OPEN": {"b": [1, None]}}, {"OPEN": [2]}]

    result = await aggregate_table(one_page_client("json", cells), TABLE, "count", group_by="OPEN")

    assert [(group.group, group.value) for group in result.groups] == [
        ('{"b": [1, null]}', 2),
        ("[2]", 1),
    ]
    assert result.notes == []


async def test_a_date_alone_that_misses_the_rows_of_its_day_is_explained(
    client: CkanClient,
) -> None:
    """The column holds times of day, and no source was posted at midnight."""
    day = {"PostedDate": "2026-12-18"}

    result = await aggregate_table(client, FOUNTAINS, "count", filters=day)

    assert result.value == 0
    assert result.notes[1:] == [MIDNIGHT_NOTE]


async def test_a_date_alone_that_finds_rows_is_explained_if_the_column_holds_times(
    tmp_path: Path,
) -> None:
    rows = [["2020-01-31T10:00:00"], ["2021-02-01T00:00:00"], ["2021-02-01T08:00:00"]]
    client = small_client(tmp_path, {"SEEN": "timestamp"}, rows)

    alone = await aggregate_table(client, TABLE, "count", filters={"SEEN": "2021-02-01"})
    whole = await aggregate_table(client, TABLE, "count", filters={"SEEN": rows[1][0]})

    assert (alone.value, alone.notes) == (1, [MIDNIGHT_NOTE])
    assert (whole.value, whole.notes) == (1, [])


async def test_no_matching_row_gives_no_figure(things: CkanClient) -> None:
    for operation in OPERATIONS:
        for column in ("SIZE", "FIGURE", "DAY" if operation in ("minimum", "maximum") else "SIZE"):
            result = await aggregate_table(things, TABLE, operation, column, None, {"KIND": "z"})
            assert result.value == (0 if operation == "count" else None)
            assert result.notes[0].startswith("No row matches the filters.")


@pytest.mark.parametrize(
    ("arguments", "name", "problem"),
    [
        ({"operation": "median", "column": "SIZE"}, "operation", "must be one of: count, sum"),
        ({"operation": None}, "operation", "must be one of"),
        ({"operation": ["sum"]}, "operation", "must be one of"),
        ({"operation": "sum"}, "column", "is needed for sum"),
        ({"operation": "sum", "column": "COLOUR"}, "column", "this table has no column"),
        ({"operation": "count", "group_by": "COLOUR"}, "group_by", "this table has no column"),
        ({"operation": "sum", "column": "KIND"}, "column", "sum needs a column that holds numbers"),
        ({"operation": "sum", "column": "DAY"}, "column", "sum needs a column that holds numbers"),
        ({"operation": "average", "column": "MONTH"}, "column", "average needs a column that"),
        ({"operation": "maximum", "column": "KIND"}, "column", "maximum needs a column that holds"),
        ({"operation": "count", "top": 0}, "top", "must be a whole number from 1 to 50"),
        ({"operation": "count", "top": 51}, "top", "must be a whole number from 1 to 50"),
        ({"operation": "count", "offset": -1}, "offset", "must be a whole number from 0 to"),
        ({"operation": "count", "filters": {"COLOUR": 1}}, "filters", "filter 1: this table has"),
    ],
)
async def test_an_argument_that_cannot_be_used_is_explained(
    things: CkanClient, arguments: dict[str, Any], name: str, problem: str
) -> None:
    with pytest.raises(ArgumentError) as refused:
        await aggregate_table(things, TABLE, **arguments)
    assert refused.value.argument == name
    assert str(refused.value).startswith(f"{name}: {problem}")


async def test_a_column_with_a_comma_in_its_name_is_read_from_whole_rows(tmp_path: Path) -> None:
    client = small_client(tmp_path, {"Measles, Mumps": "int4", "B": "text"}, [[95, "x"], [90, "y"]])

    assert (await aggregate_table(client, TABLE, "average", "Measles, Mumps")).value == 92.5


def paging_portal(total: int, page: Any) -> SayingPortal:
    """A portal with a table of numbers that answers each row request with `page(params)`."""

    def rows(params: Mapping[str, str]) -> PortalReply:
        fields = [{"id": "X", "type": "int4"}]
        answer = {"fields": fields, "records": [], "total": total}
        return said(answer if params["limit"] == "3" else answer | page(params))

    return SayingPortal(
        resource_show=said({"id": TABLE, "package_id": "x1"}),
        package_show=said({"id": "x1", "name": "x1"}),
        datastore_search=rows,
    )


def numbers(params: Mapping[str, str], total: int) -> list[dict[str, int]]:
    start = int(params["offset"])
    return [{"X": number} for number in range(start, min(total, start + int(params["limit"])))]


async def test_every_page_of_a_long_table_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(aggregate, "PAGE_ROWS", 10)
    portal = paging_portal(25, lambda params: {"records": numbers(params, 25)})

    result = await aggregate_table(CkanClient(TORONTO, portal), TABLE, "sum", "X")

    assert (result.value, result.rows_used) == (sum(range(25)), 25)
    pages = [params for action, params in portal.asked if action == "datastore_search"][1:]
    assert [params["offset"] for params in pages] == ["0", "10", "20"]
    assert {params["fields"] for params in pages} == {"X"}


async def test_whole_rows_are_read_fewer_at_a_time() -> None:
    portal = SayingPortal(
        resource_show=said({"id": TABLE, "package_id": "x1"}),
        package_show=said({"id": "x1", "name": "x1"}),
        datastore_search=said(
            {"fields": [{"id": "A, B", "type": "int4"}], "records": [{"A, B": 1}], "total": 1}
        ),
    )

    await aggregate_table(CkanClient(TORONTO, portal), TABLE, "sum", "A, B")

    params = portal.asked[-1][1]
    assert params["limit"] == str(aggregate.WHOLE_ROWS_PAGE)
    assert "fields" not in params
    assert aggregate.WHOLE_ROWS_PAGE < aggregate.PAGE_ROWS


async def test_pages_of_nested_values_are_not_all_held_at_once() -> None:
    """Read into objects, each of these pages takes about 3 MB, many times its size."""
    portal = paging_portal(9, lambda params: {"records": [{"X": [[]] * 50_000}]})
    client = CkanClient(TORONTO, portal)

    tracemalloc.start()
    try:
        result = await aggregate_table(client, TABLE, "count", "X")
        _, most = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert result.value == 9
    assert most < 6_500_000


async def test_all_pages_of_one_figure_come_from_one_reading() -> None:
    """The first page was kept before the table changed; mixed with new pages it would add up."""
    offset_added = 0

    def page(params: Mapping[str, str]) -> dict[str, Any]:
        rows = numbers(params, 9)[:4]
        return {"records": [{"X": row["X"] + offset_added} for row in rows]}

    portal = paging_portal(9, page)
    client = CkanClient(TORONTO, portal, AnswerCache())
    assert (await aggregate_table(client, TABLE, "sum", "X")).value == sum(range(9))
    offset_added = 100

    result = await aggregate_table(client, TABLE, "sum", "X")

    assert result.value == sum(range(100, 109))


async def test_a_table_that_grew_since_its_first_page_was_kept_is_read_anew() -> None:
    total = 9
    portal = paging_portal(0, lambda p: {"records": numbers(p, total)[:4], "total": total})
    client = CkanClient(TORONTO, portal, AnswerCache())
    await aggregate_table(client, TABLE, "sum", "X")
    total = 11

    assert (await aggregate_table(client, TABLE, "sum", "X")).value == sum(range(11))


async def test_a_figure_from_one_page_is_not_read_twice() -> None:
    portal = paging_portal(9, lambda params: {"records": numbers(params, 9)})
    client = CkanClient(TORONTO, portal, AnswerCache())

    await aggregate_table(client, TABLE, "sum", "X")
    asked = len(portal.asked)
    await aggregate_table(client, TABLE, "average", "X")

    assert len(portal.asked) == asked


async def test_pages_that_are_too_large_together_are_given_up_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    portal = paging_portal(9, lambda params: {"records": numbers(params, 9)[:4]})
    size_of_page = len((await portal.get("datastore_search", {"limit": "9", "offset": "0"})).body)
    client = CkanClient(TORONTO, portal)

    monkeypatch.setattr(aggregate, "SCAN_BYTES", size_of_page * 3)
    assert (await aggregate_table(client, TABLE, "count", "X")).value == 9
    monkeypatch.setattr(aggregate, "SCAN_BYTES", size_of_page * 2)
    with pytest.raises(AnswerTooLargeError):
        await aggregate_table(client, TABLE, "count", "X")


async def test_a_figure_is_as_old_as_the_first_page_it_was_read_from() -> None:
    portal = paging_portal(9, lambda params: {"records": numbers(params, 9)[:4]})

    class LaterEachTime:
        async def get(self, action: str, params: Mapping[str, str]) -> PortalReply:
            reply = await portal.get(action, params)
            minutes = int(params.get("offset", 0)) if params.get("limit") != "3" else 0
            return replace(reply, retrieved_at=RETRIEVED + timedelta(minutes=minutes))

    result = await aggregate_table(CkanClient(TORONTO, LaterEachTime()), TABLE, "sum", "X")

    assert result.value == sum(range(9))
    assert result.source.retrieved_at == RETRIEVED


async def test_a_portal_that_gives_shorter_pages_is_read_to_the_end() -> None:
    portal = paging_portal(9, lambda params: {"records": numbers(params, 9)[:4]})

    result = await aggregate_table(CkanClient(TORONTO, portal), TABLE, "count", "X")

    assert result.value == 9


async def test_a_table_past_the_limit_is_refused_and_not_estimated() -> None:
    portal = paging_portal(aggregate.SCAN_ROWS + 1, lambda params: {"records": [{"X": 1}]})
    client = CkanClient(TORONTO, portal)

    with pytest.raises(TableTooLargeError, match=r"covers 100,001 rows .* at most 100,000"):
        await aggregate_table(client, TABLE, "sum", "X")
    assert len(portal.asked) == 4

    assert (await aggregate_table(client, TABLE, "count")).value == 100_001


async def test_a_table_at_the_limit_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(aggregate, "SCAN_ROWS", 25)
    portal = paging_portal(25, lambda params: {"records": numbers(params, 25)})

    assert (await aggregate_table(CkanClient(TORONTO, portal), TABLE, "count", "X")).value == 25


async def test_a_table_that_changes_while_it_is_read_gives_no_figure() -> None:
    portal = paging_portal(
        9,
        lambda params: {
            "records": numbers(params, 9)[:4],
            "total": 9 if params["offset"] == "0" else 10,
        },
    )

    with pytest.raises(TableChangedError):
        await aggregate_table(CkanClient(TORONTO, portal), TABLE, "sum", "X")


@pytest.mark.parametrize(
    "page",
    [
        lambda params: {"records": []},
        lambda params: {"records": [{"X": 1}] * 10},
        lambda params: {"records": numbers(params, 9), "total_was_estimated": True},
    ],
    ids=["no rows", "too many rows", "estimated total"],
)
async def test_pages_that_do_not_add_up_give_no_figure(page: Any) -> None:
    with pytest.raises(UnexpectedAnswerError):
        await aggregate_table(CkanClient(TORONTO, paging_portal(9, page)), TABLE, "sum", "X")


async def test_a_calculation_that_takes_too_long_is_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The portal sends one row per page, so only the time for all pages ends it."""
    monkeypatch.setattr(aggregate, "SCAN_SECONDS", 0.05)
    portal = paging_portal(90_000, lambda params: {"records": [{"X": 1}]})
    slow = CkanClient(TORONTO, SlowPortal(portal))

    with pytest.raises(PortalTimeoutError):
        await aggregate_table(slow, TABLE, "sum", "X")


class SlowPortal:
    """Lets time pass before each answer."""

    def __init__(self, portal: SayingPortal) -> None:
        self._portal = portal

    async def get(self, action: str, params: Mapping[str, str]) -> PortalReply:
        await anyio.sleep(0.001)
        return await self._portal.get(action, params)
