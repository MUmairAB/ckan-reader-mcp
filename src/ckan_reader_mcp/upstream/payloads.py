"""The parts of a CKAN portal's answers that the server reads, as typed models.

Portals add fields of their own to every record. Those not named here are
ignored; one that is named and has another type makes the answer unreadable.
Text in these models is the portal's, untouched and unbounded.
"""

from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class _Payload(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class Envelope[Result](_Payload):
    """What CKAN wraps every successful answer in."""

    success: Literal[True]
    result: Result


class ResourceRecord(_Payload):
    """One file or table of a dataset."""

    id: str
    package_id: str | None = None
    name: str | None = None
    format: str | None = None
    datastore_active: bool | None = None


class OrganizationRecord(_Payload):
    """The organization that publishes a dataset."""

    title: str | None = None


class DatasetRecord(_Payload):
    """One dataset of a catalogue.

    The refresh rate, the date of the last refresh and the owner within the
    publisher are not CKAN's own fields. They are read under the names the
    supported portals use.
    """

    id: str
    name: str
    title: str | None = None
    notes: str | None = None
    excerpt: str | None = None
    license_id: str | None = None
    license_title: str | None = None
    organization: OrganizationRecord | None = None
    owner_division: str | None = None
    owner_section: str | None = None
    owner_unit: str | None = None
    refresh_rate: str | None = Field(
        default=None, validation_alias=AliasChoices("refresh_rate", "frequency")
    )
    last_refreshed: str | None = Field(
        default=None, validation_alias=AliasChoices("last_refreshed", "date_modified")
    )
    is_retired: bool | None = None
    resources: tuple[ResourceRecord, ...] = ()

    @property
    def tables(self) -> tuple[ResourceRecord, ...]:
        """The resources whose rows can be queried."""
        return tuple(resource for resource in self.resources if resource.datastore_active)


class DatasetPage(_Payload):
    """One page of a dataset search."""

    count: int
    results: tuple[DatasetRecord, ...]


class ColumnInfo(_Payload):
    """What the publisher says about a column."""

    label: str | None = None
    notes: str | None = None


class ColumnRecord(_Payload):
    """One column of a table, with the database's name for its type."""

    id: str
    type: str
    info: ColumnInfo | None = None


class RowPage(_Payload):
    """One page of a table's rows, each a mapping from column name to cell."""

    fields: tuple[ColumnRecord, ...]
    records: tuple[dict[str, Any], ...]
    total: int
    total_was_estimated: bool = False
