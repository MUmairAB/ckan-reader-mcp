"""Answer the catalogue actions from the recorded datasets.

`package_search` reads its query as `catalogue_query` describes and finds
datasets with `catalogue_index`. `package_show`, `package_list` and
`resource_show` look a record up.

Datasets that tie on every sort key come back in name order here; the portal
returns them in the order its search engine happens to hold them. A search
option this module does not have is refused by name, never ignored.
"""

import re
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ckan_reader_mcp.upstream.frozen import catalogue_query
from ckan_reader_mcp.upstream.frozen.catalogue_index import (
    DATE_FIELDS,
    CatalogueIndex,
    Scores,
    first_term,
)
from ckan_reader_mcp.upstream.frozen.catalogue_query import CatalogueSyntaxError
from ckan_reader_mcp.upstream.frozen.collation import sort_key
from ckan_reader_mcp.upstream.frozen.parameters import (
    read_integer,
    read_json,
    read_natural,
    read_row_count,
)
from ckan_reader_mcp.upstream.frozen.replies import NotFoundError, RequestRefusedError
from ckan_reader_mcp.upstream.frozen.text_search import rank_text, single
from ckan_reader_mcp.upstream.snapshot import Snapshot

DEFAULT_ROWS = 10
MOST_ROWS = 1_000
DEFAULT_FACET_LIMIT = 50
DEFAULT_SORT = "score desc, metadata_modified desc"
SORT_CLAUSE = re.compile(r"(\S+) +(asc|desc)", re.IGNORECASE)
READ_PARAMETERS = frozenset(
    {"facet.field", "facet.limit", "facet.mincount", "fl", "fq", "q", "rows", "sort", "start"}
)
# These change nothing for a caller who is not signed in.
IGNORED_PARAMETERS = frozenset(
    {"facet", "include_deleted", "include_drafts", "include_private", "use_default_schema"}
)
UNSUPPORTED_PARAMETERS = frozenset(
    {"bf", "boost", "defType", "df", "extras", "fq_list", "mm", "qf", "qt", "tie"}
)
# The fields `fl` can return, in the order the portal writes them.
RETURNED_FIELDS = (
    "id",
    "name",
    "title",
    "notes",
    "license_id",
    "metadata_created",
    "metadata_modified",
    "state",
    "capacity",
    "organization",
    "groups",
    "tags",
    "res_name",
    "res_format",
    "res_url",
    "dataset_type",
)
LIST_FIELDS = frozenset({"groups", "res_format", "res_name", "res_url", "tags"})
SPLIT_FIELDS = frozenset({"notes", "res_description", "res_name", "text", "title"})


@dataclass(frozen=True)
class _SearchRequest:
    """A `package_search` request whose parameters are each valid."""

    query: str
    filter_query: str
    rows: int
    start: int
    sort: str
    returned_fields: tuple[str, ...]
    facet_fields: tuple[str, ...]
    facet_limit: int
    facet_least: int


def _bad_query(message: str) -> RequestRefusedError:
    kind = "Search Query Error"
    text = f"Search Query is invalid: {message}"
    return RequestRefusedError({"__type": kind, "message": text}, status=400, kind=kind)


def _engine_error(reason: str) -> RequestRefusedError:
    """Build the refusal for a query the search engine cannot read.

    The portal quotes all its engine's parameters here; only the reason is kept.
    """
    kind = "Search Error"
    text = f"Search error: 'SOLR returned an error running query: {reason}'"
    return RequestRefusedError({"__type": kind, "message": text}, kind=kind)


def _read_facet_fields(text: str, errors: dict[str, list[str]]) -> tuple[str, ...]:
    try:
        fields = read_json(text)
    except (ValueError, RecursionError):
        errors["facet.field"] = ["Could not parse as valid JSON", "Not a list"]
        return ()
    if not isinstance(fields, list):
        errors["facet.field"] = ["Not a list"]
        return ()
    return tuple(str(field) for field in fields)


def _read_search_request(params: Mapping[str, str]) -> _SearchRequest:
    errors: dict[str, list[str]] = {}
    rows = read_row_count(params, "rows", errors)
    start = read_natural(params, "start", errors)
    facet_limit = read_integer(params, "facet.limit", errors)
    facet_least = read_natural(params, "facet.mincount", errors)
    facet_fields: tuple[str, ...] = ()
    if params.get("facet.field"):
        facet_fields = _read_facet_fields(params["facet.field"], errors)
    returned = tuple(name for name in re.split(r"[,\s]+", params.get("fl", "")) if name)
    for name in params:
        if name in UNSUPPORTED_PARAMETERS or (name == "fl" and "*" in params["fl"]):
            errors[name] = ["The frozen portal does not support this search option"]
    for field in facet_fields:
        if field in SPLIT_FIELDS:
            errors["facet.field"] = [f'The frozen portal cannot count the words of "{field}"']
    if errors:
        raise RequestRefusedError(dict(sorted(errors.items())))
    known = READ_PARAMETERS | IGNORED_PARAMETERS
    unknown = [name for name in params if name not in known]
    if unknown:
        raise _bad_query(f'"Invalid search parameters: {unknown}"')
    return _SearchRequest(
        query=params.get("q", ""),
        filter_query=params.get("fq", ""),
        rows=DEFAULT_ROWS if rows is None else min(rows, MOST_ROWS),
        start=start or 0,
        sort=params.get("sort") or DEFAULT_SORT,
        returned_fields=returned,
        facet_fields=facet_fields,
        facet_limit=DEFAULT_FACET_LIMIT if facet_limit is None else facet_limit,
        facet_least=1 if facet_least is None else facet_least,
    )


class Catalogue:
    """The recorded datasets as the portal's catalogue actions show them."""

    def __init__(self, snapshot: Snapshot) -> None:
        self._datasets = snapshot.datasets
        self._index = CatalogueIndex(snapshot.datasets, now=snapshot.manifest.recorded_to)
        self._by_name = {dataset["name"]: dataset for dataset in snapshot.datasets}
        self._by_id = {dataset["id"]: dataset for dataset in snapshot.datasets}
        self._resources = {
            resource["id"]: resource
            for dataset in snapshot.datasets
            for resource in dataset["resources"]
        }

    def search(self, params: Mapping[str, str]) -> dict[str, Any]:
        """Return the `result` of `package_search`."""
        request = _read_search_request(params)
        clauses = _read_sort(request.sort)
        try:
            found = self._find(request)
        except CatalogueSyntaxError as error:
            raise _engine_error(str(error)) from None
        order = self._ordered(found, clauses)
        page = order[request.start : request.start + request.rows]
        facets = {field: self._facet(field, found, request) for field in request.facet_fields}
        return {
            "count": len(found),
            "facets": facets,
            "results": [
                self._returned(place, found[place], request.returned_fields)
                if request.returned_fields
                else self._datasets[place]
                for place in page
            ],
            "sort": request.sort,
            "search_facets": {
                field: self._described_facet(field, counts) for field, counts in facets.items()
            },
        }

    def _find(self, request: _SearchRequest) -> Scores:
        text = request.query
        if not text.strip():
            query: catalogue_query.Query = catalogue_query.Everything()
        elif ":" in text:
            query = catalogue_query.language_query(text)
        else:
            query = catalogue_query.words_query(text)
        found = self._index.search(query)
        if request.filter_query.strip():
            kept = self._index.search(catalogue_query.filter_query(request.filter_query))
            found = {place: score for place, score in found.items() if place in kept}
        return found

    def _ordered(self, found: Scores, clauses: list[tuple[str, bool]]) -> list[int]:
        """Sort the found datasets; one without a value for a key goes last."""
        order = sorted(found, key=lambda place: self._datasets[place]["name"])
        for field, is_descending in reversed(clauses):
            key = self._sort_key(field, found)
            present = [place for place in order if key(place) != ""]
            absent = [place for place in order if key(place) == ""]
            order = sorted(present, key=key, reverse=is_descending) + absent
        return order

    def _sort_key(self, field: str, found: Scores) -> Callable[[int], float | str]:
        if field == "score":
            return lambda place: single(found[place])
        if field == "title":
            return lambda place: first_term(self._datasets[place]["title"])

        def value(place: int) -> str:
            values = self._index.values(self._datasets[place], field)
            return values[0] if values and field not in LIST_FIELDS else ""

        return value

    def _facet(self, field: str, found: Scores, request: _SearchRequest) -> dict[str, int]:
        """Count the found datasets by value: the most frequent first, then by value."""
        counts = Counter(
            value
            for place in found
            for value in set(self._index.values(self._datasets[place], field))
        )
        ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        kept = [(value, count) for value, count in ranked if count >= request.facet_least]
        return dict(kept if request.facet_limit < 0 else kept[: request.facet_limit])

    def _described_facet(self, field: str, counts: Mapping[str, int]) -> dict[str, Any]:
        """Describe a facet's values, which the portal lists by display name, last first."""
        titles = {}
        if field == "organization":
            organizations = [dataset["organization"] for dataset in self._datasets]
            titles = {item["name"]: item["title"] for item in organizations if item}
        items = [
            {"name": value, "display_name": titles.get(value, value), "count": count}
            for value, count in counts.items()
        ]
        items.sort(key=lambda item: item["display_name"], reverse=True)
        return {"title": field, "items": items}

    def _returned(self, place: int, score: float, fields: tuple[str, ...]) -> dict[str, Any]:
        """Return the fields `fl` asks for, as the search engine holds them."""
        dataset = self._datasets[place]
        returned: dict[str, Any] = {}
        for field in RETURNED_FIELDS:
            if field not in fields:
                continue
            if field in ("title", "notes"):
                values = [dataset[field]] if dataset.get(field) else []
            elif field in ("res_name", "res_url"):
                values = [item.get(field[4:]) or "" for item in dataset["resources"]]
            else:
                values = self._index.values(dataset, field)
            if field in DATE_FIELDS:
                values = [f"{value[:23]}Z" for value in values]
            if values:
                returned[field] = values if field in LIST_FIELDS else values[0]
        if "score" in fields:
            # Written with the fewest digits that single precision needs.
            returned["score"] = float(rank_text(single(score)))
        return returned

    def show(self, params: Mapping[str, str]) -> dict[str, Any]:
        """Return the dataset `package_show` asks for, by name or by ID."""
        wanted = params.get("id") or params.get("name_or_id")
        if not wanted:
            raise RequestRefusedError({"name_or_id": ["Missing value"]})
        dataset = self._by_name.get(wanted) or self._by_id.get(wanted)
        if dataset is None:
            raise NotFoundError
        return dataset

    def names(self, params: Mapping[str, str]) -> list[str]:
        """Return the dataset names `package_list` asks for, in the database's text order."""
        errors: dict[str, list[str]] = {}
        limit = read_natural(params, "limit", errors)
        offset = read_natural(params, "offset", errors) or 0
        if errors:
            raise RequestRefusedError(errors)
        names = sorted(self._by_name, key=sort_key)
        return names[offset:] if limit is None else names[offset : offset + limit]

    def resource(self, params: Mapping[str, str]) -> dict[str, Any]:
        """Return the resource record `resource_show` asks for."""
        wanted = params.get("id")
        if not wanted:
            raise RequestRefusedError({"id": ["Missing value"]})
        resource = self._resources.get(wanted)
        if resource is None:
            raise NotFoundError
        return resource


def _read_sort(text: str) -> list[tuple[str, bool]]:
    """Read a sort text into fields and whether each runs from last to first."""
    clauses: list[tuple[str, bool]] = []
    for clause in text.split(","):
        match = SORT_CLAUSE.fullmatch(clause.strip())
        if match is None:
            raise _bad_query("'Invalid \"sort\" parameter'")
        clauses.append((match.group(1), match.group(2).lower() == "desc"))
    return clauses
