"""Portals for tests of what is built on them: one that says what it is told, and small copies."""

import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ckan_reader_mcp.config import TORONTO
from ckan_reader_mcp.upstream.ckan import CkanClient
from ckan_reader_mcp.upstream.frozen import FrozenPortal
from ckan_reader_mcp.upstream.portal import PortalReply
from ckan_reader_mcp.upstream.snapshot import RecordedTable, Snapshot
from eval.harness.build_snapshot import write_snapshot
from tests.support.snapshots import PROVENANCE, dataset

TABLE = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
RETRIEVED = datetime(2026, 12, 20, 15, 0, tzinfo=UTC)

type Said = Callable[[Mapping[str, str]], PortalReply]


def said(result: Any, status: int = 200) -> PortalReply:
    """Wrap a result as a portal does."""
    body = json.dumps({"help": "", "success": True, "result": result}).encode()
    return PortalReply(status, "application/json", body, RETRIEVED)


class SayingPortal:
    """Gives each action the reply it was made with and keeps what it was asked."""

    def __init__(self, **replies: PortalReply | Said) -> None:
        self.asked: list[tuple[str, dict[str, str]]] = []
        self._replies = replies

    async def get(self, action: str, params: Mapping[str, str]) -> PortalReply:
        self.asked.append((action, dict(params)))
        reply = self._replies[action]
        return reply if isinstance(reply, PortalReply) else reply(params)


def small_client(
    directory: Path,
    columns: Mapping[str, str],
    rows: list[list[Any]],
    *,
    remarks: Mapping[str, str] | None = None,
    table_name: str = "Table",
    **record: Any,
) -> CkanClient:
    """Return a client for a frozen portal with one dataset, `things`, that has one table.

    `columns` maps names to database types. Rows are given without row numbers.
    """
    fields: list[dict[str, Any]] = [{"id": "_id", "type": "int"}]
    for name, kind in columns.items():
        remark = (remarks or {}).get(name)
        fields.append({"id": name, "type": kind} | ({"info": {"notes": remark}} if remark else {}))
    numbered = [[number, *row] for number, row in enumerate(rows, start=1)]
    resource = {
        "id": TABLE,
        "name": table_name,
        "format": "CSV",
        "datastore_active": True,
        "package_id": "id-of-things",
    }
    datasets = [dataset("things", [resource], **record)]
    tables = {TABLE: ("things", RecordedTable(fields=fields, records=numbered))}
    write_snapshot(directory, datasets, tables, {}, PROVENANCE)
    return CkanClient(TORONTO, FrozenPortal(Snapshot(directory)))
