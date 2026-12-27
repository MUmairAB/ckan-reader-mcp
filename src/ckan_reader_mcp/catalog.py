"""Find datasets and read what the catalogue says about one."""

from datetime import datetime
from typing import Any

from ckan_reader_mcp import arguments
from ckan_reader_mcp.bounds import largest_that_fits, one_line, short_text
from ckan_reader_mcp.config import PortalSettings
from ckan_reader_mcp.errors import UnknownDatasetError
from ckan_reader_mcp.results import DatasetDetail, DatasetMatch, DatasetSearch, Source, TableName
from ckan_reader_mcp.upstream.ckan import CkanClient, NotAtPortalError
from ckan_reader_mcp.upstream.payloads import DatasetRecord

DEFAULT_DATASETS = 5
MOST_DATASETS = 10
TITLE_CHARACTERS = 150
SUMMARY_CHARACTERS = 200
DESCRIPTION_CHARACTERS = 600
DETAIL_CHARACTERS = 100
NAME_CHARACTERS = 100


def dataset_source(
    settings: PortalSettings, dataset: DatasetRecord, retrieved_at: datetime
) -> Source:
    """Say where data of a dataset comes from.

    The attribution statement is given only for a licence the configuration
    knows. For any other the portal's own name for it is passed on.
    """
    licence = settings.licences.get(dataset.license_id or "")
    return Source(
        portal=settings.title,
        dataset_id=short_text(dataset.name, NAME_CHARACTERS),
        page=settings.page_of(short_text(dataset.name, NAME_CHARACTERS)),
        licence=licence.name if licence else _detail(dataset.license_title),
        licence_url=licence.url if licence else None,
        attribution=licence.attribution if licence else None,
        retrieved_at=retrieved_at,
    )


def _detail(text: str | None) -> str | None:
    """Return a short fact from a record, or None if the portal gives none."""
    return short_text(text, DETAIL_CHARACTERS) or None


def _tables_of(dataset: DatasetRecord) -> list[TableName]:
    """Return the tables of a dataset that can be asked for."""
    return [
        TableName(table_id=table.id, name=short_text(table.name, NAME_CHARACTERS))
        for table in dataset.tables
        if arguments.TABLE_ID.fullmatch(table.id)
    ]


def _match(dataset: DatasetRecord) -> DatasetMatch:
    """Describe a dataset in the result of a search."""
    tables = _tables_of(dataset)
    return DatasetMatch(
        dataset_id=short_text(dataset.name, NAME_CHARACTERS),
        title=short_text(dataset.title, TITLE_CHARACTERS),
        summary=short_text(dataset.excerpt or dataset.notes, SUMMARY_CHARACTERS),
        tables=len(tables),
        table_id=tables[0].table_id if len(tables) == 1 else None,
    )


async def search_datasets(
    client: CkanClient, query: Any, limit: Any = DEFAULT_DATASETS, offset: Any = 0
) -> DatasetSearch:
    """Find datasets whose title, description or tags contain the words of `query`."""
    words = arguments.catalogue_words("query", query)
    limit = arguments.whole_number("limit", limit, 1, MOST_DATASETS)
    offset = arguments.offset(offset)
    answer = await client.find_datasets(words, limit=limit, offset=offset)
    page = answer.value
    matches = [_match(dataset) for dataset in page.results[:limit]]
    source = Source(
        portal=client.settings.title,
        page=client.settings.home_page,
        retrieved_at=answer.retrieved_at,
    )

    def build(shown: int) -> DatasetSearch:
        end = offset + shown
        notes = []
        if page.count == 0:
            notes.append("No dataset matches. Use fewer or more general words.")
        elif offset >= page.count:
            notes.append(f"offset is past the last match. There are {page.count:,}.")
        elif end < page.count:
            notes.append(
                f"{shown} of {page.count:,} matches shown. For more, call again with "
                f"offset {end}, or use more specific words."
            )
        return DatasetSearch(
            total=page.count,
            datasets=matches[:shown],
            next_offset=end if matches and end < page.count else None,
            notes=notes,
            source=source,
        )

    return largest_that_fits(build, len(matches), min(1, len(matches)))[0]


async def get_dataset(client: CkanClient, dataset_id: Any, offset: Any = 0) -> DatasetDetail:
    """Describe one dataset and list its tables, from the one at `offset`."""
    dataset_id = arguments.dataset_id(dataset_id)
    offset = arguments.offset(offset)
    try:
        answer = await client.dataset(dataset_id)
    except NotAtPortalError:
        raise UnknownDatasetError from None
    dataset = answer.value
    tables = _tables_of(dataset)
    description = short_text(dataset.notes, DESCRIPTION_CHARACTERS)
    is_cut = description != one_line(dataset.notes)
    publisher = dataset.organization.title if dataset.organization else None
    source = dataset_source(client.settings, dataset, answer.retrieved_at)

    def build(shown: int) -> DatasetDetail:
        end = offset + shown
        notes = []
        if is_cut:
            notes.append("The description was cut. The page in source has all of it.")
        if not tables:
            notes.append(
                "None of this dataset's files can be queried here. Its page has them for download."
            )
        elif offset >= len(tables):
            notes.append(f"offset is past the last table. There are {len(tables)}.")
        elif end < len(tables):
            notes.append(
                f"{shown} of {len(tables)} tables listed. For more, call again with offset {end}."
            )
        return DatasetDetail(
            dataset_id=source.dataset_id or dataset_id,
            title=short_text(dataset.title, TITLE_CHARACTERS),
            description=description,
            publisher=_detail(publisher),
            owner_division=_detail(dataset.owner_division),
            owner_section=_detail(dataset.owner_section),
            owner_unit=_detail(dataset.owner_unit),
            refresh_rate=_detail(dataset.refresh_rate),
            last_refreshed=_detail(dataset.last_refreshed),
            is_retired=dataset.is_retired,
            tables=tables[offset:end],
            next_offset=end if offset < len(tables) and end < len(tables) else None,
            other_files=len(dataset.resources) - len(tables),
            notes=notes,
            source=source,
        )

    remaining = max(0, len(tables) - offset)
    return largest_that_fits(build, remaining, min(1, remaining))[0]
