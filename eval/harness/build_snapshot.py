"""Build the frozen snapshot from a recording made by `eval.harness.record`.

Usage: python -m eval.harness.build_snapshot --work DIRECTORY --out DIRECTORY

Reads only the recording; sends nothing. The snapshot is what the repository
publishes, so this step applies everything the notice promises: datasets
under the open licence only, contact fields removed, e-mail addresses masked
in catalogue text, and each table kept whole or left out with a stated reason.
"""

import argparse
import gzip
import json
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ckan_reader_mcp.upstream.snapshot import (
    CATALOGUE_FILE,
    FORMAT_VERSION,
    MANIFEST_FILE,
    TABLES_DIRECTORY,
    KeptTable,
    Licence,
    Manifest,
    OmittedTable,
    RecordedTable,
    encode_json,
    sha256_hex,
)
from eval.harness.polite_client import TORONTO_API_BASE
from eval.harness.record import (
    COMPLETE_FILE,
    FAILED_FILE,
    OPEN_LICENCE_ID,
    REQUEST_LOG_FILE,
    STATUS_FILE,
    Table,
    queryable_tables,
    read_catalogue,
    sample_path,
    saved_result,
)
from eval.harness.screening import (
    CONTACT_FIELDS,
    EMAIL_PLACEHOLDER,
    PRIVATE_RECORD_DATASETS,
    WITHHELD_COLUMNS,
    holds_email_address,
    mask_email_addresses,
    personal_column,
    published_fields,
)

PORTAL_NAME = "City of Toronto Open Data"
# The licence's name is spelled with an en dash (U+2013), written as an escape here.
LICENCE_NAME = "Open Government Licence \u2013 Toronto"
LICENCE = Licence(
    id=OPEN_LICENCE_ID,
    name=LICENCE_NAME,
    url="https://open.toronto.ca/open-data-licence/",
    attribution=f"Contains information licensed under the {LICENCE_NAME}.",
)
NOTICE_FILE = "NOTICE.md"
# The requests that read the catalogue and whole tables, by their parameters. No probe has these.
PAGE_REQUESTS = frozenset(
    {
        ("package_search", frozenset({"rows", "sort", "start"})),
        ("datastore_search", frozenset({"limit", "offset", "resource_id", "sort"})),
    }
)
DEFAULT_ROW_CAP = 5000
DEFAULT_BYTE_CAP = 500_000


class BuildError(Exception):
    """The recording cannot be turned into a snapshot as asked."""


def clean_dataset(dataset: dict[str, Any], kept_tables: set[str]) -> dict[str, Any]:
    """Return a dataset record fit to publish.

    Contact fields go, e-mail addresses in the remaining text are masked, and
    a resource is marked queryable only if the snapshot holds its table.
    """
    cleaned = mask_email_addresses(
        {key: value for key, value in dataset.items() if key not in CONTACT_FIELDS}
    )
    for resource in cleaned.get("resources", []):
        resource["datastore_active"] = resource.get("id") in kept_tables
    return cleaned


def read_recorded_rows(directory: Path, resource_id: str) -> RecordedTable:
    """Return a table from the pages of a recording that read it whole."""
    complete = json.loads((directory / COMPLETE_FILE).read_bytes())
    fields: list[dict[str, Any]] = []
    records: list[list[Any]] = []
    for page in complete["pages"]:
        result = saved_result(directory / page)
        fields = result["fields"]
        names = [field["id"] for field in fields]
        for record in result["records"]:
            if list(record) != names:
                raise BuildError(f"table {resource_id}: a row does not match its columns")
            records.append(list(record.values()))
    return RecordedTable(fields=fields, records=records)


def decide_table(work: Path, table: Table, *, row_cap: int, byte_cap: int) -> RecordedTable | str:
    """Return a table if it is to be kept, or the reason it is not."""
    over_rows = f"it has more than {row_cap} rows"
    over_bytes = f"it is larger than {byte_cap} bytes"
    if not sample_path(work, table).exists():
        return "the portal did not serve it when the snapshot was recorded"
    if table.dataset_name in PRIVATE_RECORD_DATASETS:
        return "its rows are records about individual people, households or homes"
    sample = saved_result(sample_path(work, table))
    directory = work / "rows" / table.resource_id
    if (directory / FAILED_FILE).exists():
        return "it could not be read as a whole when the snapshot was recorded"
    if not (directory / COMPLETE_FILE).exists():
        return personal_column_reason(published_fields(table.dataset_name, sample["fields"])) or (
            over_rows if sample["total"] > row_cap else over_bytes
        )
    recorded = without_withheld_columns(
        table.dataset_name, read_recorded_rows(directory, table.resource_id)
    )
    if len(recorded.records) > row_cap:
        return over_rows
    if len(table_content(recorded)) > byte_cap:
        return over_bytes
    if holds_email_address(recorded.records):
        return "its rows contain e-mail addresses"
    return personal_column_reason(recorded.fields) or recorded


def without_withheld_columns(dataset: str, table: RecordedTable) -> RecordedTable:
    """Return a table without the columns that are not published."""
    fields = published_fields(dataset, table.fields)
    kept = [place for place, field in enumerate(table.fields) if field in fields]
    return RecordedTable(
        fields=fields, records=[[record[place] for place in kept] for record in table.records]
    )


def personal_column_reason(fields: list[dict[str, Any]]) -> str:
    """Return why a table's columns rule it out, or an empty string if they do not."""
    column = personal_column(fields)
    if column is None:
        return ""
    return f"its column {column!r} suggests contact details or a named person"


def table_content(table: RecordedTable) -> bytes:
    """Return a table as the bytes its snapshot file holds before compression."""
    return encode_json({"fields": table.fields, "records": table.records})


def write_gzip(path: Path, content: bytes) -> None:
    """Write `content` compressed, with nothing in the file that varies between runs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with (
        path.open("wb") as file,
        gzip.GzipFile(filename="", mode="wb", compresslevel=9, fileobj=file, mtime=0) as compressed,
    ):
        compressed.write(content)


def recording_window(work: Path) -> tuple[datetime, datetime]:
    """Return when the first and the last page of the catalogue and the tables were read.

    The log also holds probes, which may be sent days later and are not in the snapshot.
    """
    lines = (work / REQUEST_LOG_FILE).read_text(encoding="utf-8").splitlines()
    requests = [json.loads(line) for line in lines]
    times = [
        datetime.fromisoformat(request["at"])
        for request in requests
        if (request["action"], frozenset(request["params"])) in PAGE_REQUESTS
    ]
    return min(times), max(times)


def changes(row_cap: int, byte_cap: int) -> list[str]:
    """List every way the snapshot differs from what the portal served."""
    withheld = "; ".join(
        f"{dataset}: {', '.join(columns)}" for dataset, columns in WITHHELD_COLUMNS.items()
    )
    return [
        f"Only datasets whose licence is {LICENCE.id} are included.",
        f"The fields {', '.join(CONTACT_FIELDS)} are removed from every dataset record.",
        f"E-mail addresses in the remaining dataset text are replaced with {EMAIL_PLACEHOLDER}.",
        "A table is included with all of its rows or not at all. Left out are tables with more "
        f"than {row_cap} rows, tables larger than {byte_cap} bytes as JSON, tables with a column "
        "whose name suggests contact details or a named person, tables whose rows contain "
        "e-mail addresses, tables whose rows are records about individual people, households "
        "or homes, and tables the portal could not serve.",
        "Columns that name people, or that would show which single homes are subsidized, are "
        f"left out of three tables ({withheld}).",
        "A resource is marked datastore_active only if its table is included.",
    ]


def notice(manifest: Manifest) -> str:
    """Return the licence notice that travels with the snapshot."""
    listed = "\n".join(f"- {change}" for change in manifest.changes)
    return f"""# Notice for the recorded portal data

The files in this directory are a copy of part of the {manifest.portal} catalogue. They were recorded from the portal's public CKAN API at <{manifest.api_base}> between {manifest.recorded_from:%Y-%m-%d %H:%M} and {manifest.recorded_to:%Y-%m-%d %H:%M} UTC.

{manifest.licence.attribution}

Licence: {manifest.licence.name}, <{manifest.licence.url}>.

The licence of this repository's code does not apply to these files. The City of Toronto has not reviewed or endorsed this project. The copy is frozen and will fall out of date; for current data, use the portal itself.

## What was changed

{listed}

The copy holds {manifest.datasets} dataset records and {len(manifest.tables)} tables; {len(manifest.tables_left_out)} tables were left out. `{MANIFEST_FILE}` lists every table, with the reason for each one left out.

## What was kept

The tables were screened by the names of their columns, by what their dataset is about and for e-mail addresses, not cell by cell. A name can still stand in a cell: in `chemical-tracking-chemtrac` some workplaces carry what reads as a person's name, as the City publishes them. Statistics are kept as published, including counts of a single death.
"""  # noqa: E501


@dataclass(frozen=True)
class Provenance:
    """Where and when a recording was made, and the limits its tables were held to."""

    ckan_version: str
    recorded_from: datetime
    recorded_to: datetime
    row_cap: int
    byte_cap: int


def build_snapshot(work: Path, out: Path, *, row_cap: int, byte_cap: int) -> Manifest:
    """Turn a recording into a snapshot directory and return its manifest."""
    datasets = [
        dataset for dataset in read_catalogue(work) if dataset.get("license_id") == OPEN_LICENCE_ID
    ]
    kept: dict[str, tuple[str, RecordedTable]] = {}
    left_out: dict[str, OmittedTable] = {}
    for table in queryable_tables(datasets):
        decision = decide_table(work, table, row_cap=row_cap, byte_cap=byte_cap)
        if isinstance(decision, str):
            left_out[table.resource_id] = OmittedTable(dataset=table.dataset_name, reason=decision)
        else:
            kept[table.resource_id] = (table.dataset_name, decision)
    recorded_from, recorded_to = recording_window(work)
    provenance = Provenance(
        ckan_version=saved_result(work / STATUS_FILE)["ckan_version"],
        recorded_from=recorded_from,
        recorded_to=recorded_to,
        row_cap=row_cap,
        byte_cap=byte_cap,
    )
    return write_snapshot(out, datasets, kept, left_out, provenance)


def write_snapshot(
    out: Path,
    datasets: list[dict[str, Any]],
    tables: dict[str, tuple[str, RecordedTable]],
    left_out: dict[str, OmittedTable],
    provenance: Provenance,
) -> Manifest:
    """Write a snapshot directory from dataset records and whole tables.

    `tables` maps a resource ID to the name of its dataset and its rows.
    """
    if out.exists() and any(out.iterdir()):
        raise BuildError(f"{out} is not empty; build into a new or empty directory")
    kept: dict[str, KeptTable] = {}
    for resource_id, (dataset_name, table) in tables.items():
        content = table_content(table)
        write_gzip(out / TABLES_DIRECTORY / f"{resource_id}.json.gz", content)
        kept[resource_id] = KeptTable(
            dataset=dataset_name,
            rows=len(table.records),
            columns=len(table.fields),
            sha256=sha256_hex(content),
        )
    catalogue = b"".join(
        encode_json(clean_dataset(dataset, set(kept))) + b"\n" for dataset in datasets
    )
    write_gzip(out / CATALOGUE_FILE, catalogue)
    manifest = Manifest(
        format=FORMAT_VERSION,
        portal=PORTAL_NAME,
        api_base=TORONTO_API_BASE,
        ckan_version=provenance.ckan_version,
        recorded_from=provenance.recorded_from,
        recorded_to=provenance.recorded_to,
        licence=LICENCE,
        table_row_cap=provenance.row_cap,
        table_byte_cap=provenance.byte_cap,
        changes=changes(provenance.row_cap, provenance.byte_cap),
        datasets=len(datasets),
        catalogue_sha256=sha256_hex(catalogue),
        tables=kept,
        tables_left_out=left_out,
    )
    # Written as bytes so the files are the same on every system.
    (out / MANIFEST_FILE).write_bytes(f"{manifest.model_dump_json(indent=1)}\n".encode())
    (out / NOTICE_FILE).write_bytes(notice(manifest).encode())
    return manifest


def build_parser() -> argparse.ArgumentParser:
    """Describe the command line."""
    parser = argparse.ArgumentParser(
        prog="python -m eval.harness.build_snapshot",
        description="Build the frozen snapshot from a recording, without any request.",
    )
    parser.add_argument("--work", type=Path, required=True, help="the recording to read")
    parser.add_argument("--out", type=Path, required=True, help="new or empty directory to write")
    parser.add_argument("--row-cap", type=int, default=DEFAULT_ROW_CAP)
    parser.add_argument("--byte-cap", type=int, default=DEFAULT_BYTE_CAP)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Build the snapshot and say what went into it."""
    arguments = build_parser().parse_args(argv)
    try:
        manifest = build_snapshot(
            arguments.work, arguments.out, row_cap=arguments.row_cap, byte_cap=arguments.byte_cap
        )
    except BuildError as error:
        print(f"build_snapshot: {error}", file=sys.stderr)
        return 1
    print(
        f"{manifest.datasets} datasets, {len(manifest.tables)} tables kept, "
        f"{len(manifest.tables_left_out)} left out"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
