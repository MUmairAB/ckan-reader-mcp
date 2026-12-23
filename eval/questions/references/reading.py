"""What the reference scripts are written with: picking, ordering and counting recorded rows.

The helpers refuse where the rubric asks for a single answer and the data has
several, so a tie or a second matching row fails instead of choosing one.
"""

import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from ckan_reader_mcp.upstream.snapshot import RecordedTable

Row = dict[str, Any]
# What the portal's tables hold where there is no value.
NO_VALUE = (None, "", "None", "null", "NULL", "N/A", "-")


@dataclass(frozen=True)
class Source:
    """What a question can rest on: a dataset's record and the rows of one of its tables."""

    dataset: dict[str, Any]
    rows: list[Row]


@dataclass(frozen=True)
class Reference:
    """A recomputed answer and the `_id` values of the rows it was computed from."""

    value: int | float | str
    rows: tuple[int, ...] = ()


Script = Callable[[Source], Reference]


def rows_of(table: RecordedTable) -> list[Row]:
    """Return a recorded table's rows with their column names."""
    names = [field["id"] for field in table.fields]
    return [dict(zip(names, record, strict=True)) for record in table.records]


def where(rows: Iterable[Row], conditions: dict[str, Any]) -> list[Row]:
    """Return the rows whose cells equal the given values."""
    return [row for row in rows if all(row[name] == value for name, value in conditions.items())]


def the_row(rows: Iterable[Row], conditions: dict[str, Any]) -> Row:
    """Return the only row that meets the conditions."""
    found = where(rows, conditions)
    if len(found) != 1:
        raise ValueError(f"{len(found)} rows meet {conditions}, not one")
    return found[0]


def in_order(rows: Iterable[Row], column: str) -> list[Row]:
    """Return the rows that have a value in the column, lowest value first."""
    return sorted((row for row in rows if row[column] not in NO_VALUE), key=lambda row: row[column])


def lowest(rows: Iterable[Row], column: str) -> Row:
    """Return the only row with the lowest value in the column."""
    ordered = in_order(rows, column)
    if len(ordered) > 1 and ordered[0][column] == ordered[1][column]:
        raise ValueError(f"the lowest {column} is shared by several rows")
    return ordered[0]


def highest(rows: Iterable[Row], column: str) -> Row:
    """Return the only row with the highest value in the column."""
    ordered = in_order(rows, column)
    if len(ordered) > 1 and ordered[-1][column] == ordered[-2][column]:
        raise ValueError(f"the highest {column} is shared by several rows")
    return ordered[-1]


def most_frequent(rows: Iterable[Row], column: str) -> tuple[Any, int]:
    """Return the value found in most rows, and in how many."""
    counts = Counter(row[column] for row in rows if row[column] not in NO_VALUE)
    (value, count), (_, next_count) = counts.most_common(2)
    if count == next_count:
        raise ValueError(f"the most frequent {column} is shared by several values")
    return value, count


def ids(rows: Iterable[Row]) -> tuple[int, ...]:
    """Return the rows' numbers."""
    return tuple(row["_id"] for row in rows)


def cell(row: Row, column: str) -> Reference:
    """Answer with one cell."""
    value = row[column]
    return Reference(value.strip() if isinstance(value, str) else value, ids([row]))


def number_of(rows: list[Row]) -> Reference:
    """Answer with how many rows there are."""
    return Reference(len(rows), ids(rows))


def field(source: Source, name: str) -> Reference:
    """Answer with one field of the dataset's record."""
    return Reference(source.dataset[name])


def said_in(text: str, pattern: str) -> Reference:
    """Answer with what a description says, found by a pattern with one group."""
    found = re.findall(pattern, text)
    if len(found) != 1:
        raise ValueError(f"{pattern!r} fits {len(found)} places, not one")
    return Reference(found[0].strip())
