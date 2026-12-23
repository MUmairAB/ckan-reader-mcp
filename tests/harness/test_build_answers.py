"""Trimming recorded answers: what is kept, what is dropped, what stops the build."""

import json
from pathlib import Path
from typing import Any

import pytest

from ckan_reader_mcp.upstream.snapshot import Snapshot
from eval.harness.build_answers import build_answers
from eval.harness.build_snapshot import BuildError
from eval.harness.record import REQUEST_LOG_FILE
from tests.support.snapshots import PLACES_TABLE, write_small_snapshot


@pytest.fixture
def snapshot(tmp_path: Path) -> Snapshot:
    write_small_snapshot(tmp_path / "snapshot")
    return Snapshot(tmp_path / "snapshot")


def record(
    work: Path, action: str, body: Any, *, status: int = 200, **params: str
) -> list[dict[str, Any]]:
    """Write one recorded answer the way the recorder does; return its probe list."""
    is_page = isinstance(body, str) and body.startswith("<")
    answer = {
        "action": action,
        "params": params,
        "status": status,
        "content_type": "text/html" if is_page else "application/json;charset=utf-8",
        "body": body if is_page else json.dumps(body),
    }
    (work / "probes").mkdir(parents=True, exist_ok=True)
    (work / "probes" / "probe.json").write_text(json.dumps(answer), encoding="utf-8")
    request = {"at": "2026-12-20T15:00:00+00:00", "action": action, "params": params}
    (work / REQUEST_LOG_FILE).write_text(json.dumps(request) + "\n", encoding="utf-8")
    return [{"name": "probe", "action": action, "params": params}]


def trimmed(work: Path, probes: list[dict[str, Any]], snapshot: Snapshot) -> dict[str, Any]:
    about, answer = [json.loads(line) for line in build_answers(work, probes, snapshot)]
    assert about["answers"] == 1
    assert about["recorded_on"] == ["2026-12-20"]
    assert about["attribution"].startswith("Contains information licensed under")
    assert answer.pop("name") == "probe"
    assert answer.pop("recorded") == "2026-12-20"
    return answer


def test_rows_are_kept_to_the_byte(tmp_path: Path, snapshot: Snapshot) -> None:
    body = {"help": "", "success": True, "result": {"records": [{"_id": 1}]}}
    probes = record(tmp_path, "datastore_search", body, resource_id=PLACES_TABLE)

    assert trimmed(tmp_path, probes, snapshot)["body"] == json.dumps(body)


def test_a_search_keeps_only_datasets_of_the_snapshot(tmp_path: Path, snapshot: Snapshot) -> None:
    known = snapshot.datasets[0]["name"]
    result = {
        "count": 7,
        "sort": "score desc",
        "facets": {},
        "search_facets": {},
        "results": [{"name": known, "notes": "x"}, {"name": "elsewhere", "notes": "y"}],
    }
    probes = record(tmp_path, "package_search", {"result": result}, q="x")

    answer = trimmed(tmp_path, probes, snapshot)

    assert answer["names"] == [known]
    assert answer["outside_snapshot"] == 1
    assert answer["count"] == 7
    assert "elsewhere" not in json.dumps(answer)


def test_a_refusal_loses_the_query_it_quotes(tmp_path: Path, snapshot: Snapshot) -> None:
    error = {
        "query": ["Invalid query"],
        "info": {"statement": ["SELECT 1"], "orig": ["bad value\nLINE 1: SELECT 1\n"]},
        "__type": "Validation Error",
    }
    probes = record(tmp_path, "datastore_search", {"error": error}, status=409)

    assert trimmed(tmp_path, probes, snapshot)["error"] == {
        "query": ["Invalid query"],
        "info": {"orig": ["bad value\n"]},
        "__type": "Validation Error",
    }


def test_a_page_is_reduced_to_its_title(tmp_path: Path, snapshot: Snapshot) -> None:
    page = "<html><title>403/404 Error</title><img src='logo.png'></html>"
    probes = record(tmp_path, "package_show", page, status=404, id="x")

    assert trimmed(tmp_path, probes, snapshot) == {
        "status": 404,
        "content_type": "text/html",
        "title": "403/404 Error",
    }


def test_a_dataset_record_loses_its_contact_fields(tmp_path: Path, snapshot: Snapshot) -> None:
    result = {"name": "x", "author": "Someone", "notes": "Ask a@example.org", "resources": []}
    probes = record(tmp_path, "package_show", {"result": result}, id="x")

    assert trimmed(tmp_path, probes, snapshot)["record"] == {
        "name": "x",
        "notes": "Ask [email address removed]",
        "resources": [],
    }


def test_an_email_address_in_the_rows_stops_the_build(tmp_path: Path, snapshot: Snapshot) -> None:
    body = {"result": {"records": [{"CONTACT": "a@example.org"}]}}
    probes = record(tmp_path, "datastore_search", body, resource_id=PLACES_TABLE)

    with pytest.raises(BuildError, match="e-mail address"):
        build_answers(tmp_path, probes, snapshot)


def test_an_answer_to_another_request_stops_the_build(tmp_path: Path, snapshot: Snapshot) -> None:
    probes = record(tmp_path, "datastore_search", {"result": {}}, limit="1")
    probes[0]["params"] = {"limit": "2"}

    with pytest.raises(BuildError, match="not the listed one"):
        build_answers(tmp_path, probes, snapshot)
