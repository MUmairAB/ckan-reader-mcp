"""The committed list of probe requests can be recorded and replayed as it stands."""

import json
from pathlib import Path
from typing import Any

import pytest

from ckan_reader_mcp.upstream.snapshot import Snapshot
from eval.harness.polite_client import ACTION_NAME
from eval.harness.record import PROBE_NAME, RESOURCE_ID

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PROBES_FILE = PROJECT_ROOT / "tests" / "fixtures" / "toronto" / "probes.json"
SNAPSHOT_DIRECTORY = PROJECT_ROOT / "eval" / "snapshot" / "toronto"

# Probes that ask for something the portal does not have use these on purpose.
UNKNOWN_TABLE = "00000000-0000-0000-0000-000000000000"
UNKNOWN_DATASET = "no-such-dataset-anywhere"
TABLE_ACTIONS = ("datastore_search", "datastore_info", "resource_show")


@pytest.fixture(scope="module")
def probes() -> list[dict[str, Any]]:
    return json.loads(PROBES_FILE.read_bytes())


@pytest.fixture(scope="module")
def snapshot() -> Snapshot:
    return Snapshot(SNAPSHOT_DIRECTORY)


def test_every_probe_is_a_named_request_the_recorder_accepts(
    probes: list[dict[str, Any]],
) -> None:
    assert probes
    for probe in probes:
        assert set(probe) == {"name", "action", "params"}
        assert PROBE_NAME.fullmatch(probe["name"])
        assert ACTION_NAME.fullmatch(probe["action"])
        for key, value in probe["params"].items():
            assert isinstance(key, str)
            assert isinstance(value, str)


def test_probe_names_are_unique_because_each_names_a_file(
    probes: list[dict[str, Any]],
) -> None:
    names = [probe["name"] for probe in probes]

    assert len(names) == len(set(names))


def test_the_tables_the_probes_read_are_in_the_snapshot(
    probes: list[dict[str, Any]], snapshot: Snapshot
) -> None:
    table_ids = set()
    for probe in probes:
        if probe["action"] in TABLE_ACTIONS:
            params = probe["params"]
            table_id = params.get("resource_id", params.get("id", ""))
            if RESOURCE_ID.fullmatch(table_id) and table_id != UNKNOWN_TABLE:
                table_ids.add(table_id)

    assert table_ids
    assert table_ids <= set(snapshot.manifest.tables)
    assert UNKNOWN_TABLE not in snapshot.manifest.tables


def test_the_dataset_the_probes_show_is_in_the_snapshot(
    probes: list[dict[str, Any]], snapshot: Snapshot
) -> None:
    shown = {
        probe["params"]["id"]
        for probe in probes
        if probe["action"] == "package_show" and "id" in probe["params"]
    }
    # A dataset is shown by its name or by its ID.
    known = {dataset[key] for dataset in snapshot.datasets for key in ("name", "id")}

    assert shown - {UNKNOWN_DATASET}
    assert shown - {UNKNOWN_DATASET} <= known
    assert UNKNOWN_DATASET in shown
    assert UNKNOWN_DATASET not in known
