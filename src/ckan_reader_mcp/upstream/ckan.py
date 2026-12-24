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
    PortalTimeoutError,
    PortalUnavailableError,
    UnexpectedAnswerError,
)
from ckan_reader_mcp.upstream.cache import AnswerCache
from ckan_reader_mcp.upstream.payloads import (
    DatasetPage,
    DatasetRecord,
    Envelope,
    ResourceRecord,
    RowPage,
)
from ckan_reader_mcp.upstream.portal import Portal

ROW_NUMBER_COLUMN = "_id"
# The status of a portal that waited too long for the request.
REQUEST_TIMEOUT = 408


class NotAtPortalError(Exception):
    """The portal has nothing with the ID it was asked for."""


@dataclass(frozen=True)
class Answer[Value]:
    """A value the portal gave, when it gave it, and how many bytes it took.

    `was_kept` says that it was given to an earlier call and comes from the cache.
    """

    value: Value
    retrieved_at: datetime
    size: int = 0
    was_kept: bool = False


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
    """Reads one portal, live or recorded, through typed calls.

    With a cache, an answer that could be read is given again to the same call.
    """

    def __init__(
        self, settings: PortalSettings, portal: Portal, cache: AnswerCache | None = None
    ) -> None:
        self.settings = settings
        self._portal = portal
        self._cache = cache

    async def find_datasets(self, words: str, *, limit: int, offset: int) -> Answer[DatasetPage]:
        """Search the catalogue for plain words."""
        params = {"q": words, "rows": str(limit), "start": str(offset)}
        try:
            return await self._ask("package_search", params, Envelope[DatasetPage])
        except NotAtPortalError:
            # It is the search itself that is missing, not something looked for.
            raise PortalUnavailableError from None

    async def dataset(self, dataset_id: str) -> Answer[DatasetRecord]:
        """Return a dataset's record; raise `NotAtPortalError` if there is none."""
        return await self._ask("package_show", {"id": dataset_id}, Envelope[DatasetRecord])

    async def resource(self, resource_id: str) -> Answer[ResourceRecord]:
        """Return a resource's record; raise `NotAtPortalError` if there is none."""
        return await self._ask("resource_show", {"id": resource_id}, Envelope[ResourceRecord])

    async def rows(self, query: RowQuery, *, fresh: bool = False) -> Answer[RowPage]:
        """Return rows of a table; raise `NotAtPortalError` if there is no such table.

        `fresh` asks the portal even if the cache has an answer. Pages that are
        put together have to come from one reading of the table.
        """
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
            params |= {"q": query.search, "plain": "true"}
            if self.settings.search_language:
                params["language"] = self.settings.search_language
        return await self._ask("datastore_search", params, Envelope[RowPage], fresh=fresh)

    async def _ask[Value: BaseModel](
        self,
        action: str,
        params: Mapping[str, str],
        form: type[Envelope[Value]],
        *,
        fresh: bool = False,
    ) -> Answer[Value]:
        """Call an action and read its result, or raise without repeating what it said."""
        cache = None if fresh else self._cache
        kept = cache.find(self.settings.key, action, params) if cache is not None else None
        reply = kept if kept is not None else await self._portal.get(action, params)
        if reply.status == 404:
            raise NotAtPortalError
        if reply.status == REQUEST_TIMEOUT:
            raise PortalTimeoutError
        if 400 <= reply.status < 500:
            raise PortalRefusalError
        if reply.status != 200:
            raise PortalUnavailableError
        try:
            result = form.model_validate_json(reply.body).result
        except ValidationError:
            # The message of this error quotes the portal's text.
            raise UnexpectedAnswerError from None
        if cache is not None and kept is None:
            cache.keep(self.settings.key, action, params, reply)
        return Answer(result, reply.retrieved_at, len(reply.body), was_kept=kept is not None)
