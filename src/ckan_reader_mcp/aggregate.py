"""Calculate one figure from all matching rows of a table.

The portals offer no way to add up or average a column. So the rows are read,
only the columns needed, and the figure is worked out here. It is exact or it
is not given: a table with more rows than one call may read is refused.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal, localcontext
from typing import Any

import anyio

from ckan_reader_mcp import arguments
from ckan_reader_mcp.bounds import largest_that_fits, shown_cell
from ckan_reader_mcp.catalog import dataset_source
from ckan_reader_mcp.errors import (
    AnswerTooLargeError,
    ArgumentError,
    PortalTimeoutError,
    TableChangedError,
    TableTooLargeError,
    UnexpectedAnswerError,
)
from ckan_reader_mcp.results import Aggregate, Group
from ckan_reader_mcp.tables import (
    BOOLEAN,
    DATE,
    INTEGER,
    MISSING_TEXT,
    MISSING_TEXT_NOTE,
    NUMBER,
    NUMBER_TEXT,
    TEXT,
    TIMESTAMP,
    OpenTable,
    Row,
    check_filters,
    open_table,
)
from ckan_reader_mcp.upstream.ckan import CkanClient, RowQuery, can_be_listed

SCAN_ROWS = 100_000
PAGE_ROWS = 10_000
# Where a column cannot be asked for alone, whole rows come back.
WHOLE_ROWS_PAGE = 2_000
# For all pages of one calculation together.
SCAN_SECONDS = 60.0
SCAN_BYTES = 64 * 1024 * 1024
DEFAULT_GROUPS = 10
MOST_GROUPS = 50
GROUP_CHARACTERS = 100
COUNT = "count"
SUM = "sum"
AVERAGE = "average"
MINIMUM = "minimum"
MAXIMUM = "maximum"
OPERATIONS = (COUNT, SUM, AVERAGE, MINIMUM, MAXIMUM)
# Enough digits to add up the largest number of values the database can hold
# without rounding; an average is rounded to a readable length.
DIGITS = 60
AVERAGE_DIGITS = 12
# Months and dates written so that their order as text is their order in time.
DATE_TEXT = re.compile(r"\d{4}-\d{2}(?:-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?)?", re.ASCII)

type Reader = Callable[[Any], Any]


@dataclass
class _Tally:
    """The values of one group, or of all rows."""

    rows: int = 0
    values: list[Any] = field(default_factory=list)


async def aggregate_table(
    client: CkanClient,
    table_id: Any,
    operation: Any,
    column: Any = None,
    group_by: Any = None,
    filters: Any = None,
    top: Any = DEFAULT_GROUPS,
) -> Aggregate:
    """Count, add up, average, or find the lowest or highest value, for all rows or per group."""
    operation = arguments.one_of("operation", operation, OPERATIONS)
    top = arguments.whole_number("top", top, 1, MOST_GROUPS)
    if operation != COUNT and column in (None, ""):
        raise ArgumentError("column", f"is needed for {operation}: name the column to use.")
    table = await open_table(client, table_id)
    measured = table.find_column(column, "column") if column not in (None, "") else None
    grouping = table.find_column(group_by, "group_by") if group_by not in (None, "") else None
    wanted = check_filters(table, filters)

    needed = list(dict.fromkeys(name for name in (measured, grouping) if name is not None))
    page_rows = PAGE_ROWS if all(map(can_be_listed, needed)) else WHOLE_ROWS_PAGE
    query = RowQuery(table.table_id, limit=page_rows, columns=needed, filters=wanted)
    try:
        with anyio.fail_after(SCAN_SECONDS):
            total, rows, retrieved_at = await _read_all(client, query)
    except TimeoutError:
        raise PortalTimeoutError from None

    read = _value_reader(table, operation, measured, rows)
    tallies: dict[Any, _Tally] = {}
    for row in rows:
        tally = tallies.setdefault(_group_key(row, grouping), _Tally())
        tally.rows += 1
        value = read(row.get(measured)) if measured is not None else row
        if value is not None:
            tally.values.append(value)
    used = sum(len(tally.values) for tally in tallies.values()) if needed else total

    notes = []
    if total == 0:
        notes.append(
            "No row matches the filters. A filter matches a whole value, upper and lower case "
            "included."
        )
    elif used < total:
        kind = "value" if operation == COUNT else "usable value"
        notes.append(
            f"{total - used:,} of {total:,} rows have no {kind} in column and are left out."
        )
    source = dataset_source(client.settings, table.dataset, retrieved_at)
    result = Aggregate(
        operation=operation,
        column=measured,
        group_by=grouping,
        value=None,
        groups=[],
        group_count=0,
        rows=total,
        rows_used=used,
        notes=notes,
        source=source,
    )
    if grouping is None:
        if not needed:
            return result.model_copy(update={"value": total})
        whole = tallies.get(None, _Tally())
        return result.model_copy(update={"value": _figure(operation, whole.values)})
    groups = _ranked(operation, tallies)
    return _fitted_groups(result, groups, min(top, len(groups)))


async def _read_all(client: CkanClient, query: RowQuery) -> tuple[int, list[Row], datetime]:
    """Read every matching row, or none if there are too many; return their number too.

    Without columns only the number is asked for. The time returned is that of
    the first page, the oldest. Several pages are all asked for now: one kept
    from an earlier call could be of an older state of the table. A change
    between two pages is noticed only if it changes the number of rows.
    """
    if not query.columns:
        query = replace(query, limit=0)
    first = await client.rows(query)
    if query.columns and first.was_kept and len(first.value.records) < first.value.total:
        first = await client.rows(query, fresh=True)
    total = first.value.total
    if first.value.total_was_estimated:
        raise UnexpectedAnswerError
    if not query.columns:
        return total, [], first.retrieved_at
    if total > SCAN_ROWS:
        raise TableTooLargeError(total, SCAN_ROWS)
    rows: list[Row] = list(first.value.records)
    read = first.size
    while len(rows) < total:
        page = await client.rows(replace(query, offset=len(rows)), fresh=True)
        read += page.size
        if read > SCAN_BYTES:
            raise AnswerTooLargeError
        if page.value.total != total:
            raise TableChangedError
        if not page.value.records:
            raise UnexpectedAnswerError
        rows += page.value.records
    if len(rows) != total:
        raise UnexpectedAnswerError
    return total, rows, first.retrieved_at


def _group_key(row: Row, grouping: str | None) -> Any:
    """Return the value a row is grouped under. A value that is no scalar is taken as text."""
    if grouping is None:
        return None
    value = row.get(grouping)
    return value if value is None or isinstance(value, str | int | float) else str(value)


def _value_reader(
    table: OpenTable, operation: str, measured: str | None, rows: Sequence[Row]
) -> Reader:
    """Choose how a column's cells are read; refuse a column the operation cannot use."""
    if measured is None or operation == COUNT:
        return _present
    kind = table.type_of(measured)
    if kind in (INTEGER, NUMBER):
        return _number
    is_range = operation in (MINIMUM, MAXIMUM)
    if kind in (DATE, TIMESTAMP) and is_range:
        return _present
    if kind == TEXT:
        # Figures are often stored as text. A column counts as one of numbers if
        # at least half of its values are; the others are reported as left out.
        present = [value for row in rows if (value := _present(row.get(measured))) is not None]
        numbers = sum(_number(value) is not None for value in present)
        if numbers >= len(present) / 2:
            return _number
        if is_range and all(DATE_TEXT.fullmatch(str(value)) for value in present):
            return _present
    if kind == BOOLEAN or not is_range:
        raise ArgumentError("column", f"{operation} needs a column that holds numbers.")
    raise ArgumentError("column", f"{operation} needs a column that holds numbers or dates.")


def _present(cell: Any) -> Any:
    """Return a cell's value, or None if it holds none."""
    return None if cell in (None, "", MISSING_TEXT) else cell


def _number(cell: Any) -> Decimal | None:
    """Read a cell as an exact number; None if it is not one."""
    if isinstance(cell, int | float) and not isinstance(cell, bool):
        number = Decimal(str(cell))
        return number if number.is_finite() else None
    if isinstance(cell, str) and NUMBER_TEXT.fullmatch(cell):
        return Decimal(cell.strip().replace(",", ""))
    return None


def _figure(operation: str, values: Sequence[Any]) -> Any:
    """Work out the figure for one set of values; None if there is nothing to work with."""
    if operation == COUNT:
        return len(values)
    if not values:
        return None
    if operation == MINIMUM:
        return _plain(min(values))
    if operation == MAXIMUM:
        return _plain(max(values))
    with localcontext(prec=DIGITS):
        total = sum(values, Decimal(0))
        if operation == SUM:
            return _plain(total)
        return float(f"{total / len(values):.{AVERAGE_DIGITS}g}")


def _plain(value: Any) -> Any:
    """Return a number the way JSON writes it, whole if it is whole."""
    if not isinstance(value, Decimal):
        return value
    return int(value) if value == value.to_integral_value() else float(value)


def _ranked(operation: str, tallies: dict[Any, _Tally]) -> list[Group]:
    """Return the groups by their figure, highest first; those without one come last."""
    groups = [
        Group(
            group=shown_cell(key, GROUP_CHARACTERS),
            value=_figure(operation, tally.values),
            rows=tally.rows,
        )
        for key, tally in tallies.items()
    ]
    with_figure = [group for group in groups if group.value is not None]
    without = [group for group in groups if group.value is None]
    with_figure.sort(key=lambda group: str(group.group))
    with_figure.sort(key=lambda group: group.value, reverse=True)
    return with_figure + without


def _fitted_groups(result: Aggregate, groups: Sequence[Group], most: int) -> Aggregate:
    """Put as many of the first groups into the result as were asked for and fit."""

    def build(shown: int) -> Aggregate:
        notes = list(result.notes)
        if any(group.group == MISSING_TEXT for group in groups[:shown]):
            notes.append(MISSING_TEXT_NOTE)
        if shown < len(groups):
            notes.append(f"The {shown} highest of {len(groups):,} groups are shown.")
            if shown and groups[shown].value == groups[shown - 1].value:
                notes.append("The next group has the same value as the last one shown.")
        if shown < most:
            notes.append("No more groups fit. Use filters to see others.")
        return result.model_copy(
            update={"groups": list(groups[:shown]), "group_count": len(groups), "notes": notes}
        )

    return largest_that_fits(build, most, min(1, most))[0]
