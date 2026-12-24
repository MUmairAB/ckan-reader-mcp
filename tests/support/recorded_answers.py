"""The recorded portal's trimmed answers, and the frozen portal to compare them with."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from mcp.server import MCPServer

from ckan_reader_mcp.config import TORONTO
from ckan_reader_mcp.server import build_server
from ckan_reader_mcp.upstream.ckan import CkanClient
from ckan_reader_mcp.upstream.frozen import FrozenPortal
from ckan_reader_mcp.upstream.snapshot import Snapshot

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "toronto"
SNAPSHOT_DIRECTORY = PROJECT_ROOT / "eval" / "snapshot" / "toronto"


@dataclass(frozen=True)
class RecordedAnswer:
    """One probe request and what is kept of the recorded portal's answer to it."""

    name: str
    action: str
    params: Mapping[str, str]
    kept: Mapping[str, Any]


@cache
def recorded_answers() -> dict[str, RecordedAnswer]:
    """Return every recorded answer by the name of its probe."""
    probes = json.loads((FIXTURES / "probes.json").read_bytes())
    lines = (FIXTURES / "answers.jsonl").read_bytes().splitlines()[1:]
    answers = [json.loads(line) for line in lines]
    assert [probe["name"] for probe in probes] == [answer["name"] for answer in answers]
    return {
        probe["name"]: RecordedAnswer(probe["name"], probe["action"], probe["params"], answer)
        for probe, answer in zip(probes, answers, strict=True)
    }


@cache
def toronto_snapshot() -> Snapshot:
    """Return the committed snapshot, read once for the whole test run."""
    return Snapshot(SNAPSHOT_DIRECTORY)


@cache
def toronto_portal() -> FrozenPortal:
    """Return the frozen portal over the committed snapshot."""
    return FrozenPortal(toronto_snapshot())


def toronto_server() -> MCPServer:
    """Return the real server over the recorded portal, as `--snapshot` starts it."""
    return build_server({TORONTO.key: CkanClient(TORONTO, toronto_portal())})
