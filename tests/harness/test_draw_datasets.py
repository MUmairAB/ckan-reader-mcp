"""The evaluation's datasets come from a repeatable draw that keeps related ones apart."""

import json
from collections import Counter
from itertools import combinations
from pathlib import Path
from typing import Any

import pytest

from ckan_reader_mcp.upstream.snapshot import RecordedTable
from eval.harness.draw_datasets import (
    ROW_SET,
    SPLITS,
    SUMMARY_SET,
    UNSUITABLE,
    Contents,
    column_uses,
    contents_of,
    draw,
    family,
    queryable_datasets,
    record,
)
from tests.support.recorded_answers import toronto_snapshot

DRAW_FILE = Path(__file__).resolve().parents[2] / "eval" / "questions" / "datasets.json"
GROUPED_AND_ORDERED = frozenset({"group", "order"})


@pytest.fixture(scope="module")
def datasets() -> dict[str, Contents]:
    return queryable_datasets(toronto_snapshot())


@pytest.fixture(scope="module")
def committed() -> dict[str, Any]:
    return json.loads(DRAW_FILE.read_text(encoding="utf-8"))


def table(rows: int, **columns: tuple[str, Any]) -> RecordedTable:
    """Build a table whose columns are given as a type and a function of the row number."""
    fields = [{"id": name, "type": kind} for name, (kind, _) in columns.items()]
    records = [[value(row) for _, value in columns.values()] for row in range(rows)]
    return RecordedTable(fields=fields, records=records)


def related_to_nothing(name: str, uses: frozenset[str] = GROUPED_AND_ORDERED) -> Contents:
    return Contents(
        uses=(uses,), columns=frozenset({f"{name} column"}), texts=frozenset({f"{name} text"})
    )


def test_the_committed_draw_is_what_the_command_draws(datasets: dict[str, Contents]) -> None:
    assert DRAW_FILE.read_text(encoding="utf-8") == record(*draw(datasets))


def test_every_queryable_dataset_is_drawn_or_has_a_reason(
    committed: dict[str, Any], datasets: dict[str, Contents]
) -> None:
    drawn = [item["dataset"] for item in committed["drawn"]]

    assert sorted([*drawn, *committed["passed_over"]]) == sorted(datasets)
    assert all(committed["passed_over"].values())
    assert not set(drawn) & set(UNSUITABLE)


def test_splits_and_categories_have_the_planned_sizes(committed: dict[str, Any]) -> None:
    splits = Counter(item["split"] for item in committed["drawn"])
    scored = Counter(
        category
        for item in committed["drawn"]
        if item["split"] != "reserve"
        for category in item["categories"]
    )

    assert splits == {"development": 6, "held_out": 12, "reserve": 6}
    assert scored == dict.fromkeys([*SUMMARY_SET, *ROW_SET], 9)


def test_no_two_drawn_datasets_are_related(
    committed: dict[str, Any], datasets: dict[str, Contents]
) -> None:
    drawn = [item["dataset"] for item in committed["drawn"]]

    for one, other in combinations(drawn, 2):
        assert family(one) != family(other)
        assert not datasets[one].is_related_to(datasets[other]), (one, other)


def test_sister_datasets_with_different_names_are_recognised(
    datasets: dict[str, Contents],
) -> None:
    for one, other in [
        ("school-locations-all-types", "tcdsb-schools"),
        ("washroom-facilities", "parks-drinking-fountains"),
        (
            "toronto-police-budget-by-command",
            "police-annual-statistical-report-personnel-by-command",
        ),
    ]:
        assert family(one) != family(other)
        assert datasets[one].is_related_to(datasets[other])
        assert datasets[other].is_related_to(datasets[one])


def test_shared_address_columns_alone_do_not_relate_datasets(
    datasets: dict[str, Contents],
) -> None:
    schools = datasets["toronto-district-school-board-locations"]

    assert not schools.is_related_to(datasets["retirement-homes"])


def test_datasets_without_text_or_columns_are_not_related() -> None:
    empty = Contents(uses=(), columns=frozenset(), texts=frozenset())

    assert not empty.is_related_to(empty)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("street-furniture-poster-board", "street"),
        ("toronto-police-budget-by-command", "toronto-police"),
        ("strollto", "strollto"),
    ],
)
def test_family_is_the_start_of_the_name(name: str, expected: str) -> None:
    assert family(name) == expected


@pytest.mark.parametrize(
    ("columns", "expected"),
    [
        ({"Kind": ("text", lambda row: f"kind {row % 3}")}, {"group"}),
        ({"Kind": ("text", lambda row: f"kind {row}")}, set()),
        ({"Kind": ("text", lambda row: "None" if row % 2 else f"kind {row % 3}")}, set()),
        ({"Amount": ("numeric", lambda row: row)}, {"order"}),
        ({"Amount": ("numeric", lambda row: row % 3)}, set()),
        ({"Opened": ("date", lambda row: f"2020-01-{row % 28 + 1:02}")}, {"order"}),
        ({"Ward": ("int4", lambda row: row)}, set()),
        ({"_id": ("int", lambda row: row)}, set()),
        ({"geometry": ("text", lambda row: f"kind {row % 3}")}, set()),
    ],
    ids=[
        "few distinct texts",
        "a text of its own in every row",
        "a text column half empty",
        "an amount",
        "an amount with three values",
        "a date",
        "a number that is a label",
        "the row number",
        "the shape column",
    ],
)
def test_column_uses(columns: dict[str, Any], expected: set[str]) -> None:
    assert column_uses(table(40, **columns)) == expected


def test_a_short_table_has_no_uses() -> None:
    assert column_uses(table(29, Kind=("text", lambda row: f"kind {row % 3}"))) == frozenset()


def test_compared_texts_leave_out_short_and_empty_values() -> None:
    values = ["Yes", " Spadina Ave ", None, "None", "SPADINA AVE"]
    contents = contents_of([table(5, Street=("text", lambda row: values[row]))])

    assert contents.texts == {"spadina ave"}
    assert contents.columns == {"street"}


def test_the_draw_depends_only_on_the_seed() -> None:
    datasets = {name: related_to_nothing(name) for name in (f"d{number}" for number in range(40))}
    reordered = dict(reversed(datasets.items()))

    assert draw(datasets, seed=1) == draw(reordered, seed=1)
    assert draw(datasets, seed=1) != draw(datasets, seed=2)


def test_datasets_without_an_ordered_column_never_get_the_row_questions() -> None:
    datasets = {f"o{number}": related_to_nothing(f"o{number}") for number in range(20)}
    grouped = {
        f"g{number}": related_to_nothing(f"g{number}", frozenset({"group"})) for number in range(20)
    }

    drawn, _ = draw(datasets | grouped)

    assert Counter(item.categories for item in drawn) == {
        SUMMARY_SET: sum(SPLITS.values()),
        ROW_SET: sum(SPLITS.values()),
    }
    assert all(item.name in datasets for item in drawn if item.categories == ROW_SET)


def test_too_few_datasets_is_an_error() -> None:
    datasets = {name: related_to_nothing(name) for name in (f"d{number}" for number in range(23))}

    with pytest.raises(ValueError, match="too few suitable datasets"):
        draw(datasets)
