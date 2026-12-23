"""Draw the datasets the evaluation asks about, before any question is written.

Usage: python -m eval.harness.draw_datasets --snapshot DIRECTORY --out FILE

The draw is random with a fixed seed, so nobody picks datasets that suit the
tools. It goes through the queryable datasets of the snapshot in shuffled
order and passes over one, with the reason written down, if

- its subject or its tables make it unsuitable, by the reviewed list below;
- no table of it has enough rows and the columns a question needs;
- a dataset with the same start of its name, most of the same text values or
  nearly all of the same columns was drawn already, so that a held-out question
  is not a development question about a sister table.

Each drawn dataset gets one of two sets of three question categories. The
second needs a column that rows can be put in order by, the first does not.
The splits are filled in draw order within each set.
"""

import argparse
import json
import random
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ckan_reader_mcp.upstream.snapshot import RecordedTable, Snapshot

SEED = 20261220
SUMMARY_SET = ("catalogue_lookup", "filtered_count", "aggregate")
ROW_SET = ("row_lookup", "extreme", "two_step")
# How many datasets of each category set go to each split, filled in this order.
SPLITS = {"development": 3, "held_out": 6, "reserve": 3}
FEWEST_ROWS = 30
GROUP_SIZES = range(2, 61)
FEWEST_ORDERED_VALUES = 10
# Two datasets are related from these shares on. Unrelated datasets with the City's
# standard address columns have up to 0.65 of their columns in common.
RELATED_TEXTS = 0.4
RELATED_COLUMNS = 0.8
SHORTEST_COMPARED_TEXT = 6
NUMBER_TYPES = frozenset({"int", "int2", "int4", "int8", "float4", "float8", "numeric"})
MOMENT_TYPES = frozenset({"date", "timestamp"})
# A column with one of these words in its name holds a label or a position, not an amount.
NOT_AN_AMOUNT = re.compile(
    r"(^|[ _.#(])(id|ids|lat|latitude|long|longitude|x|y|year|yr|num|number|no|code|ward|px|pxnum"
    r"|station|objectid|fid|index|prinx|month|week|day|date)($|[ _.)])",
    re.IGNORECASE,
)
# Portal texts that stand for "no value".
EMPTY_TEXTS = frozenset({"", "None"})
UNSUITABLE = {
    "death-registry-statistics": "it counts deaths",
    "deaths-of-people-experiencing-homelessness": "it counts deaths",
    "deaths-of-people-experiencing-homelessness-archival": "it counts deaths",
    "deaths-of-shelter-residents": "it counts deaths",
    "fatal-and-non-fatal-suspected-opioid-overdoses-in-the-shelter-system": "it counts deaths",
    "stillbirth-registration-statistics": "it counts deaths",
    "police-race-and-identity-based-data-use-of-force": (
        "small counts by race need context that a one-line answer cannot give"
    ),
    "police-annual-statistical-report-regulated-interactions-demographics": (
        "small counts by race need context that a one-line answer cannot give"
    ),
}


@dataclass(frozen=True)
class Contents:
    """What the draw needs to know about the tables of one dataset."""

    uses: tuple[frozenset[str], ...]
    columns: frozenset[str]
    texts: frozenset[str]

    def is_related_to(self, other: "Contents") -> bool:
        """Say whether two datasets hold much the same values or have the same columns."""
        fewest_texts = min(len(self.texts), len(other.texts))
        all_columns = len(self.columns | other.columns)
        shares_texts = len(self.texts & other.texts) >= RELATED_TEXTS * fewest_texts > 0
        shares_columns = len(self.columns & other.columns) >= RELATED_COLUMNS * all_columns > 0
        return shares_texts or shares_columns


@dataclass(frozen=True)
class Drawn:
    """A dataset the evaluation asks about, and the kinds of question it gets."""

    name: str
    split: str
    categories: tuple[str, ...]


def family(name: str) -> str:
    """Return what a dataset's name shares with its sister datasets."""
    words = name.split("-")
    return "-".join(words[:2]) if words[0] == "toronto" else words[0]


def _values(table: RecordedTable, position: int) -> list[Any]:
    cells = (record[position] for record in table.records)
    return [cell for cell in cells if cell is not None and cell not in EMPTY_TEXTS]


def _own_columns(table: RecordedTable) -> list[tuple[int, dict[str, Any]]]:
    columns = enumerate(table.fields)
    return [(place, field) for place, field in columns if field["id"] not in ("_id", "geometry")]


def column_uses(table: RecordedTable) -> frozenset[str]:
    """Say whether a table has a column to group rows by and one to put them in order by."""
    uses: set[str] = set()
    rows = len(table.records)
    if rows < FEWEST_ROWS:
        return frozenset()
    for position, field in _own_columns(table):
        values = _values(table, position)
        distinct = len({str(value) for value in values})
        if field["type"] == "text":
            is_filled = len(values) >= 0.8 * rows
            if is_filled and distinct in GROUP_SIZES and rows >= 2 * distinct:
                uses.add("group")
            continue
        is_amount = field["type"] in NUMBER_TYPES and not NOT_AN_AMOUNT.search(field["id"])
        if (
            (is_amount or field["type"] in MOMENT_TYPES)
            and distinct >= FEWEST_ORDERED_VALUES
            and len(values) >= 0.5 * rows
        ):
            uses.add("order")
    return frozenset(uses)


def _compared_texts(table: RecordedTable) -> set[str]:
    texts = (
        str(value).strip().lower()
        for position, field in _own_columns(table)
        if field["type"] == "text"
        for value in _values(table, position)
    )
    return {text for text in texts if len(text) >= SHORTEST_COMPARED_TEXT}


def contents_of(tables: Iterable[RecordedTable]) -> Contents:
    """Summarise the tables of one dataset for the draw."""
    tables = list(tables)
    return Contents(
        uses=tuple(column_uses(table) for table in tables),
        columns=frozenset(
            field["id"].lower() for table in tables for _, field in _own_columns(table)
        ),
        texts=frozenset(text for table in tables for text in _compared_texts(table)),
    )


def queryable_datasets(snapshot: Snapshot) -> dict[str, Contents]:
    """Summarise every dataset of the snapshot that has a queryable table, by name."""
    tables: dict[str, list[RecordedTable]] = {}
    for resource_id in sorted(snapshot.manifest.tables):
        table = snapshot.table(resource_id)
        assert table is not None
        name = snapshot.manifest.tables[resource_id].dataset
        tables.setdefault(name, []).append(table)
    return {name: contents_of(found) for name, found in tables.items()}


def _relative(name: str, datasets: dict[str, Contents], drawn: Iterable[str]) -> str | None:
    for other in drawn:
        if family(other) == family(name) or datasets[name].is_related_to(datasets[other]):
            return other
    return None


def draw(datasets: dict[str, Contents], seed: int = SEED) -> tuple[list[Drawn], dict[str, str]]:
    """Draw datasets until every split is full; return them and why others were passed over."""
    names = sorted(datasets)
    random.Random(seed).shuffle(names)
    wanted = sum(SPLITS.values())
    chosen: dict[tuple[str, ...], list[str]] = {SUMMARY_SET: [], ROW_SET: []}
    passed_over: dict[str, str] = {}
    for name in names:
        uses = datasets[name].uses
        drawn_so_far = [*chosen[SUMMARY_SET], *chosen[ROW_SET]]
        if name in UNSUITABLE:
            passed_over[name] = UNSUITABLE[name]
        elif not any("group" in table for table in uses):
            passed_over[name] = "no table has 30 rows and a column to group them by"
        elif relative := _relative(name, datasets, drawn_so_far):
            passed_over[name] = f"it is related to {relative}, which was drawn already"
        elif any({"group", "order"} <= table for table in uses) and len(chosen[ROW_SET]) < wanted:
            chosen[ROW_SET].append(name)
        elif len(chosen[SUMMARY_SET]) < wanted:
            chosen[SUMMARY_SET].append(name)
        else:
            passed_over[name] = "the splits it could go to were full"
    if any(len(found) < wanted for found in chosen.values()):
        raise ValueError("too few suitable datasets to fill the splits")
    order = [split for split, count in SPLITS.items() for _ in range(count)]
    drawn = [
        Drawn(name, split, categories)
        for categories, found in chosen.items()
        for name, split in zip(found, order, strict=True)
    ]
    return drawn, passed_over


def record(drawn: Iterable[Drawn], passed_over: dict[str, str]) -> str:
    """Write the draw as JSON text."""
    content = {
        "seed": SEED,
        "drawn": [
            {"dataset": item.name, "split": item.split, "categories": item.categories}
            for item in sorted(drawn, key=lambda item: (list(SPLITS).index(item.split), item.name))
        ],
        "passed_over": dict(sorted(passed_over.items())),
    }
    return f"{json.dumps(content, indent=1)}\n"


def main(argv: list[str] | None = None) -> int:
    """Draw the datasets and write the record of it."""
    parser = argparse.ArgumentParser(prog="python -m eval.harness.draw_datasets")
    parser.add_argument("--snapshot", type=Path, required=True, help="the snapshot to draw from")
    parser.add_argument("--out", type=Path, required=True, help="the file to write")
    arguments = parser.parse_args(argv)
    drawn, passed_over = draw(queryable_datasets(Snapshot(arguments.snapshot)))
    arguments.out.write_bytes(record(drawn, passed_over).encode())
    print(f"{len(drawn)} datasets drawn, {len(passed_over)} passed over")
    return 0


if __name__ == "__main__":
    sys.exit(main())
