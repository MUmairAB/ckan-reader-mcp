"""Answer `datastore_search` and `datastore_info` from a recorded table.

The answers follow what the recorded portal was seen to do, quirks included:

- A request is checked twice. First each parameter by itself (a limit that is
  not a number, filters that are not JSON); then, once the table is known,
  against the table (an unknown column in `fields`, `filters`, `sort` or `q`).
- A filter value is compared the way the database compares it to a column of
  that type; a value the database cannot compare is a refused query.
- `q` searches the row's text as described in `text_search`: the stored side
  keeps words as written, the query side is stemmed, so most ordinary words
  find nothing. The `geometry` column is not searched.
- Rows that tie on the sort keys come back in `_id` order here; the portal
  returns them in no fixed order.
- `distinct` removes duplicates only within the page that sort, limit and
  offset have already cut, while `total` counts every distinct combination.
- With `q`, no `fields` and `records_format=lists`, the portal's query fails;
  so does this one.
- `full_text` searches like a `q` that is a text and takes its place if both are
  sent. With it, `fields` shortens the list of columns but not the records.

Column types handled are the ones the snapshot holds: text, the number types,
`timestamp` and `date`. A column of any other type is treated as text.
"""

import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode

from ckan_reader_mcp.upstream.frozen import text_search
from ckan_reader_mcp.upstream.frozen.collation import sort_key
from ckan_reader_mcp.upstream.frozen.parameters import (
    is_true,
    read_integer,
    read_json,
    read_row_count,
)
from ckan_reader_mcp.upstream.frozen.replies import (
    PortalFailureError,
    RequestRefusedError,
    invalid_value,
    query_refusal,
)
from ckan_reader_mcp.upstream.snapshot import RecordedTable

DEFAULT_LIMIT = 100
MOST_ROWS = 32_000
RECORD_FORMATS = ("objects", "lists", "csv", "tsv")
DELIMITERS = {"csv": ",", "tsv": "\t"}
KNOWN_PARAMETERS = frozenset(
    {
        "distinct",
        "fields",
        "filters",
        "full_text",
        "id",
        "include_total",
        "language",
        "limit",
        "offset",
        "plain",
        "q",
        "records_format",
        "resource_id",
        "sort",
        "total_estimation_threshold",
    }
)
ID_COLUMN = "_id"
UNSEARCHED_COLUMN = "geometry"
RANK = "rank"
RANK_FIELD_TYPE = "float"
DEFAULT_LANGUAGE = text_search.ENGLISH
# Configurations a PostgreSQL server has besides the two this module can search in.
OTHER_CONFIGURATIONS = frozenset(
    [
        "arabic",
        "armenian",
        "basque",
        "catalan",
        "danish",
        "dutch",
        "finnish",
        "french",
        "german",
        "greek",
        "hindi",
        "hungarian",
        "indonesian",
        "irish",
        "italian",
        "lithuanian",
        "nepali",
        "norwegian",
        "portuguese",
        "romanian",
        "russian",
        "serbian",
        "spanish",
        "swedish",
        "tamil",
        "turkish",
        "yiddish",
    ]
)
NUMBER_TYPES = frozenset({"int", "int2", "int4", "int8", "float4", "float8", "numeric"})
WHOLE_NUMBER_TYPES = frozenset({"int", "int2", "int4", "int8"})
FLOAT_TYPES = frozenset({"float4", "float8"})
MOMENT_TYPES = frozenset({"timestamp", "date"})
# The database's names for column types, as its error messages give them.
NATIVE_TYPES = {
    "text": "text",
    "int": "integer",
    "int2": "smallint",
    "int4": "integer",
    "int8": "bigint",
    "float4": "real",
    "float8": "double precision",
    "numeric": "numeric",
    "timestamp": "timestamp without time zone",
    "date": "date",
}
WHOLE_NUMBER_RANGES = {
    "int": 2**31,
    "int2": 2**15,
    "int4": 2**31,
    "int8": 2**63,
}
MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]
# A direction is looked for only where a run of spaces begins, not at each of them.
SORT_CLAUSE = re.compile(r"(.+?)(?:(?<! ) +(asc|desc))?(?: nulls +(first|last) *)?", re.IGNORECASE)
WHOLE_NUMBER_TEXT = re.compile(r"\s*[+-]?\d+\s*")
NUMBER_TEXT = re.compile(r"\s*[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?\s*")
CLOCK = r"(?:[T ]\s*(\d{1,2}):(\d{2})(?::(\d{2})(\.\d+)?)?)?\s*(?:Z|[+-]\d{2}(?::?\d{2})?)?"
MOMENT_TEXTS = (
    re.compile(rf"\s*(?P<year>\d{{4}})-(?P<month>\d{{1,2}})-(?P<day>\d{{1,2}}){CLOCK}\s*"),
    re.compile(rf"\s*(?P<year>\d{{4}})/(?P<month>\d{{1,2}})/(?P<day>\d{{1,2}}){CLOCK}\s*"),
    re.compile(rf"\s*(?P<year>\d{{4}})(?P<month>\d{{2}})(?P<day>\d{{2}}){CLOCK}\s*"),
    re.compile(rf"\s*(?P<name>[A-Za-z]+)\.?\s+(?P<day>\d{{1,2}}),?\s+(?P<year>\d{{4}}){CLOCK}\s*"),
    re.compile(rf"\s*(?P<day>\d{{1,2}})\s+(?P<name>[A-Za-z]+)\.?,?\s+(?P<year>\d{{4}}){CLOCK}\s*"),
)

type Vector = text_search.Vector
type CellTest = Callable[[Any], bool]


class Table:
    """A recorded table, with what searching it needs worked out once and kept."""

    def __init__(self, resource_id: str, recorded: RecordedTable) -> None:
        self.resource_id = resource_id
        self.fields = recorded.fields
        self.records = recorded.records
        self.names: list[str] = [column["id"] for column in recorded.fields]
        self.positions = {name: position for position, name in enumerate(self.names)}
        self.types: dict[str, str] = {column["id"]: column["type"] for column in recorded.fields}
        self._row_vectors: list[Vector] | None = None
        self._column_vectors: dict[tuple[str, str], list[Vector]] = {}

    def row_vectors(self) -> list[Vector]:
        """Return each row's searchable words: every cell but the unsearched columns."""
        if self._row_vectors is None:
            searched = [
                position
                for position, name in enumerate(self.names)
                if not name.startswith("_") and name != UNSEARCHED_COLUMN
            ]
            self._row_vectors = [
                text_search.vector(
                    " ".join(
                        _cell_text(record[position])
                        for position in searched
                        if record[position] is not None
                    ),
                    text_search.SIMPLE,
                )
                for record in self.records
            ]
        return self._row_vectors

    def column_vectors(self, name: str, language: str) -> list[Vector]:
        """Return one column's words for each row, reduced as `language` reduces a query."""
        key = (name, language)
        if key not in self._column_vectors:
            position = self.positions[name]
            is_timestamp = self.types[name] == "timestamp"
            vectors: list[Vector] = []
            for record in self.records:
                cell = record[position]
                if cell is None:
                    vectors.append({})
                    continue
                # As text, the database writes a timestamp with a space, not a "T".
                text = cell.replace("T", " ") if is_timestamp else _cell_text(cell)
                vectors.append(text_search.vector(text, language))
            self._column_vectors[key] = vectors
        return self._column_vectors[key]


@dataclass(frozen=True)
class RowRequest:
    """A `datastore_search` request whose parameters each passed the portal's first check.

    `optional` holds the parameters that are echoed only when sent: `distinct`,
    `fields`, `filters`, `full_text`, `language`, `offset`, `plain`, `q` and `sort`.
    """

    sent: Mapping[str, str]
    resource_id: str
    limit: int
    include_total: bool
    records_format: str
    total_estimation_threshold: int | None
    optional: Mapping[str, Any]
    unknown: tuple[str, ...]

    @property
    def offset(self) -> int:
        return self.optional.get("offset") or 0

    @property
    def row_search(self) -> str:
        """The text looked for in whole rows; empty if there is none."""
        searched = self.optional.get("q")
        return self.optional.get("full_text") or (searched if isinstance(searched, str) else "")

    @property
    def column_searches(self) -> dict[str, Any]:
        """The text looked for in single columns, by column name."""
        searched = self.optional.get("q")
        return searched if isinstance(searched, dict) else {}

    def echo(self) -> dict[str, Any]:
        """Return the parameters the portal repeats in its answer, in its order."""
        echoed = {
            **self.optional,
            "include_total": self.include_total,
            "limit": self.limit,
            "records_format": self.records_format,
            "resource_id": self.resource_id,
            "total_estimation_threshold": self.total_estimation_threshold,
        }
        return dict(sorted(echoed.items()))


def table_id(params: Mapping[str, str]) -> str:
    """Return the table a request names; `id` is accepted for `resource_id`."""
    resource_id = params.get("id") or params.get("resource_id")
    if not resource_id:
        raise RequestRefusedError({"resource_id": ["Missing value"]})
    return resource_id


def read_request(params: Mapping[str, str]) -> RowRequest:
    """Check each parameter by itself, as the portal does before it looks for the table.

    Raises `RequestRefusedError` naming every parameter that fails.
    """
    errors: dict[str, list[str]] = {}
    optional: dict[str, Any] = {}

    resource_id = params.get("id") or params.get("resource_id") or ""
    if not resource_id:
        errors["resource_id"] = ["Missing value"]

    limit = read_row_count(params, "limit", errors)
    limit = DEFAULT_LIMIT if limit is None else min(limit, MOST_ROWS)
    threshold = read_integer(params, "total_estimation_threshold", errors)

    records_format = params.get("records_format") or RECORD_FORMATS[0]
    if records_format not in RECORD_FORMATS:
        errors["records_format"] = [f"Value must be one of {list(RECORD_FORMATS)}"]

    for name in ("fields", "full_text", "language", "sort"):
        if name in params:
            optional[name] = params[name]
    for name in ("distinct", "plain"):
        if name in params:
            optional[name] = is_true(params[name])
    if "offset" in params:
        optional["offset"] = read_integer(params, "offset", errors)
    if "filters" in params:
        try:
            optional["filters"] = read_json(params["filters"])
        except (ValueError, RecursionError):
            errors["filters"] = ["Cannot parse JSON"]
    if "q" in params:
        optional["q"] = _read_search_text(params["q"])

    if errors:
        raise RequestRefusedError(dict(sorted(errors.items())))
    include_total = params.get("include_total", "")
    return RowRequest(
        sent=params,
        resource_id=resource_id,
        limit=limit,
        include_total=is_true(include_total) if include_total else True,
        records_format=records_format,
        total_estimation_threshold=threshold,
        optional=optional,
        unknown=tuple(name for name in params if name not in KNOWN_PARAMETERS),
    )


def _read_search_text(text: str) -> str | dict[str, Any]:
    """Return `q` as the portal reads it: per column if it is a JSON object, else as text."""
    try:
        parsed = read_json(text)
    except (ValueError, RecursionError):
        return text
    return parsed if isinstance(parsed, dict) else text


def _split(text: str) -> list[str]:
    """Split a comma-separated parameter; the portal knows no way to quote a comma."""
    return [part.strip() for part in text.split(",")]


def _selected_names(request: RowRequest) -> list[str]:
    """Return the columns `fields` asks for; empty means all of them.

    A name may be given in double quotes.
    """
    fields = request.optional.get("fields")
    if not fields:
        return []
    return [name.strip('"') if name[:1] == name[-1:] else name for name in _split(fields)]


@dataclass(frozen=True)
class _SortKey:
    """One sort clause: the column's place in a row, its direction and where nulls go."""

    position: int
    is_text: bool
    descending: bool
    nulls_first: bool


def _read_sort_clause(table: Table, clause: str) -> _SortKey | None:
    """Read one sort clause; None if it is malformed or names no column."""
    match = SORT_CLAUSE.fullmatch(clause)
    if match is None:
        return None
    name, direction, nulls = match.groups()
    if len(name) > 1 and name[0] == name[-1] == '"':
        name = name[1:-1]
    if name not in table.positions:
        return None
    descending = (direction or "").lower() == "desc"
    # Left to itself the database puts nulls last going up and first going down.
    nulls_first = descending if nulls is None else nulls.lower() == "first"
    return _SortKey(table.positions[name], table.types[name] == "text", descending, nulls_first)


def _rank_names(request: RowRequest) -> list[str]:
    """Return the rank columns a search adds: one for the row, one per column searched."""
    names = [RANK] if request.row_search else []
    return names + [f"{RANK} {name}" for name in request.column_searches]


def _check_against_table(table: Table, request: RowRequest) -> list[_SortKey]:
    """Make the portal's second check: every name in the request must fit the table.

    The portal reports the first parameter, in alphabetical order, that does
    not. Returns the sort clauses, read.
    """
    optional = request.optional
    filters = optional.get("filters", {})
    if not isinstance(filters, dict):
        # The portal's software assumes an object here and fails on anything else.
        raise PortalFailureError
    if request.unknown:
        raise RequestRefusedError({"__extras": [f'invalid value "{request.unknown[0]}"']})
    allowed = {*table.positions, *_rank_names(request)}
    for name in _selected_names(request):
        if name not in allowed:
            raise invalid_value("fields", name)
    for name in filters:
        if name not in table.positions:
            raise invalid_value("filters", name)
    offset = optional.get("offset")
    if offset is not None and offset < 0:
        raise invalid_value("offset", offset)
    for name, value in request.column_searches.items():
        if name not in table.positions or not isinstance(value, str):
            raise invalid_value("q", name)
    sort_keys: list[_SortKey] = []
    sort = optional.get("sort")
    for clause in _split(sort) if sort else []:
        key = _read_sort_clause(table, clause)
        if key is None:
            raise invalid_value("sort", clause)
        sort_keys.append(key)
    return sort_keys


@dataclass(frozen=True)
class _Rank:
    """A rank value, which the portal prints in single precision."""

    value: float

    def __str__(self) -> str:
        return text_search.rank_text(self.value)


def _cell_text(value: Any) -> str:
    """Write a cell as the database writes it into JSON, without the quotes of a string."""
    if isinstance(value, str):
        return value
    return str(value) if isinstance(value, _Rank) else json.dumps(value)


def _filter_literal_type(value: int | float) -> str:
    """Name the type the database gives a number written in a query."""
    if isinstance(value, float):
        return "numeric"
    if abs(value) < 2**31:
        return "integer"
    return "bigint" if abs(value) < 2**63 else "numeric"


def _number_test(column_type: str, value: Any) -> CellTest:
    """Build the test for a filter value on a number column."""
    if isinstance(value, bool):
        raise query_refusal(f"operator does not exist: {NATIVE_TYPES[column_type]} = boolean")
    number = _read_number_text(column_type, value) if isinstance(value, str) else value
    if column_type in FLOAT_TYPES:
        try:
            wanted = float(number)
        except OverflowError:
            wanted = math.inf
        if math.isinf(wanted):
            raise query_refusal(f'"{value}" is out of range for type {NATIVE_TYPES[column_type]}')
        return lambda cell: cell is not None and float(cell) == wanted
    exact = Decimal(str(number))
    return lambda cell: cell is not None and Decimal(str(cell)) == exact


def _read_number_text(column_type: str, text: str) -> int | float | Decimal:
    """Read a quoted filter value as a number of the column's type, as the database would."""
    native = NATIVE_TYPES[column_type]
    if column_type in WHOLE_NUMBER_TYPES:
        if not WHOLE_NUMBER_TEXT.fullmatch(text):
            raise query_refusal(f'invalid input syntax for type {native}: "{text}"')
        number = int(text)
        if not -WHOLE_NUMBER_RANGES[column_type] <= number < WHOLE_NUMBER_RANGES[column_type]:
            raise query_refusal(f'value "{text}" is out of range for type {native}')
        return number
    if text.strip().lower() == "nan":
        return float("nan")
    if not NUMBER_TEXT.fullmatch(text):
        raise query_refusal(f'invalid input syntax for type {native}: "{text}"')
    if column_type in FLOAT_TYPES:
        return float(text)
    try:
        return Decimal(text.strip())
    except InvalidOperation:
        raise query_refusal("value overflows numeric format") from None


def _read_moment_text(column_type: str, text: str) -> str:
    """Read a quoted filter value as a date and time; return it as the snapshot writes one.

    Understood: ISO dates with or without a time, the same with slashes or
    with no separators, and dates with the month's English name. A time zone
    is read and ignored, as the database does for these column types.
    """
    for pattern in MOMENT_TEXTS:
        match = pattern.fullmatch(text)
        if match is None:
            continue
        parts = match.groupdict()
        month = _month_number(parts["name"]) if "name" in parts else int(parts["month"])
        hour, minute, second, fraction = match.groups()[-4:]
        if month is None:
            break
        try:
            moment = datetime(
                int(parts["year"]),
                month,
                int(parts["day"]),
                int(hour or 0),
                int(minute or 0),
                int(second or 0),
            )
        except ValueError:
            raise query_refusal(f'date/time field value out of range: "{text}"') from None
        if column_type == "date":
            return moment.strftime("%Y-%m-%d")
        if fraction and fraction.strip(".0"):
            # The snapshot holds whole seconds, so a fraction of one equals no cell.
            return ""
        return moment.strftime("%Y-%m-%dT%H:%M:%S")
    raise query_refusal(f'invalid input syntax for type {column_type}: "{text}"')


def _month_number(name: str) -> int | None:
    """Return the month an English name or its three-letter short form stands for."""
    lowered = name.lower()
    for number, month in enumerate(MONTHS, start=1):
        if lowered == month or lowered == month[:3]:
            return number
    return None


def _moment_test(column_type: str, value: Any) -> CellTest:
    """Build the test for a filter value on a date or timestamp column."""
    if isinstance(value, bool):
        raise query_refusal(f"operator does not exist: {NATIVE_TYPES[column_type]} = boolean")
    if isinstance(value, int | float):
        literal = _filter_literal_type(value)
        raise query_refusal(f"operator does not exist: {NATIVE_TYPES[column_type]} = {literal}")
    wanted = _read_moment_text(column_type, value)
    return lambda cell: cell == wanted


def _text_test(value: Any) -> CellTest:
    """Build the test for a filter value on a text column: the same text, case included.

    The portal turns any other value into text the way Python prints it, so a
    number finds the cells that spell it and a null those that hold `None`.
    """
    wanted = str(value)
    return lambda cell: cell == wanted


def _never(_cell: Any) -> bool:
    return False


def _value_test(column_type: str, value: Any) -> CellTest:
    """Build the test one filter value puts to a cell of a column."""
    if column_type not in NUMBER_TYPES | MOMENT_TYPES:
        return _text_test(value)
    if value is None:
        return _never
    if isinstance(value, list):
        raise query_refusal(f"operator does not exist: {NATIVE_TYPES[column_type]} = text[]")
    if column_type in NUMBER_TYPES:
        return _number_test(column_type, value)
    return _moment_test(column_type, value)


def _check_filters_can_be_sent(table: Table, filters: Mapping[str, Any]) -> None:
    """Refuse an object as a filter value; the portal cannot pass one to the database.

    On a text column it can, because the object is turned into text first.
    """
    for name, value in filters.items():
        values = value if isinstance(value, list) else [value]
        is_typed = table.types[name] in NUMBER_TYPES | MOMENT_TYPES
        if is_typed and any(isinstance(item, dict) for item in values):
            raise query_refusal("can't adapt type 'dict'")


def _filter_tests(table: Table, filters: Mapping[str, Any]) -> list[tuple[int, CellTest]]:
    """Build one test per filter; a list of values means any of them."""
    tests: list[tuple[int, CellTest]] = []
    for name, value in filters.items():
        column_type = table.types[name]
        if isinstance(value, list):
            alternatives = [_value_test(column_type, item) for item in value]
            tests.append((table.positions[name], _any_of(alternatives)))
        else:
            tests.append((table.positions[name], _value_test(column_type, value)))
    return tests


def _any_of(tests: Sequence[CellTest]) -> CellTest:
    return lambda cell: any(test(cell) for test in tests)


@dataclass(frozen=True)
class _TextCondition:
    """One text search: its query, the vectors it is ranked on, and what else must match."""

    query: text_search.Query | None
    vectors: list[Vector]
    whole_rows: list[Vector] | None

    def accepts(self, row: int) -> bool:
        if self.whole_rows is not None and not text_search.matches(
            self.whole_rows[row], self.query
        ):
            return False
        return text_search.matches(self.vectors[row], self.query)

    def rank(self, row: int) -> float:
        return text_search.rank(self.vectors[row], self.query)


def _configuration(language: str | None) -> str:
    """Return the search configuration a request asks for, if this module has it."""
    name = (language or DEFAULT_LANGUAGE).lower()
    if name in text_search.LANGUAGES:
        return name
    if name in OTHER_CONFIGURATIONS:
        raise RequestRefusedError(
            {"language": [f'The frozen portal searches in "english" and "simple" only: "{name}"']}
        )
    raise query_refusal(f'text search configuration "{name}" does not exist')


def _text_conditions(table: Table, request: RowRequest, language: str) -> list[_TextCondition]:
    """Build the text searches of a request, in the order of `_rank_names`."""
    is_plain = request.optional.get("plain", True)
    build = text_search.plain_query if is_plain else text_search.expression_query
    conditions: list[_TextCondition] = []
    try:
        if request.row_search:
            query = build(request.row_search, language)
            conditions.append(_TextCondition(query, table.row_vectors(), None))
        for name, text in request.column_searches.items():
            # A column that is not text must also be found by the search of the whole row.
            whole_rows = None if table.types[name] == "text" else table.row_vectors()
            vectors = table.column_vectors(name, language)
            conditions.append(_TextCondition(build(text, language), vectors, whole_rows))
    except text_search.QuerySyntaxError as error:
        raise query_refusal(str(error)) from None
    return conditions


def _ordered(table: Table, rows: list[int], sort_keys: list[_SortKey]) -> list[int]:
    """Sort row numbers by the sort clauses; rows that tie keep their `_id` order."""
    records = table.records
    for key in reversed(sort_keys):
        position = key.position
        present = [row for row in rows if records[row][position] is not None]
        absent = [row for row in rows if records[row][position] is None]
        if key.is_text:
            present.sort(key=lambda row: sort_key(records[row][position]), reverse=key.descending)
        else:
            present.sort(key=lambda row: records[row][position], reverse=key.descending)
        rows = absent + present if key.nulls_first else present + absent
    return rows


def _csv_value(text: str, delimiter: str) -> str:
    """Quote a value for the database's CSV output if it needs quoting."""
    if text == "" or any(character in text for character in (delimiter, '"', "\n", "\r")):
        return '"' + text.replace('"', '""') + '"'
    return text


def _links(request: RowRequest, action_path: str) -> dict[str, str]:
    """Build the paging links: the request as sent, with the offset moved.

    A parameter sent with no value is dropped, and there is a link back only
    when a whole page lies before this one.
    """
    arguments = {name: value for name, value in request.sent.items() if value != ""}
    address = f"{action_path}/datastore_search?"
    first = {name: value for name, value in arguments.items() if name != "offset"}
    links = {
        "start": address + urlencode(first),
        "next": address + urlencode({**arguments, "offset": request.offset + request.limit}),
    }
    if request.offset - request.limit > 0:
        earlier = {**arguments, "offset": request.offset - request.limit}
        links["prev"] = address + urlencode(earlier)
    return links


def search(table: Table, request: RowRequest, action_path: str) -> str:
    """Return the `result` of a row search as JSON text, written as the portal writes it.

    `action_path` is the path the portal's actions are called at; the paging
    links start with it. Raises `RequestRefusedError` for a request the portal
    refuses and `PortalFailureError` for one its software fails on.
    """
    sort_keys = _check_against_table(table, request)
    optional = request.optional
    selected = _selected_names(request)
    rank_names = _rank_names(request)
    # The rank is shown only when the request does not choose its columns.
    shown_ranks = [] if selected else rank_names
    filters = optional.get("filters", {})
    # What is wrong with a query comes to light in this order: a value that
    # cannot be sent, the syntax, the search configuration, each filter value,
    # an offset without a value, the search text.
    _check_filters_can_be_sent(table, filters)
    if shown_ranks and request.records_format == "lists":
        raise query_refusal('syntax error at or near "||"')
    if any(isinstance(value, list) and not value for value in filters.values()):
        raise query_refusal('syntax error at or near ")"')
    language = _configuration(optional.get("language")) if rank_names else DEFAULT_LANGUAGE
    filter_tests = _filter_tests(table, filters)
    if "offset" in optional and optional["offset"] is None:
        raise query_refusal('column "none" does not exist')
    conditions = _text_conditions(table, request, language)

    records = table.records
    rows = [
        row
        for row in range(len(records))
        if all(test(records[row][position]) for position, test in filter_tests)
        and all(condition.accepts(row) for condition in conditions)
    ]
    ranks = {row: tuple(condition.rank(row) for condition in conditions) for row in rows}
    if sort_keys:
        rows = _ordered(table, rows, sort_keys)
    elif conditions:
        rows.sort(key=lambda row: tuple(-value for value in ranks[row]))

    names = selected if selected and not optional.get("full_text") else table.names
    positions = [table.positions.get(name) for name in names]

    def project(row: int) -> tuple[Any, ...]:
        """Return a row's chosen cells; a rank is kept as the text the portal prints."""
        record = records[row]
        cells: list[Any] = []
        for name, position in zip(names, positions, strict=True):
            if position is None:
                cells.append(_Rank(ranks[row][rank_names.index(name)]))
            else:
                cells.append(record[position])
        cells.extend(_Rank(value) for value in ranks[row][: len(shown_ranks)])
        return tuple(cells)

    page = [project(row) for row in rows[request.offset : request.offset + request.limit]]
    is_distinct = optional.get("distinct", False)
    if is_distinct:
        page = list(dict.fromkeys(page))
    total = len({project(row) for row in rows}) if is_distinct else len(rows)

    # `fields` sent without a value chooses no column for the list but all for the records.
    described = selected if "fields" in optional else [*table.names, *shown_ranks]
    descriptions = [
        table.fields[table.positions[name]]
        if name in table.positions
        else {"id": name, "type": RANK_FIELD_TYPE}
        for name in described
    ]

    answer = {name: json.dumps(value) for name, value in request.echo().items()}
    answer["records"] = _write_records(request.records_format, [*names, *shown_ranks], page)
    answer["fields"] = json.dumps(descriptions)
    answer["_links"] = json.dumps(_links(request, action_path))
    if request.include_total:
        answer["total"] = str(total)
        answer["total_was_estimated"] = "false"
    return "{" + ", ".join(f"{json.dumps(name)}: {text}" for name, text in answer.items()) + "}"


def _json_cell(cell: Any) -> str:
    """Write a cell as the database writes it into JSON: compact, text not escaped to ASCII."""
    if isinstance(cell, _Rank):
        return str(cell)
    return json.dumps(cell, ensure_ascii=False, separators=(",", ":"))


def _write_records(records_format: str, columns: list[str], page: list[tuple[Any, ...]]) -> str:
    """Write a page of rows in the asked format, as JSON text.

    Objects and lists come from the database as compact JSON and the portal
    passes them on untouched; CSV and TSV are one string, which the portal
    writes like any other.
    """
    if records_format == "objects":
        keys = [_json_cell(name) for name in columns]
        return (
            "["
            + ",".join(
                "{"
                + ",".join(f"{key}:{_json_cell(cell)}" for key, cell in zip(keys, row, strict=True))
                + "}"
                for row in page
            )
            + "]"
        )
    if records_format == "lists":
        return "[" + ",".join("[" + ",".join(map(_json_cell, row)) + "]" for row in page) + "]"
    delimiter = DELIMITERS[records_format]
    lines = [
        delimiter.join(
            "" if cell is None else _csv_value(_cell_text(cell), delimiter) for cell in row
        )
        for row in page
    ]
    return json.dumps("".join(f"{line}\n" for line in lines))


def describe(table: Table) -> str:
    """Return the `result` of `datastore_info` as JSON text.

    The sizes the portal reports for the table, its indexes and the whole
    database are not in a snapshot and are given as null.
    """
    result = {
        "meta": {
            "id": table.resource_id,
            "count": len(table.records),
            "table_type": "BASE TABLE",
            "size": None,
            "db_size": None,
            "idx_size": None,
            "aliases": [],
        },
        "fields": [
            {
                **column,
                "schema": {
                    "native_type": NATIVE_TYPES.get(column["type"], column["type"]),
                    "notnull": False,
                    "index_name": None,
                    "is_index": False,
                    "uniquekey": False,
                },
            }
            for column in table.fields
            if column["id"] != ID_COLUMN
        ],
    }
    return json.dumps(result)
