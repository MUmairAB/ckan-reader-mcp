"""A snapshot is read as recorded, and refused when it is damaged."""

import gzip
import json
from pathlib import Path

import pytest

from ckan_reader_mcp.upstream.snapshot import (
    CATALOGUE_FILE,
    MANIFEST_FILE,
    TABLES_DIRECTORY,
    Snapshot,
    SnapshotError,
)
from tests.support.snapshots import PLACES_TABLE, write_small_snapshot


@pytest.fixture
def directory(tmp_path: Path) -> Path:
    write_small_snapshot(tmp_path)
    return tmp_path


def rewrite_manifest(directory: Path, **changes: object) -> None:
    path = directory / MANIFEST_FILE
    path.write_text(json.dumps(json.loads(path.read_bytes()) | changes), encoding="utf-8")


def test_datasets_and_tables_are_read_back(directory: Path) -> None:
    snapshot = Snapshot(directory)

    assert [dataset["name"] for dataset in snapshot.datasets] == ["places", "reports"]
    table = snapshot.table(PLACES_TABLE)
    assert table is not None
    assert [field["id"] for field in table.fields] == ["_id", "NAME", "VISITS"]
    assert table.records[0] == [1, "Riverdale Park", 120]
    assert snapshot.table(PLACES_TABLE) is table


@pytest.mark.parametrize(
    "resource_id",
    ["99999999-9999-4999-8999-999999999999", "", "../manifest", f"{PLACES_TABLE}/../x"],
)
def test_a_table_that_is_not_in_the_manifest_is_not_looked_for(
    directory: Path, resource_id: str
) -> None:
    assert Snapshot(directory).table(resource_id) is None


def test_a_missing_snapshot_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SnapshotError, match=r"manifest\.json is missing"):
        Snapshot(tmp_path)


def test_a_manifest_of_another_shape_is_refused(directory: Path) -> None:
    (directory / MANIFEST_FILE).write_text('{"format": 1}', encoding="utf-8")

    with pytest.raises(SnapshotError, match="not a snapshot manifest"):
        Snapshot(directory)


def test_an_unknown_format_is_refused(directory: Path) -> None:
    rewrite_manifest(directory, format=2)

    with pytest.raises(SnapshotError, match="format 2 is not supported"):
        Snapshot(directory)


def test_a_table_id_that_could_be_a_path_is_refused(directory: Path) -> None:
    manifest = json.loads((directory / MANIFEST_FILE).read_bytes())
    manifest["tables"]["../../outside"] = manifest["tables"][PLACES_TABLE]
    (directory / MANIFEST_FILE).write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(SnapshotError, match="not a snapshot manifest"):
        Snapshot(directory)


def test_an_edited_catalogue_is_refused(directory: Path) -> None:
    path = directory / CATALOGUE_FILE
    path.write_bytes(
        gzip.compress(gzip.decompress(path.read_bytes()).replace(b"places", b"spaces"))
    )

    with pytest.raises(SnapshotError, match="does not match the hash"):
        Snapshot(directory)


def test_an_edited_table_is_refused_when_it_is_asked_for(directory: Path) -> None:
    path = directory / TABLES_DIRECTORY / f"{PLACES_TABLE}.json.gz"
    path.write_bytes(gzip.compress(gzip.decompress(path.read_bytes()).replace(b"120", b"121")))
    snapshot = Snapshot(directory)

    with pytest.raises(SnapshotError, match="does not match the hash"):
        snapshot.table(PLACES_TABLE)


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        (b"", "does not match the hash"),
        (b"not gzip at all", "cannot read"),
        (b"\x1f\x8b\x08\x00truncated", "cannot read"),
    ],
)
def test_a_damaged_file_is_refused(directory: Path, damage: bytes, message: str) -> None:
    (directory / TABLES_DIRECTORY / f"{PLACES_TABLE}.json.gz").write_bytes(damage)

    with pytest.raises(SnapshotError, match=message):
        Snapshot(directory).table(PLACES_TABLE)


def test_a_missing_table_file_is_refused(directory: Path) -> None:
    (directory / TABLES_DIRECTORY / f"{PLACES_TABLE}.json.gz").unlink()

    with pytest.raises(SnapshotError, match="cannot read"):
        Snapshot(directory).table(PLACES_TABLE)


def test_a_dataset_count_that_disagrees_with_the_manifest_is_refused(directory: Path) -> None:
    rewrite_manifest(directory, datasets=3)

    with pytest.raises(SnapshotError, match="holds 2 datasets, the manifest says 3"):
        Snapshot(directory)


def test_a_row_count_that_disagrees_with_the_manifest_is_refused(directory: Path) -> None:
    manifest = json.loads((directory / MANIFEST_FILE).read_bytes())
    manifest["tables"][PLACES_TABLE]["rows"] += 1
    (directory / MANIFEST_FILE).write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(SnapshotError, match="does not match its manifest entry"):
        Snapshot(directory).table(PLACES_TABLE)
