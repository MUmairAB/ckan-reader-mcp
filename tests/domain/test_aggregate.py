"""Figures are exact, cover every matching row, or are not given."""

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
from ckan_reader_mcp.aggregate import MOST_GROUPS, OPERATIONS, aggregate_table
from ckan_reader_mcp.bounds import RESULT_CHARACTERS, size
from ckan_reader_mcp.config import TORONTO
from ckan_reader_mcp.errors import (
    AnswerTooLargeError,
    ArgumentError,
    PortalTimeoutError,
    TableChangedError,
    TableTooLargeError,
    UnexpectedAnswerError,
)
from ckan_reader_mcp.tables import MISSING_TEXT_NOTE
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
    assert MISSING_TEXT_NOTE in areas.notes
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
    left_out = 5 - used
    assert bool(result.notes) == bool(left_out)
    if left_out:
        assert result.notes[0].startswith(f"{left_out} of 5 rows have no ")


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
    assert result.group_count == 4
    assert result.notes == [
        "The 2 highest of 4 groups are shown.",
        "The next group has the same value as the last one shown.",
    ]


async def test_long_groups_are_cut_to_fit(tmp_path: Path) -> None:
    rows = [[f"{number:03d}" + "x" * 200] for number in range(60)]
    client = small_client(tmp_path, {"KIND": "text"}, rows)

    result = await aggregate_table(client, TABLE, "count", group_by="KIND", top=50)

    assert size(result) <= RESULT_CHARACTERS
    assert 0 < len(result.groups) < 50
    assert "No more groups fit. Use filters to see others." in result.notes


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
