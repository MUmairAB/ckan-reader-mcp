"""What the reference scripts are written with: picking, ordering and counting recorded rows.

The helpers refuse where the rubric asks for a single answer and the data has
several, so a tie or a second matching row fails instead of choosing one. They
also tell what they did, so that a person can follow how an answer came about.
"""

import re
from collections import Counter
from collections.abc import Callable, Iterable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from ckan_reader_mcp.upstream.snapshot import RecordedTable

Row = dict[str, Any]
# What the portal's tables hold where there is no value.
NO_VALUE = (None, "", "None", "null", "NULL", "N/A", "-")
# How many rows or values are kept from the end of an order that gave the answer.
SHOWN_OF_AN_ORDER = 6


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


@dataclass(frozen=True)
class Filtered:
    """Rows were kept because their cells equal the given values; `only` is a single one."""

    conditions: dict[str, Any]
    kept: int
    among: int
    only: Row | None = None


@dataclass(frozen=True)
class Picked:
    """Rows were kept by another condition, which `words` states; `only` is a single one."""

    words: str
    columns: tuple[str, ...]
    kept: int
    among: int
    only: Row | None = None


@dataclass(frozen=True)
class Computed:
    """A value was computed from `parts`, each named and with its amount."""

    words: str
    columns: tuple[str, ...]
    parts: tuple[tuple[Any, Any], ...]
    result: int | float


@dataclass(frozen=True)
class Ordered:
    """Rows were put in order of a column; `first` holds the winner and those behind it."""

    column: str
    highest_first: bool
    first: tuple[Row, ...]
    with_value: int
    without_value: int


@dataclass(frozen=True)
class Tallied:
    """The rows with each value of a column were counted; `first` holds the largest counts."""

    column: str
    first: tuple[tuple[Any, int], ...]
    values: int
    without_value: int


@dataclass(frozen=True)
class Found:
    """A passage was found in a description; `start` and `end` enclose the answer."""

    text: str
    start: int
    end: int


Step = Filtered | Picked | Ordered | Tallied | Computed | Found
_steps: ContextVar[list[Step] | None] = ContextVar("steps", default=None)


def followed(script: Script, source: Source) -> tuple[Reference, list[Step]]:
    """Run a reference script and return its answer with the steps its helpers took."""
    steps: list[Step] = []
    token = _steps.set(steps)
    try:
        return script(source), steps
    finally:
        _steps.reset(token)


def _tell(step: Step) -> None:
    if (steps := _steps.get()) is not None:
        steps.append(step)


def rows_of(table: RecordedTable) -> list[Row]:
    """Return a recorded table's rows with their column names."""
    names = [field["id"] for field in table.fields]
    return [dict(zip(names, record, strict=True)) for record in table.records]


def where(rows: Iterable[Row], conditions: dict[str, Any]) -> list[Row]:
    """Return the rows whose cells equal the given values."""
    among = list(rows)
    kept = [row for row in among if all(row[name] == value for name, value in conditions.items())]
    _tell(Filtered(conditions, len(kept), len(among), _only(kept)))
    return kept


def picked(
    rows: Iterable[Row], words: str, columns: tuple[str, ...], test: Callable[[Row], bool]
) -> list[Row]:
    """Return the rows that pass a test, which `words` states for a reader.

    The words follow "Kept the rows", such as "whose Comments mention a leak".
    """
    among = list(rows)
    kept = [row for row in among if test(row)]
    _tell(Picked(words, columns, len(kept), len(among), _only(kept)))
    return kept


def _only(rows: list[Row]) -> Row | None:
    return rows[0] if len(rows) == 1 else None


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
    among = list(rows)
    ordered = in_order(among, column)
    first = tuple(ordered[:SHOWN_OF_AN_ORDER])
    _tell(Ordered(column, False, first, len(ordered), len(among) - len(ordered)))
    if len(ordered) > 1 and ordered[0][column] == ordered[1][column]:
        raise ValueError(f"the lowest {column} is shared by several rows")
    return ordered[0]


def highest(rows: Iterable[Row], column: str) -> Row:
    """Return the only row with the highest value in the column."""
    among = list(rows)
    ordered = in_order(among, column)
    first = tuple(reversed(ordered[-SHOWN_OF_AN_ORDER:]))
    _tell(Ordered(column, True, first, len(ordered), len(among) - len(ordered)))
    if len(ordered) > 1 and ordered[-1][column] == ordered[-2][column]:
        raise ValueError(f"the highest {column} is shared by several rows")
    return ordered[-1]


def most_frequent(rows: Iterable[Row], column: str) -> tuple[Any, int]:
    """Return the value found in most rows, and in how many."""
    among = list(rows)
    counts = Counter(row[column] for row in among if row[column] not in NO_VALUE)
    first = tuple(counts.most_common(SHOWN_OF_AN_ORDER))
    _tell(Tallied(column, first, len(counts), len(among) - counts.total()))
    (value, count), (_, next_count) = first[:2]
    if count == next_count:
        raise ValueError(f"the most frequent {column} is shared by several values")
    return value, count


def number_in(row: Row, column: str) -> int | float:
    """Return a cell as a number, also if the portal stores it as text."""
    value = row[column]
    if isinstance(value, str):
        value = value.strip()
        return int(value) if value.lstrip("-").isdigit() else float(value)
    return value


def total(rows: Iterable[Row], column: str) -> int | float:
    """Return the sum of a column."""
    parts = tuple((f"_id {row['_id']}", number_in(row, column)) for row in rows)
    result = sum(amount for _, amount in parts)
    _tell(Computed(f"Added up {column} over {len(parts):,} rows", (column,), parts, result))
    return result


def average(rows: Iterable[Row], column: str) -> float:
    """Return the mean of a column."""
    parts = tuple((f"_id {row['_id']}", number_in(row, column)) for row in rows)
    result = sum(amount for _, amount in parts) / len(parts)
    words = f"Added up {column} over {len(parts):,} rows and divided by {len(parts):,}"
    _tell(Computed(words, (column,), parts, result))
    return result


def percentage(part: float, whole: float, words: str) -> float:
    """Return which percentage of the whole a part is; `words` says of what."""
    result = 100 * part / whole
    _tell(Computed(words, (), (("Part", part), ("Whole", whole)), result))
    return result


def different(rows: Iterable[Row], column: str) -> int:
    """Return how many different values a column holds, not counting words for no value."""
    counts = Counter(row[column] for row in rows if row[column] not in NO_VALUE)
    words = f"Counted the different values of {column}, each with its number of rows"
    _tell(Computed(words, (column,), tuple(counts.most_common()), len(counts)))
    return len(counts)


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
    found = list(re.finditer(pattern, text))
    if len(found) != 1:
        raise ValueError(f"{pattern!r} fits {len(found)} places, not one")
    _tell(Found(text, *found[0].span(1)))
    return Reference(found[0].group(1).strip())
