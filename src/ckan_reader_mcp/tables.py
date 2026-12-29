"""Describe a table and read its rows."""

import json
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ckan_reader_mcp import arguments
from ckan_reader_mcp.bounds import (
    RESULT_CHARACTERS,
    is_cut,
    largest_that_fits,
    one_line,
    short_text,
    shown_cell,
    size,
)
from ckan_reader_mcp.catalog import NAME_CHARACTERS, dataset_source
from ckan_reader_mcp.errors import ArgumentError, UnexpectedAnswerError, UnknownTableError
from ckan_reader_mcp.results import Column, RowResult, Source, TableDescription
from ckan_reader_mcp.upstream.ckan import (
    ROW_NUMBER_COLUMN,
    Answer,
    CkanClient,
    NotAtPortalError,
    RowQuery,
    can_be_listed,
)
from ckan_reader_mcp.upstream.payloads import ColumnRecord, DatasetRecord, RowPage

SAMPLE_ROWS = 3
COLUMNS_LISTED = 50
COLUMN_NOTE_CHARACTERS = 120
SAMPLE_CELL_CHARACTERS = 60
DEFAULT_ROWS = 10
MOST_ROWS = 50
# How long a cell may be, tried in turn until at least one row fits.
CELL_CHARACTERS = (200, 80, 30)
MOST_COLUMNS_NAMED = 50
MOST_FILTERS = 10
MOST_VALUES = 20
LONGEST_FILTERS = 1_500
LARGEST_NUMBER = 10**18
# A longer run of digits is a code and not an amount.
LONGEST_NUMBER = 40

TEXT = "text"
INTEGER = "integer"
NUMBER = "number"
DATE = "date"
TIMESTAMP = "timestamp"
BOOLEAN = "boolean"
OTHER = "other"
ZONED_TIMESTAMP = "timestamptz"
# The database's type names, in the words a result uses.
TYPES = {
    "text": TEXT,
    "varchar": TEXT,
    "bpchar": TEXT,
    "int": INTEGER,
    "int2": INTEGER,
    "int4": INTEGER,
    "int8": INTEGER,
    "float4": NUMBER,
    "float8": NUMBER,
    "numeric": NUMBER,
    "date": DATE,
    "timestamp": TIMESTAMP,
    ZONED_TIMESTAMP: TIMESTAMP,
    "bool": BOOLEAN,
}
# How many portals store a missing value in a text column.
MISSING_TEXT = "None"
MISSING_TEXT_NOTE = (
    f'Some cells hold the text "{MISSING_TEXT}". It usually means that the value is missing.'
)
CUT_CELLS_NOTE = "Values that end with … were cut."
CUT_REMARKS_NOTE = "Column notes that end with … were cut."
MIDNIGHT_NOTE = (
    "A filter with a date alone matches midnight of that day only. Where a column holds times of "
    "day, give the value in full, such as 2024-01-31T09:30:00. For a whole day, set search of "
    "query_table to the day, such as 2024-01-31. It looks in every column."
)
NUMBER_TEXT = re.compile(r"\s*[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?\s*", re.ASCII)
# As a portal writes a date and time, down to its fraction of a second and its zone.
MOMENT_TEXT = re.compile(
    r"\d{4}-\d{2}-\d{2}"
    r"(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?P<zone>Z|[+-]\d{2}(?::?\d{2})?)?)?",
    re.ASCII,
)
UTC_ZONE = re.compile(r"Z|[+-]00(?::?00)?", re.ASCII)
DATE_ALONE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
MIDNIGHT = "T00:00:00"
MONTH = (
    "(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    "sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
# A day as people write it: "January 31, 2024", "31 Jan" or "31/01/2024".
LIKE_A_DAY = re.compile(
    rf"\b{MONTH}\.?\s+\d|\d\s+{MONTH}\b|\b\d{{1,4}}[/.-]\d{{1,2}}[/.-]\d{{1,4}}\b",
    re.ASCII | re.IGNORECASE,
)

type Row = Mapping[str, Any]


@dataclass(frozen=True)
class OpenTable:
    """A table the portal has: its columns, its first rows, and the dataset it belongs to."""

    table_id: str
    name: str
    dataset: DatasetRecord
    columns: tuple[ColumnRecord, ...]
    first_rows: tuple[Row, ...]
    total: int
    retrieved_at: datetime

    def type_of(self, name: str) -> str:
        """Return the kind of value a column holds."""
        return TYPES.get(self._database_type(name), OTHER)

    def has_zones(self, name: str) -> bool:
        """Return whether the times of a column belong to a time zone."""
        return self._database_type(name) == ZONED_TIMESTAMP

    def _database_type(self, name: str) -> str:
        return next(column.type for column in self.columns if column.id == name)

    def find_column(self, name: Any, argument: str, place: str = "") -> str:
        """Return the exact name of a column; its case may differ if that leaves no doubt."""
        names = [column.id for column in self.columns]
        if name in names:
            return name
        if isinstance(name, str):
            alike = [known for known in names if known.casefold() == name.strip().casefold()]
            if len(alike) == 1:
                return alike[0]
        raise ArgumentError(
            argument,
            f"{place}this table has no column with that name. Call describe_table and copy the "
            "name exactly.",
        )


async def open_table(client: CkanClient, table_id: Any) -> OpenTable:
    """Look a table up, with the dataset it belongs to."""
    table_id = arguments.table_id(table_id)
    try:
        resource = (await client.resource(table_id)).value
        look = await read_rows(client, RowQuery(table_id, limit=SAMPLE_ROWS))
        if resource.package_id is None:
            raise UnexpectedAnswerError
        dataset = (await client.dataset(resource.package_id)).value
    except NotAtPortalError:
        raise UnknownTableError from None
    page = look.value
    return OpenTable(
        table_id=table_id,
        name=short_text(resource.name, NAME_CHARACTERS),
        dataset=dataset,
        columns=tuple(column for column in page.fields if column.id != ROW_NUMBER_COLUMN),
        first_rows=page.records[:SAMPLE_ROWS],
        total=page.total,
        retrieved_at=look.retrieved_at,
    )


async def read_rows(client: CkanClient, query: RowQuery, *, fresh: bool = False) -> Answer[RowPage]:
    """Read rows of a table, which may be gone since it was looked up."""
    try:
        return await client.rows(query, fresh=fresh)
    except NotAtPortalError:
        raise UnknownTableError from None


async def describe_table(client: CkanClient, table_id: Any, offset: Any = 0) -> TableDescription:
    """Give a table's row count, its columns from the one at `offset`, and a few rows."""
    offset = arguments.offset(offset)
    table = await open_table(client, table_id)
    columns = [_described(column) for column in table.columns]
    remarks = [one_line(_remark(column)) for column in table.columns]
    source = dataset_source(client.settings, table.dataset, table.retrieved_at)

    def build(shown: int, samples: int = 0) -> TableDescription:
        end = offset + shown
        listed = columns[offset:end]
        rows = shown_rows(
            table.first_rows[:samples], [column.name for column in listed], SAMPLE_CELL_CHARACTERS
        )
        notes = notes_on_cells(table.first_rows[:samples], rows)
        if any(map(is_cut, remarks[offset:end], [column.note for column in listed])):
            notes.append(CUT_REMARKS_NOTE)
        if offset >= len(columns) > 0:
            notes.append(f"offset is past the last column. There are {len(columns)}.")
        elif end < len(columns):
            notes.append(
                f"{shown} of {len(columns)} columns listed. For more, call again with offset {end}."
            )
        if shown and samples < len(table.first_rows):
            notes.append("Some sample rows did not fit. query_table shows rows.")
        return TableDescription(
            table_id=table.table_id,
            name=table.name,
            rows=table.total,
            columns=listed,
            next_offset=end if shown and end < len(columns) else None,
            sample_rows=rows,
            notes=notes,
            source=source,
        )

    most = min(COLUMNS_LISTED, max(0, len(columns) - offset))
    # Past the last column a sample row would be an empty one.
    for samples in range(len(table.first_rows) if most else 0, 0, -1):
        result = build(most, samples)
        if size(result) <= RESULT_CHARACTERS:
            return result
    return largest_that_fits(build, most, min(1, most))[0]


def _remark(column: ColumnRecord) -> str | None:
    """Return what the publisher says about a column."""
    return (column.info.notes or column.info.label) if column.info else None


def _described(column: ColumnRecord) -> Column:
    return Column(
        name=column.id,
        type=TYPES.get(column.type, OTHER),
        note=short_text(_remark(column), COLUMN_NOTE_CHARACTERS) or None,
    )


async def query_table(
    client: CkanClient,
    table_id: Any,
    filters: Any = None,
    search: Any = None,
    columns: Any = None,
    sort_by: Any = None,
    descending: Any = False,
    limit: Any = DEFAULT_ROWS,
    offset: Any = 0,
) -> RowResult:
    """Return the rows that match every filter and hold every word of `search`, and their number."""
    limit = arguments.whole_number("limit", limit, 0, MOST_ROWS)
    offset = arguments.offset(offset)
    descending = arguments.yes_or_no("descending", descending)
    words = "" if search in (None, "") else arguments.row_words("search", search)
    table = await open_table(client, table_id)
    chosen = check_columns(table, columns)
    wanted = check_filters(table, filters)
    key = check_sort(table, sort_by)
    # The column sorted by is read even if it is not shown, to see what was sorted.
    read = [*chosen, key] if chosen and key and key not in chosen else chosen
    answer = await read_rows(
        client,
        RowQuery(
            table.table_id,
            limit=limit,
            offset=offset,
            columns=read,
            filters=wanted,
            search=words,
            sort_by=key,
            descending=descending,
        ),
    )
    page = answer.value
    found = page.records[:limit]
    notes = []
    if page.total == 0:
        notes.append(_no_match_note(table, has_filters=bool(wanted), search=words))
    elif limit and offset >= page.total:
        notes.append(f"offset is past the last matching row. There are {page.total:,}.")
    notes += notes_on_dates(table, wanted, page.total)
    if page.total_was_estimated:
        notes.append("The portal estimated the total; it is not an exact count.")
    if descending and not key:
        notes.append("descending has no effect without sort_by.")
    if key and table.type_of(key) == TEXT and holds_a_number([*table.first_rows, *found], key):
        notes.append(
            "sort_by names a text column, so its numbers were sorted as text: 9 counts as higher "
            "than 10. If at least half of its values are numbers, aggregate_table finds the "
            "highest or lowest."
        )
    source = dataset_source(client.settings, table.dataset, answer.retrieved_at)
    names = chosen or [column.id for column in table.columns]
    return _fitted_rows(found, names, page.total, offset, notes, source)


def _fitted_rows(
    found: Sequence[Row],
    names: Sequence[str],
    total: int,
    offset: int,
    notes: Sequence[str],
    source: Source,
) -> RowResult:
    """Build the result with as many rows as fit: long cells give way first, then columns."""

    def build(shown: int, shown_columns: int, cell_characters: int) -> RowResult:
        rows = shown_rows(found[:shown], names[:shown_columns], cell_characters)
        end = offset + shown
        said = [*notes, *notes_on_cells(found[:shown], rows)]
        if shown < len(found):
            said.append(
                f"{shown} of the {len(found)} rows asked for fit. For the next ones, call again "
                f"with offset {end}. With fewer columns, more rows fit."
            )
        if shown_columns < len(names):
            said.append(
                f"Only the first {shown_columns} of {len(names)} columns fit. Name the ones you "
                "need in columns."
            )
        return RowResult(
            total=total,
            rows=rows,
            next_offset=end if shown and end < total else None,
            notes=said,
            source=source,
        )

    for characters in CELL_CHARACTERS:
        result, shown = largest_that_fits(
            lambda count, characters=characters: build(count, len(names), characters), len(found)
        )
        if shown or not found:
            return result
    return largest_that_fits(
        lambda count: build(1, count, CELL_CHARACTERS[-1]), len(names), min(1, len(names))
    )[0]


def _no_match_note(table: OpenTable, *, has_filters: bool, search: str) -> str:
    if not has_filters and not search:
        return "The table has no rows."
    said = ["No row matches."]
    if has_filters:
        said.append(
            "A filter matches a whole value, upper and lower case included. To see which values a "
            "column has, use aggregate_table with operation count and group_by."
        )
    if search:
        said.append(
            "search finds whole words only, and a row must hold all of them. Another form of a "
            "word, such as its plural, may not match. Words joined by a slash count as one."
        )
        has_dates = any(table.type_of(column.id) in (DATE, TIMESTAMP) for column in table.columns)
        if has_dates and LIKE_A_DAY.search(search) and not DATE_ALONE.search(search):
            said.append("Write a day as 2024-01-31.")
    return " ".join(said)


def shown_rows(rows: Iterable[Row], names: Sequence[str], characters: int) -> list[dict[str, Any]]:
    """Return rows as they are shown: the named columns, with long cells cut."""
    return [{name: shown_cell(row.get(name), characters) for name in names} for row in rows]


def notes_on_cells(rows: Sequence[Row], shown: Sequence[Row]) -> list[str]:
    """Say what a reader of these cells has to know about them."""
    notes = []
    if any(cell == MISSING_TEXT for row in shown for cell in row.values()):
        notes.append(MISSING_TEXT_NOTE)
    pairs = zip(rows, shown, strict=True)
    if any(is_cut(whole.get(name), cell) for whole, row in pairs for name, cell in row.items()):
        notes.append(CUT_CELLS_NOTE)
    return notes


def notes_on_dates(table: OpenTable, filters: Mapping[str, Any], total: int) -> list[str]:
    """Say what a date without a time means, if rows of that day may have been missed.

    That is so if no row was found, or if the first rows show other times of day.
    """
    for name, wanted in filters.items():
        values = wanted if isinstance(wanted, list) else [wanted]
        if table.type_of(name) != TIMESTAMP or not any(map(DATE_ALONE.fullmatch, values)):
            continue
        seen = [row.get(name) for row in table.first_rows]
        if total == 0 or any(isinstance(cell, str) and MIDNIGHT not in cell for cell in seen):
            return [MIDNIGHT_NOTE]
    return []


def is_number_text(text: Any) -> bool:
    """Return whether a cell or an argument is a text that reads as a plain number."""
    return (
        isinstance(text, str)
        and len(text) <= LONGEST_NUMBER
        and NUMBER_TEXT.fullmatch(text) is not None
    )


def holds_a_number(rows: Iterable[Row], name: str) -> bool:
    """Return whether any value seen in a text column reads as a number.

    One is enough: next to other text the numbers are still in the wrong order.
    """
    return any(is_number_text(row.get(name)) for row in rows)


def check_columns(table: OpenTable, columns: Any) -> list[str]:
    """Read the columns to show; empty means all of them."""
    if columns is None:
        return []
    if not isinstance(columns, list | tuple) or len(columns) > MOST_COLUMNS_NAMED:
        raise ArgumentError(
            "columns", f"must be a list of at most {MOST_COLUMNS_NAMED} column names."
        )
    found = [
        table.find_column(name, "columns", f"item {number}: ")
        for number, name in enumerate(columns, start=1)
    ]
    return list(dict.fromkeys(found))


def check_sort(table: OpenTable, sort_by: Any) -> str:
    """Read the column to sort by; empty means none."""
    if sort_by is None or sort_by == "":
        return ""
    name = table.find_column(sort_by, "sort_by")
    if not can_be_listed(name):
        raise ArgumentError(
            "sort_by",
            "the portal cannot sort by this column, because its name contains a comma or a "
            "quotation mark. For its highest or lowest value use aggregate_table.",
        )
    return name


def check_filters(table: OpenTable, filters: Any) -> dict[str, Any]:
    """Read the filters: each a column's name and the value, or list of values, it must have."""
    if filters is None:
        return {}
    if not isinstance(filters, Mapping) or len(filters) > MOST_FILTERS:
        raise ArgumentError(
            "filters",
            f"must be an object of at most {MOST_FILTERS} columns, each with the value it must "
            "have.",
        )
    checked: dict[str, Any] = {}
    for number, (given, value) in enumerate(filters.items(), start=1):
        place = f"filter {number}: "
        name = table.find_column(given, "filters", place)
        if name in checked:
            raise ArgumentError(
                "filters",
                f"{place}an earlier filter names the same column. For several values give one "
                "filter a list.",
            )
        if isinstance(value, list | tuple):
            if not 1 <= len(value) <= MOST_VALUES:
                raise ArgumentError(
                    "filters", f"{place}a list must have from 1 to {MOST_VALUES} values."
                )
            checked[name] = [_filter_value(table, name, item, place) for item in value]
        else:
            checked[name] = _filter_value(table, name, value, place)
    if len(json.dumps(checked, ensure_ascii=False)) > LONGEST_FILTERS:
        raise ArgumentError("filters", "are too long. Use fewer or shorter values.")
    return checked


def _filter_value(table: OpenTable, name: str, value: Any, place: str) -> Any:
    """Return a filter's value in the form the portal compares with the column's cells."""
    kind = table.type_of(name)
    if value is None:
        raise ArgumentError(
            "filters",
            f"{place}null is no value to look for. To see how many rows have none, use "
            "aggregate_table with operation count and group_by.",
        )
    if kind in (INTEGER, NUMBER):
        number = _as_number(value)
        if number is not None:
            return number
        problem = "this column holds numbers, so the value must be a number, at most 10^18."
    elif kind in (DATE, TIMESTAMP):
        moment = _read_moment(value)
        if moment is not None and (table.has_zones(name) or _is_without_zone(moment)):
            return value
        if moment is not None:
            # The portal would drop the zone and compare the rest.
            problem = "this column's times have no time zone, so the value must have none."
        elif kind == DATE:
            problem = (
                "this column holds dates, so the value must be a full date such as 2024-01-31."
            )
        else:
            problem = (
                "this column holds dates with a time, so the value must be written such as "
                "2024-01-31T09:30:00. A date alone means midnight."
            )
    elif kind == BOOLEAN:
        if isinstance(value, bool):
            return value
        problem = "this column holds true or false, so the value must be one of them."
    else:
        if isinstance(value, str) and arguments.can_be_sent(value):
            return value
        if isinstance(value, int | float) and _as_number(value) is not None:
            return str(value)
        problem = "this column holds text, so the value must be text."
    raise ArgumentError("filters", f"{place}{problem}")


def _as_number(value: Any) -> int | float | None:
    """Read a number, also from a text that holds one; None if it is not one."""
    if isinstance(value, bool):
        return None
    if is_number_text(value):
        value = float(value.replace(",", "")) if "." in value else int(value.replace(",", ""))
    if not isinstance(value, int | float) or abs(value) > LARGEST_NUMBER or math.isnan(value):
        return None
    return int(value) if float(value).is_integer() else value


def _read_moment(value: Any) -> re.Match[str] | None:
    """Read a date that exists, with or without a time of day; None if it is not one."""
    moment = MOMENT_TEXT.fullmatch(value) if isinstance(value, str) else None
    if moment is None:
        return None
    try:
        datetime.fromisoformat(moment.string)
    except ValueError:
        return None
    return moment


def _is_without_zone(moment: re.Match[str]) -> bool:
    """Return whether a date and time means the same if its zone is dropped."""
    zone = moment["zone"]
    return zone is None or UTC_ZONE.fullmatch(zone) is not None
