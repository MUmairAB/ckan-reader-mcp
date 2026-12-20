"""Write small synthetic snapshots for tests."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ckan_reader_mcp.upstream.snapshot import Manifest, RecordedTable
from eval.harness.build_snapshot import Provenance, write_snapshot
from eval.harness.record import OPEN_LICENCE_ID

PLACES_TABLE = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
PROVENANCE = Provenance(
    ckan_version="2.11.3",
    recorded_from=datetime(2026, 12, 20, 14, 0, tzinfo=UTC),
    recorded_to=datetime(2026, 12, 20, 15, 0, tzinfo=UTC),
    row_cap=5000,
    byte_cap=1_000_000,
)


def dataset(name: str, resources: list[dict[str, Any]], **fields: Any) -> dict[str, Any]:
    """Build a dataset record the way the portal shapes one."""
    return {
        "id": f"id-of-{name}",
        "name": name,
        "title": name.replace("-", " ").title(),
        "notes": "",
        "license_id": OPEN_LICENCE_ID,
        "resources": resources,
        **fields,
    }


def write_small_snapshot(directory: Path) -> Manifest:
    """Write a snapshot of two datasets, one of which has a three-row table."""
    places = RecordedTable(
        fields=[
            {"id": "_id", "type": "int"},
            {"id": "NAME", "type": "text"},
            {"id": "VISITS", "type": "int4"},
        ],
        records=[[1, "Riverdale Park", 120], [2, "High Park", 450], [3, "Trinity Bellwoods", 300]],
    )
    datasets = [
        dataset("places", [{"id": PLACES_TABLE, "name": "Places", "datastore_active": True}]),
        dataset("reports", [{"id": "a-file", "name": "Report", "datastore_active": False}]),
    ]
    return write_snapshot(directory, datasets, {PLACES_TABLE: ("places", places)}, {}, PROVENANCE)
