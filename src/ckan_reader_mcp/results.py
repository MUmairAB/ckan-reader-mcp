"""What each tool returns.

A field holds either the portal's data or the server's own words, never both.
`notes` holds sentences this server wrote. Every other text field holds text
from the portal, except in `source`, where the portal's name, the page
address, the licence's details and the attribution come from the server's
configuration.
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class _Result(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Source(_Result):
    """Where a result comes from and how to credit it."""

    portal: str
    dataset_id: str | None = None
    page: str
    licence: str | None = None
    licence_url: str | None = None
    attribution: str | None = None
    retrieved_at: datetime


class DatasetMatch(_Result):
    """One dataset found by a search.

    `tables` is how many of its tables can be queried. `table_id` is given if
    there is only one, so that nothing has to be looked up to describe it.
    """

    dataset_id: str
    title: str
    summary: str
    tables: int
    table_id: str | None


class DatasetSearch(_Result):
    """One page of the datasets that match a search, best match first."""

    total: int
    datasets: list[DatasetMatch]
    next_offset: int | None
    notes: list[str]
    source: Source


class TableName(_Result):
    """A table that can be queried."""

    table_id: str
    name: str


class DatasetDetail(_Result):
    """One dataset: what it is, who keeps it, how current it is and which tables it has."""

    dataset_id: str
    title: str
    description: str
    publisher: str | None
    owner_division: str | None
    owner_section: str | None
    owner_unit: str | None
    refresh_rate: str | None
    last_refreshed: str | None
    is_retired: bool | None
    tables: list[TableName]
    next_offset: int | None
    other_files: int
    notes: list[str]
    source: Source


class Column(_Result):
    """One column of a table. `note` is the publisher's remark about it."""

    name: str
    type: str
    note: str | None = None


class TableDescription(_Result):
    """A table's size, its columns and its first rows."""

    table_id: str
    name: str
    rows: int
    columns: list[Column]
    next_offset: int | None
    sample_rows: list[dict[str, Any]]
    notes: list[str]
    source: Source


class RowResult(_Result):
    """Rows of a table. `total` counts all matching rows, not only those shown."""

    total: int
    rows: list[dict[str, Any]]
    next_offset: int | None
    notes: list[str]
    source: Source


class Group(_Result):
    """One value of the grouping column, the figure for its rows, and how many rows it has."""

    group: Any
    value: Any
    rows: int


class Aggregate(_Result):
    """A figure calculated from every matching row, for all of them together or per group.

    `rows` is how many rows matched the filters and `rows_used` how many of
    them had a value to calculate with. `group_count` counts all groups, also
    those of rows without a value in the grouping column.
    """

    operation: str
    column: str | None
    group_by: str | None
    value: Any
    groups: list[Group]
    group_count: int
    next_offset: int | None
    rows: int
    rows_used: int
    notes: list[str]
    source: Source
