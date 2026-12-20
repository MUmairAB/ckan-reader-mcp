"""Read a recorded copy of a portal from a directory.

A snapshot holds a manifest, every dataset record, and the complete rows of
each table small enough to keep. Its files are checked against the hashes in
the manifest when they are read, so a damaged or edited snapshot is refused
instead of answering with wrong figures.
"""

import gzip
import hashlib
import json
import zlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

FORMAT_VERSION = 1
MANIFEST_FILE = "manifest.json"
CATALOGUE_FILE = "catalogue.jsonl.gz"
TABLES_DIRECTORY = "tables"
# The portal's own ID form. A table's ID is also its file name.
RESOURCE_ID_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"

ResourceId = Annotated[str, Field(pattern=RESOURCE_ID_PATTERN)]


class SnapshotError(Exception):
    """The snapshot is missing, damaged or in a format this version does not read."""


class Licence(BaseModel):
    """The licence the recorded data is offered under, and how to credit it."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    url: str
    attribution: str


class KeptTable(BaseModel):
    """A table whose rows are all in the snapshot."""

    model_config = ConfigDict(extra="forbid")

    dataset: str
    rows: int
    columns: int
    sha256: str


class OmittedTable(BaseModel):
    """A table the portal can query but the snapshot does not hold, and why."""

    model_config = ConfigDict(extra="forbid")

    dataset: str
    reason: str


class Manifest(BaseModel):
    """What a snapshot contains, where it came from and how it differs from the portal."""

    model_config = ConfigDict(extra="forbid")

    format: int
    portal: str
    api_base: str
    ckan_version: str
    recorded_from: datetime
    recorded_to: datetime
    licence: Licence
    table_row_cap: int
    table_byte_cap: int
    changes: list[str]
    datasets: int
    catalogue_sha256: str
    tables: dict[ResourceId, KeptTable]
    tables_left_out: dict[ResourceId, OmittedTable]


@dataclass(frozen=True)
class RecordedTable:
    """One table: its columns as the portal described them and every row, in column order."""

    fields: list[dict[str, Any]]
    records: list[list[Any]]


def encode_json(value: Any) -> bytes:
    """Encode a value the one way snapshot files and their hashes use."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def sha256_hex(content: bytes) -> str:
    """Return the SHA-256 of `content` as lowercase hexadecimal."""
    return hashlib.sha256(content).hexdigest()


class Snapshot:
    """A recorded portal: the manifest and datasets now, each table when first asked for."""

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self.manifest = _read_manifest(directory / MANIFEST_FILE)
        catalogue = self._read_checked(CATALOGUE_FILE, self.manifest.catalogue_sha256)
        self.datasets: list[dict[str, Any]] = [
            json.loads(line) for line in catalogue.splitlines() if line
        ]
        if len(self.datasets) != self.manifest.datasets:
            raise SnapshotError(
                f"{CATALOGUE_FILE} holds {len(self.datasets)} datasets, "
                f"the manifest says {self.manifest.datasets}"
            )
        self._tables: dict[str, RecordedTable] = {}

    def table(self, resource_id: str) -> RecordedTable | None:
        """Return a table's columns and rows, or None if the snapshot does not hold it.

        The ID is looked up in the manifest before it is used as a file name,
        so no caller-supplied text ever reaches the file system.
        """
        kept = self.manifest.tables.get(resource_id)
        if kept is None:
            return None
        if resource_id not in self._tables:
            content = json.loads(
                self._read_checked(f"{TABLES_DIRECTORY}/{resource_id}.json.gz", kept.sha256)
            )
            table = RecordedTable(fields=content["fields"], records=content["records"])
            if len(table.records) != kept.rows or len(table.fields) != kept.columns:
                raise SnapshotError(f"table {resource_id} does not match its manifest entry")
            self._tables[resource_id] = table
        return self._tables[resource_id]

    def _read_checked(self, name: str, expected_sha256: str) -> bytes:
        """Return a file's uncompressed content after checking its hash."""
        try:
            content = gzip.decompress((self._directory / name).read_bytes())
        except (OSError, EOFError, zlib.error) as error:
            raise SnapshotError(f"cannot read {name} from the snapshot") from error
        if sha256_hex(content) != expected_sha256:
            raise SnapshotError(f"{name} does not match the hash in the manifest")
        return content


def _read_manifest(path: Path) -> Manifest:
    try:
        manifest = Manifest.model_validate_json(path.read_bytes())
    except OSError as error:
        raise SnapshotError(f"no snapshot found: {path.name} is missing") from error
    except ValidationError as error:
        raise SnapshotError(f"{path.name} is not a snapshot manifest") from error
    if manifest.format != FORMAT_VERSION:
        raise SnapshotError(
            f"snapshot format {manifest.format} is not supported; "
            f"this version reads format {FORMAT_VERSION}"
        )
    return manifest
