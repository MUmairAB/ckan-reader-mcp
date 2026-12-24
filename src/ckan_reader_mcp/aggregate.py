"""Calculate one figure from all matching rows of a table.

The portals offer no way to add up or average a column. So the rows are read,
only the columns needed, and the figure is worked out here. It is never an
estimate: a table with more rows than one call may read is refused. Rows
without a value, and rows whose value is no plain number, are left out, and
the result says how many of each there are.
"""

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal, localcontext
from typing import Any

import anyio

from ckan_reader_mcp import arguments
from ckan_reader_mcp.bounds import cell_text, checked, is_cut, largest_that_fits, shown_cell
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
    NUMBER,
    TEXT,
    TIMESTAMP,
    OpenTable,
    Row,
    check_filters,
    is_number_text,
    notes_on_dates,
    open_table,
    read_rows,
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
# How long a group's name may be, tried in turn until at least one group fits. A
# whole name can be used as a filter, so it comes before a larger number of groups.
GROUP_CHARACTERS = (400, 100)
CUT_GROUPS_NOTE = "Group names that end with … were cut and cannot be used as a filter."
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

# Reads a cell that holds something; None if a figure cannot be worked out with it.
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
    offset: Any = 0,
) -> Aggregate:
    """Count, add up, average, or find the lowest or highest value, for all rows or per group.

    Groups come with the highest figure first, `top` of them from the one at `offset`.
    """
    operation = arguments.one_of("operation", operation, OPERATIONS)
    top = arguments.whole_number("top", top, 1, MOST_GROUPS)
    offset = arguments.offset(offset)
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
    missing = unreadable = 0
    for row in rows:
        tally = tallies.setdefault(row.get(grouping) if grouping is not None else None, _Tally())
        tally.rows += 1
        cell = _present(row.get(measured)) if measured is not None else row
        if cell is None:
            missing += 1
            continue
        value = read(cell)
        if value is None:
            unreadable += 1
        else:
            tally.values.append(value)

    notes = []
    if total == 0:
        notes.append(
            "No row matches the filters. A filter matches a whole value, upper and lower case "
            "included."
            if wanted
            else "The table has no rows."
        )
    notes += notes_on_dates(table, wanted, total)
    if missing:
        notes.append(f"{missing:,} of {total:,} rows have no value in column and are left out.")
    if unreadable:
        notes.append(
            f"{unreadable:,} of {total:,} rows hold something other than a plain number in column, "
            "such as $5 or <5. They are left out, so the true figure may differ."
        )
    if offset and grouping is None:
        notes.append("offset has no effect without group_by.")
    source = dataset_source(client.settings, table.dataset, retrieved_at)
    result = Aggregate(
        operation=operation,
        column=measured,
        group_by=grouping,
        value=None,
        groups=[],
        group_count=0,
        next_offset=None,
        rows=total,
        rows_used=total - missing - unreadable,
        notes=notes,
        source=source,
    )
    if grouping is not None:
        return _fitted_groups(result, _ranked(operation, tallies), top, offset)
    whole = tallies.get(None, _Tally())
    figure = _figure(operation, whole.values) if needed else total
    return checked(result.model_copy(update={"value": figure}))


async def _read_all(client: CkanClient, query: RowQuery) -> tuple[int, list[Row], datetime]:
    """Read every matching row, or none if there are too many; return their number too.

    Without columns only the number is asked for. The time returned is that of
    the first page, the oldest. Several pages are all asked for now: one kept
    from an earlier call could be of an older state of the table. A change
    between two pages is noticed only if it changes the number of rows.

    Read into objects, a page can take many times its size. So of each page
    only the needed cells are kept while the next one is read.
    """
    if not query.columns:
        query = replace(query, limit=0)
    first = await read_rows(client, query)
    if query.columns and first.was_kept and len(first.value.records) < first.value.total:
        first = await read_rows(client, query, fresh=True)
    total = first.value.total
    if first.value.total_was_estimated:
        raise UnexpectedAnswerError
    if not query.columns:
        return total, [], first.retrieved_at
    if total > SCAN_ROWS:
        raise TableTooLargeError(total, SCAN_ROWS)
    rows = _needed_cells(first.value.records, query.columns)
    read, retrieved_at = first.size, first.retrieved_at
    del first
    while len(rows) < total:
        page = await read_rows(client, replace(query, offset=len(rows)), fresh=True)
        read += page.size
        if read > SCAN_BYTES:
            raise AnswerTooLargeError
        if page.value.total != total:
            raise TableChangedError
        if not page.value.records:
            raise UnexpectedAnswerError
        rows += _needed_cells(page.value.records, query.columns)
        del page
    if len(rows) != total:
        raise UnexpectedAnswerError
    return total, rows, retrieved_at


def _needed_cells(rows: Iterable[Row], columns: Sequence[str]) -> list[Row]:
    """Return of each row only the columns asked for, with values that are no scalars as text.

    As text such a value takes about the room it had in the answer, so the
    limit on the size of all pages also limits the memory they take together.
    """
    return [{name: _scalar(row.get(name)) for name in columns} for row in rows]


def _scalar(cell: Any) -> Any:
    return cell if cell is None or isinstance(cell, str | int | float) else cell_text(cell)


def _value_reader(
    table: OpenTable, operation: str, measured: str | None, rows: Sequence[Row]
) -> Reader:
    """Choose how a column's cells are read; refuse a column the operation cannot use."""
    if measured is None or operation == COUNT:
        return _as_it_is
    kind = table.type_of(measured)
    if kind in (INTEGER, NUMBER):
        return _number
    is_range = operation in (MINIMUM, MAXIMUM)
    if kind in (DATE, TIMESTAMP) and is_range:
        return _as_it_is
    if kind == TEXT:
        # Figures are often stored as text. A column counts as one of numbers if
        # at least half of its values are; the others are reported as left out.
        present = [value for row in rows if (value := _present(row.get(measured))) is not None]
        numbers = sum(_number(value) is not None for value in present)
        if numbers >= len(present) / 2:
            return _number
        if is_range and all(DATE_TEXT.fullmatch(str(value)) for value in present):
            return _as_it_is
    if kind == BOOLEAN or not is_range:
        raise ArgumentError("column", f"{operation} needs a column that holds numbers.")
    raise ArgumentError("column", f"{operation} needs a column that holds numbers or dates.")


def _present(cell: Any) -> Any:
    """Return a cell's value, or None if it holds none."""
    return None if cell in (None, "", MISSING_TEXT) else cell


def _as_it_is(cell: Any) -> Any:
    return cell


def _number(cell: Any) -> Decimal | None:
    """Read a cell as an exact number; None if it is not one."""
    if isinstance(cell, int | float) and not isinstance(cell, bool):
        number = Decimal(str(cell))
        return number if number.is_finite() else None
    if is_number_text(cell):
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


def _ranked(operation: str, tallies: Mapping[Any, _Tally]) -> list[Group]:
    """Return the groups, by their whole names, with the highest figure first.

    Those without a figure come last. Groups with the same figure come by name.
    """
    groups = [
        Group(group=key, value=_figure(operation, tally.values), rows=tally.rows)
        for key, tally in tallies.items()
    ]
    groups.sort(key=lambda group: str(group.group))
    with_figure = [group for group in groups if group.value is not None]
    with_figure.sort(key=lambda group: group.value, reverse=True)
    return with_figure + [group for group in groups if group.value is None]


def _fitted_groups(result: Aggregate, groups: Sequence[Group], top: int, offset: int) -> Aggregate:
    """Put as many of the groups asked for into the result as fit."""
    asked = groups[offset : offset + top]
    without_name = sum(_present(group.group) is None for group in groups)

    def build(shown: int, characters: int) -> Aggregate:
        listed = [
            group.model_copy(update={"group": shown_cell(group.group, characters)})
            for group in asked[:shown]
        ]
        end = offset + shown
        notes = list(result.notes)
        if without_name:
            notes.append(_no_name_note(without_name))
        pairs = zip(asked[:shown], listed, strict=True)
        if any(is_cut(whole.group, group.group) for whole, group in pairs):
            notes.append(CUT_GROUPS_NOTE)
        if offset >= len(groups) > 0:
            notes.append(f"offset is past the last group. There are {len(groups):,}.")
        elif end < len(groups):
            notes.append(_more_groups_note(offset, shown, len(asked), len(groups)))
            last = listed[-1].value if listed else None
            if last is not None and groups[end].value == last:
                notes.append("The next group has the same value as the last one shown.")
        return result.model_copy(
            update={
                "groups": listed,
                "group_count": len(groups),
                "next_offset": end if shown and end < len(groups) else None,
                "notes": notes,
            }
        )

    longest, shortest = GROUP_CHARACTERS
    fitted, shown = largest_that_fits(lambda count: build(count, longest), len(asked))
    if shown or not asked:
        return fitted
    return largest_that_fits(lambda count: build(count, shortest), len(asked), 1)[0]


def _no_name_note(count: int) -> str:
    """Say that some groups are of rows without a value to group by."""
    rows = f'have no value in group_by: null, an empty text or the text "{MISSING_TEXT}"'
    if count == 1:
        return f"One group is of rows that {rows}. group_count includes it."
    return f"{count} groups are of rows that {rows}. group_count includes them."


def _more_groups_note(offset: int, shown: int, asked: int, total: int) -> str:
    """Say which groups are shown and how to see the ones after them."""
    end = offset + shown
    said = f"Groups {offset + 1:,} to {end:,} of {total:,} are shown, highest first"
    if shown < asked:
        said += "; no more fit"
    said += f". For the next ones, call again with offset {end}"
    if offset == 0 and shown == asked < MOST_GROUPS:
        said += f", or with a higher top, up to {MOST_GROUPS}"
    return f"{said}."
