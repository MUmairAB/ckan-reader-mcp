"""The committed Toronto snapshot keeps the promises its notice makes."""

import gzip
from pathlib import Path

import pytest

from ckan_reader_mcp.upstream.snapshot import CATALOGUE_FILE, TABLES_DIRECTORY, Snapshot
from eval.harness.build_snapshot import (
    DEFAULT_BYTE_CAP,
    DEFAULT_ROW_CAP,
    LICENCE,
    NOTICE_FILE,
    notice,
    table_content,
)
from eval.harness.polite_client import TORONTO_API_BASE
from eval.harness.screening import (
    CONTACT_FIELDS,
    EMAIL_ADDRESS,
    PRIVATE_RECORD_DATASETS,
    WITHHELD_COLUMNS,
    holds_email_address,
    personal_column,
)

SNAPSHOT_DIRECTORY = Path(__file__).resolve().parents[2] / "eval" / "snapshot" / "toronto"


@pytest.fixture(scope="module")
def snapshot() -> Snapshot:
    return Snapshot(SNAPSHOT_DIRECTORY)


def test_it_says_where_it_came_from_and_under_which_licence(snapshot: Snapshot) -> None:
    manifest = snapshot.manifest

    assert manifest.api_base == TORONTO_API_BASE
    assert manifest.licence == LICENCE
    assert manifest.recorded_from <= manifest.recorded_to
    assert (manifest.table_row_cap, manifest.table_byte_cap) == (DEFAULT_ROW_CAP, DEFAULT_BYTE_CAP)


def test_the_notice_is_the_one_the_manifest_generates(snapshot: Snapshot) -> None:
    text = (SNAPSHOT_DIRECTORY / NOTICE_FILE).read_bytes().decode()

    assert text == notice(snapshot.manifest)
    assert LICENCE.attribution in text


def test_every_dataset_carries_the_open_licence(snapshot: Snapshot) -> None:
    assert len(snapshot.datasets) == snapshot.manifest.datasets > 0
    assert {dataset["license_id"] for dataset in snapshot.datasets} == {LICENCE.id}
    names = [dataset["name"] for dataset in snapshot.datasets]
    assert names == sorted(set(names))


def test_no_contact_field_or_email_address_is_in_the_catalogue(snapshot: Snapshot) -> None:
    for dataset in snapshot.datasets:
        assert not set(dataset) & set(CONTACT_FIELDS)
    catalogue = gzip.decompress((SNAPSHOT_DIRECTORY / CATALOGUE_FILE).read_bytes()).decode()
    assert EMAIL_ADDRESS.search(catalogue) is None


def test_every_table_is_whole_within_the_limits_and_passes_the_screens(
    snapshot: Snapshot,
) -> None:
    manifest = snapshot.manifest
    assert manifest.tables

    for resource_id, kept in manifest.tables.items():
        table = snapshot.table(resource_id)
        assert table is not None
        assert len(table.records) == kept.rows <= manifest.table_row_cap
        assert len(table_content(table)) <= manifest.table_byte_cap
        assert personal_column(table.fields) is None
        assert not holds_email_address(table.records)
        assert kept.dataset not in PRIVATE_RECORD_DATASETS
        row_ids = [record[0] for record in table.records]
        assert table.fields[0]["id"] == "_id"
        assert len(set(row_ids)) == len(row_ids)


def test_table_files_and_manifest_entries_match_one_to_one(snapshot: Snapshot) -> None:
    files = {
        path.name.removesuffix(".json.gz")
        for path in (SNAPSHOT_DIRECTORY / TABLES_DIRECTORY).iterdir()
    }

    assert files == set(snapshot.manifest.tables)
    assert not set(snapshot.manifest.tables) & set(snapshot.manifest.tables_left_out)


def test_a_resource_is_queryable_exactly_when_its_table_is_kept(snapshot: Snapshot) -> None:
    queryable = {
        resource["id"]: dataset["name"]
        for dataset in snapshot.datasets
        for resource in dataset["resources"]
        if resource["datastore_active"]
    }

    assert queryable == {
        resource_id: kept.dataset for resource_id, kept in snapshot.manifest.tables.items()
    }


def test_every_table_left_out_names_its_dataset_and_a_reason(snapshot: Snapshot) -> None:
    names = {dataset["name"] for dataset in snapshot.datasets}

    for omitted in snapshot.manifest.tables_left_out.values():
        assert omitted.dataset in names
        assert omitted.reason


def test_the_reviewed_list_of_private_record_datasets_names_real_datasets(
    snapshot: Snapshot,
) -> None:
    names = {dataset["name"] for dataset in snapshot.datasets}

    assert names >= PRIVATE_RECORD_DATASETS


def test_withheld_columns_are_gone_and_named_in_the_notice(snapshot: Snapshot) -> None:
    notice = (SNAPSHOT_DIRECTORY / NOTICE_FILE).read_text(encoding="utf-8")
    published = {
        kept.dataset: {field["id"] for field in table.fields}
        for resource_id, kept in snapshot.manifest.tables.items()
        if kept.dataset in WITHHELD_COLUMNS and (table := snapshot.table(resource_id))
    }

    assert set(published) == set(WITHHELD_COLUMNS)
    for dataset, columns in WITHHELD_COLUMNS.items():
        assert not published[dataset] & set(columns)
        assert f"{dataset}: {', '.join(columns)}" in notice
