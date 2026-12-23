"""Typed calls of the four CKAN read actions the server uses."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ValidationError

from ckan_reader_mcp.config import PortalSettings
from ckan_reader_mcp.errors import (
    PortalRefusalError,
    PortalUnavailableError,
    UnexpectedAnswerError,
)
from ckan_reader_mcp.upstream.payloads import (
    DatasetPage,
    DatasetRecord,
    Envelope,
    ResourceRecord,
    RowPage,
)
from ckan_reader_mcp.upstream.portal import Portal

ROW_NUMBER_COLUMN = "_id"
# The search configuration that takes words as they are written. With the
# portal's default one a search finds a word only if the word is its own
# English stem, so that "committee" finds nothing.
EXACT_WORDS = "simple"


class NotAtPortalError(Exception):
    """The portal has nothing with the ID it was asked for."""


@dataclass(frozen=True)
class Answer[Value]:
    """A value the portal gave, and when it gave it."""

    value: Value
    retrieved_at: datetime


@dataclass(frozen=True)
class RowQuery:
    """Which rows of a table to read. Names and values must have been checked.

    `columns` empty means all of them. `sort_by` empty means the order of the
    table's row numbers, which also settles ties.
    """

    table_id: str
    limit: int
    offset: int = 0
    columns: Sequence[str] = ()
    filters: Mapping[str, Any] | None = None
    search: str = ""
    sort_by: str = ""
    descending: bool = False


def can_be_listed(name: str) -> bool:
    """Return whether a column can be named in a comma-separated parameter.

    The portal has no way to quote a comma, and trims spaces and quotes.
    """
    return "," not in name and '"' not in name and name == name.strip()


class CkanClient:
    """Reads one portal, live or recorded, through typed calls."""

    def __init__(self, settings: PortalSettings, portal: Portal) -> None:
        self.settings = settings
        self._portal = portal

    async def find_datasets(self, words: str, *, limit: int, offset: int) -> Answer[DatasetPage]:
        """Search the catalogue for plain words."""
        params = {"q": words, "rows": str(limit), "start": str(offset)}
        return await self._ask("package_search", params, Envelope[DatasetPage])

    async def dataset(self, dataset_id: str) -> Answer[DatasetRecord]:
        """Return a dataset's record; raise `NotAtPortalError` if there is none."""
        return await self._ask("package_show", {"id": dataset_id}, Envelope[DatasetRecord])

    async def resource(self, resource_id: str) -> Answer[ResourceRecord]:
        """Return a resource's record; raise `NotAtPortalError` if there is none."""
        return await self._ask("resource_show", {"id": resource_id}, Envelope[ResourceRecord])

    async def rows(self, query: RowQuery) -> Answer[RowPage]:
        """Return rows of a table; raise `NotAtPortalError` if there is no such table."""
        order = f'"{ROW_NUMBER_COLUMN}"'
        if query.sort_by:
            direction = "desc" if query.descending else "asc"
            order = f'"{query.sort_by}" {direction} nulls last,{order}'
        params = {
            "resource_id": query.table_id,
            "limit": str(query.limit),
            "offset": str(query.offset),
            "sort": order,
        }
        if query.columns and all(can_be_listed(name) for name in query.columns):
            params["fields"] = ",".join(query.columns)
        if query.filters:
            params["filters"] = json.dumps(query.filters, ensure_ascii=False)
        if query.search:
            params |= {"q": query.search, "language": EXACT_WORDS, "plain": "true"}
        return await self._ask("datastore_search", params, Envelope[RowPage])

    async def _ask[Value: BaseModel](
        self, action: str, params: Mapping[str, str], form: type[Envelope[Value]]
    ) -> Answer[Value]:
        """Call an action and read its result, or raise without repeating what it said."""
        reply = await self._portal.get(action, params)
        if reply.status == 404:
            raise NotAtPortalError
        if reply.status in (400, 409):
            raise PortalRefusalError
        if reply.status != 200:
            raise PortalUnavailableError
        try:
            result = form.model_validate_json(reply.body).result
        except ValidationError:
            # The message of this error quotes the portal's text.
            raise UnexpectedAnswerError from None
        return Answer(result, reply.retrieved_at)
