"""The builder turns a recording into a snapshot that is fit to publish."""

import gzip
import json
from pathlib import Path

import pytest

from ckan_reader_mcp.upstream.snapshot import Snapshot
from eval.harness.build_snapshot import LICENCE, BuildError, build_snapshot, main
from eval.harness.polite_client import TORONTO_API_BASE
from eval.harness.record import OPEN_LICENCE_ID, REQUEST_LOG_FILE
from eval.harness.screening import CONTACT_FIELDS, EMAIL_PLACEHOLDER
from tests.harness.fake_portal import (
    BICYCLE_TABLE,
    BROKEN_TABLE,
    CKAN_VERSION,
    CONTACT_TABLE,
    FILE_RESOURCE,
    PERMIT_TABLE,
    STAFF_TABLE,
    TREE_TABLE,
    UNLICENSED_TABLE,
)

CAPS = {"row_cap": 100, "byte_cap": 100_000}


@pytest.fixture
def out(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("snapshot")


def test_a_snapshot_holds_the_licensed_datasets_and_whole_tables(
    recording: Path, out: Path
) -> None:
    manifest = build_snapshot(recording, out, **CAPS)
    snapshot = Snapshot(out)

    assert [dataset["name"] for dataset in snapshot.datasets] == [
        "bicycle-shops",
        "broken-table",
        "building-permits-green-roofs",
        "contact-list",
        "odd-identifiers",
        "staff-directory",
        "street-trees",
    ]
    assert {dataset["license_id"] for dataset in snapshot.datasets} == {OPEN_LICENCE_ID}
    assert manifest.datasets == 7
    assert sorted(manifest.tables) == [BICYCLE_TABLE, TREE_TABLE]
    assert manifest.tables[BICYCLE_TABLE].model_dump(exclude={"sha256"}) == {
        "dataset": "bicycle-shops",
        "rows": 7,
        "columns": 2,
    }
    table = snapshot.table(BICYCLE_TABLE)
    assert table is not None
    assert table.fields == [{"id": "_id", "type": "int"}, {"id": "NAME", "type": "text"}]
    assert table.records == [[number, f"Shop {number}"] for number in range(1, 8)]


def test_the_manifest_says_where_and_when_the_data_was_recorded(recording: Path, out: Path) -> None:
    manifest = build_snapshot(recording, out, **CAPS)

    assert manifest.api_base == TORONTO_API_BASE
    assert manifest.ckan_version == CKAN_VERSION
    assert manifest.licence == LICENCE
    assert manifest.recorded_from <= manifest.recorded_to
    assert manifest.recorded_from.utcoffset() is not None
    assert (manifest.table_row_cap, manifest.table_byte_cap) == (100, 100_000)


def test_every_table_left_out_has_a_reason(recording: Path, out: Path) -> None:
    manifest = build_snapshot(recording, out, **CAPS)

    assert {
        resource_id: omitted.reason for resource_id, omitted in manifest.tables_left_out.items()
    } == {
        BROKEN_TABLE: "the portal did not serve it when the snapshot was recorded",
        CONTACT_TABLE: "its rows contain e-mail addresses",
        PERMIT_TABLE: "its rows are records about individual people, households or homes",
        STAFF_TABLE: "its column 'First Name' suggests contact details or a named person",
    }
    assert UNLICENSED_TABLE not in manifest.tables_left_out
    assert not (out / "tables" / f"{CONTACT_TABLE}.json.gz").exists()


@pytest.mark.parametrize(
    ("caps", "reason"),
    [
        ({"row_cap": 6, "byte_cap": 100_000}, "it has more than 6 rows"),
        ({"row_cap": 100, "byte_cap": 150}, "it is larger than 150 bytes"),
    ],
)
def test_a_table_over_a_limit_is_left_out_whole(
    recording: Path, out: Path, caps: dict[str, int], reason: str
) -> None:
    manifest = build_snapshot(recording, out, **caps)

    assert manifest.tables_left_out[BICYCLE_TABLE].reason == reason
    assert sorted(manifest.tables) == [TREE_TABLE]
    assert Snapshot(out).table(BICYCLE_TABLE) is None


def test_a_table_the_recording_skipped_for_size_is_left_out_with_that_reason(
    recording: Path, out: Path
) -> None:
    for page in (recording / "rows" / BICYCLE_TABLE).iterdir():
        page.unlink()

    manifest = build_snapshot(recording, out, row_cap=6, byte_cap=100_000)
    assert manifest.tables_left_out[BICYCLE_TABLE].reason == "it has more than 6 rows"


def test_a_table_that_could_not_be_read_whole_is_left_out(recording: Path, out: Path) -> None:
    directory = recording / "rows" / TREE_TABLE
    (directory / "complete.json").unlink()
    (directory / "failed.json").write_text('{"reason": "changed"}', encoding="utf-8")

    manifest = build_snapshot(recording, out, **CAPS)

    assert manifest.tables_left_out[TREE_TABLE].reason == (
        "it could not be read as a whole when the snapshot was recorded"
    )


def test_contact_fields_are_removed_and_addresses_masked(recording: Path, out: Path) -> None:
    build_snapshot(recording, out, **CAPS)
    catalogue = gzip.decompress((out / "catalogue.jsonl.gz").read_bytes()).decode()

    for dataset in Snapshot(out).datasets:
        assert not set(dataset) & set(CONTACT_FIELDS)
        assert dataset["notes"] == f"Questions go to {EMAIL_PLACEHOLDER} or the counter."
    assert "@" not in catalogue
    assert "A. Person" not in catalogue


def test_a_resource_is_queryable_only_if_its_table_is_in_the_snapshot(
    recording: Path, out: Path
) -> None:
    build_snapshot(recording, out, **CAPS)

    queryable = {
        resource["id"]: resource["datastore_active"]
        for dataset in Snapshot(out).datasets
        for resource in dataset["resources"]
    }
    assert queryable == {
        BICYCLE_TABLE: True,
        FILE_RESOURCE: False,
        BROKEN_TABLE: False,
        PERMIT_TABLE: False,
        CONTACT_TABLE: False,
        "../escape": False,
        STAFF_TABLE: False,
        TREE_TABLE: True,
    }


def test_building_twice_gives_identical_files(
    recording: Path, out: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    again = tmp_path_factory.mktemp("again")
    build_snapshot(recording, out, **CAPS)
    build_snapshot(recording, again, **CAPS)

    names = sorted(path.relative_to(out).as_posix() for path in out.rglob("*") if path.is_file())
    assert names == [
        "NOTICE.md",
        "catalogue.jsonl.gz",
        "manifest.json",
        f"tables/{BICYCLE_TABLE}.json.gz",
        f"tables/{TREE_TABLE}.json.gz",
    ]
    for name in names:
        assert (out / name).read_bytes() == (again / name).read_bytes()


def test_the_notice_credits_the_source_and_lists_the_changes(recording: Path, out: Path) -> None:
    manifest = build_snapshot(recording, out, **CAPS)
    notice = (out / "NOTICE.md").read_text(encoding="utf-8")

    assert LICENCE.attribution in notice
    assert LICENCE.attribution == (
        "Contains information licensed under the Open Government Licence \u2013 Toronto."
    )
    assert LICENCE.url in notice
    assert f"{manifest.recorded_from:%Y-%m-%d}" in notice
    assert "7 dataset records and 2 tables; 4 tables were left out" in notice
    for change in manifest.changes:
        assert change in notice


def test_a_directory_with_files_in_it_is_not_built_into(recording: Path, out: Path) -> None:
    (out / "keep.txt").write_text("something else", encoding="utf-8")

    with pytest.raises(BuildError, match="not empty"):
        build_snapshot(recording, out, **CAPS)
    assert main(["--work", str(recording), "--out", str(out)]) == 1
    assert sorted(path.name for path in out.iterdir()) == ["keep.txt"]


def test_the_command_builds_and_reports(
    recording: Path, out: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--work", str(recording), "--out", str(out)]) == 0
    assert capsys.readouterr().out == "7 datasets, 2 tables kept, 4 left out\n"
    assert json.loads((out / "manifest.json").read_bytes())["format"] == 1


def test_probes_sent_later_do_not_move_the_end_of_the_recording(
    recording: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    before = build_snapshot(recording, tmp_path_factory.mktemp("before"), **CAPS)
    probe = {
        "at": "2030-01-01T00:00:00+00:00",
        "action": "datastore_search",
        "params": {"resource_id": BICYCLE_TABLE, "limit": "0"},
    }
    with (recording / REQUEST_LOG_FILE).open("a", encoding="utf-8") as log:
        log.write(json.dumps(probe) + "\n")

    after = build_snapshot(recording, tmp_path_factory.mktemp("after"), **CAPS)

    assert after.recorded_to == before.recorded_to
