"""The recording command saves a portal's catalogue and tables, and can be resumed."""

import json
from pathlib import Path

import httpx2
import pytest

from eval.harness import record
from eval.harness.polite_client import PoliteClient, Reply
from eval.harness.record import (
    Table,
    UnexpectedReplyError,
    action_result,
    estimated_bytes,
    queryable_tables,
    read_catalogue,
    record_catalogue,
    record_probes,
    record_rows,
    record_samples,
    saved_result,
)
from tests.harness.fake_portal import (
    BICYCLE_TABLE,
    BROKEN_TABLE,
    CKAN_VERSION,
    CONTACT_TABLE,
    PERMIT_TABLE,
    STAFF_TABLE,
    TREE_TABLE,
    FakePortal,
    success,
)


@pytest.fixture
def small_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make pages small enough that the fake portal's data spans several."""
    monkeypatch.setattr(record, "CATALOGUE_PAGE_DATASETS", 2)
    monkeypatch.setattr(record, "ROW_PAGE_ROWS", 3)


def recorded_tables(work: Path) -> list[str]:
    """Return the tables whose rows the recording holds."""
    return sorted(path.name for path in (work / "rows").iterdir())


def test_the_catalogue_is_read_page_by_page_in_name_order(
    portal: FakePortal, client: PoliteClient, tmp_path: Path, small_pages: None
) -> None:
    assert record_catalogue(client, tmp_path) == 8

    assert portal.calls("package_search") == [
        {"rows": "2", "start": start, "sort": "name asc"} for start in ("0", "2", "4", "6")
    ]
    assert saved_result(tmp_path / "status.json")["ckan_version"] == CKAN_VERSION
    assert [dataset["name"] for dataset in read_catalogue(tmp_path)] == [
        "bicycle-shops",
        "broken-table",
        "building-permits-green-roofs",
        "contact-list",
        "odd-identifiers",
        "other-licence",
        "staff-directory",
        "street-trees",
    ]


def test_a_recorded_catalogue_is_not_requested_again(
    portal: FakePortal, client: PoliteClient, tmp_path: Path, small_pages: None
) -> None:
    record_catalogue(client, tmp_path)
    (tmp_path / "catalogue" / "page-000004.json").unlink()
    portal.requests.clear()

    assert record_catalogue(client, tmp_path) == 8
    assert [call["start"] for call in portal.calls("package_search")] == ["4"]
    assert portal.calls("status_show") == []


def test_a_failed_catalogue_page_stops_the_stage(tmp_path: Path) -> None:
    failing = httpx2.MockTransport(lambda _request: httpx2.Response(403))
    client = PoliteClient(httpx2.Client(transport=failing), sleep=lambda _seconds: None)

    with pytest.raises(UnexpectedReplyError, match="status_show: status 403"):
        record_catalogue(client, tmp_path)
    assert not list(tmp_path.rglob("*.json"))


def test_only_tables_of_openly_licensed_datasets_with_plain_ids_are_queryable(
    client: PoliteClient, tmp_path: Path
) -> None:
    record_catalogue(client, tmp_path)

    assert list(queryable_tables(read_catalogue(tmp_path))) == [
        Table(resource_id=BICYCLE_TABLE, dataset_name="bicycle-shops"),
        Table(resource_id=BROKEN_TABLE, dataset_name="broken-table"),
        Table(resource_id=PERMIT_TABLE, dataset_name="building-permits-green-roofs"),
        Table(resource_id=CONTACT_TABLE, dataset_name="contact-list"),
        Table(resource_id=STAFF_TABLE, dataset_name="staff-directory"),
        Table(resource_id=TREE_TABLE, dataset_name="street-trees"),
    ]


def test_samples_are_saved_and_a_table_that_fails_is_noted_once(
    portal: FakePortal, client: PoliteClient, tmp_path: Path
) -> None:
    record_catalogue(client, tmp_path)
    record_samples(client, tmp_path)

    samples = tmp_path / "samples"
    assert sorted(path.name for path in samples.iterdir()) == [
        f"{BICYCLE_TABLE}.json",
        f"{TREE_TABLE}.json",
        f"{BROKEN_TABLE}.failed.json",
        f"{CONTACT_TABLE}.json",
        f"{STAFF_TABLE}.json",
        f"{PERMIT_TABLE}.json",
    ]
    assert saved_result(samples / f"{BICYCLE_TABLE}.json")["total"] == 7
    failure = json.loads((samples / f"{BROKEN_TABLE}.failed.json").read_bytes())
    assert failure == {"reason": "datastore_search: status 404 (text/html; charset=utf-8)"}

    portal.requests.clear()
    record_samples(client, tmp_path)
    assert portal.requests == []


def test_rows_are_read_in_pages_ordered_by_row_number(
    portal: FakePortal, client: PoliteClient, tmp_path: Path, small_pages: None
) -> None:
    record_catalogue(client, tmp_path)
    record_samples(client, tmp_path)
    portal.requests.clear()

    record_rows(client, tmp_path, max_rows=100, max_bytes=10_000)

    bicycle_calls = [
        call for call in portal.calls("datastore_search") if call["resource_id"] == BICYCLE_TABLE
    ]
    assert bicycle_calls == [
        {"resource_id": BICYCLE_TABLE, "limit": "3", "offset": offset, "sort": "_id asc"}
        for offset in ("0", "3", "6")
    ]
    directory = tmp_path / "rows" / BICYCLE_TABLE
    complete = json.loads((directory / "complete.json").read_bytes())
    assert complete == {
        "total": 7,
        "pages": ["page-00000000.json", "page-00000003.json", "page-00000006.json"],
    }
    row_ids = [
        row["_id"]
        for page in complete["pages"]
        for row in saved_result(directory / page)["records"]
    ]
    assert row_ids == [1, 2, 3, 4, 5, 6, 7]


def test_a_table_that_names_people_is_not_fetched(
    portal: FakePortal, client: PoliteClient, tmp_path: Path
) -> None:
    record_catalogue(client, tmp_path)
    record_samples(client, tmp_path)
    portal.requests.clear()

    record_rows(client, tmp_path, max_rows=100, max_bytes=10_000)

    assert STAFF_TABLE not in recorded_tables(tmp_path)
    assert STAFF_TABLE not in [call["resource_id"] for call in portal.calls("datastore_search")]
    assert CONTACT_TABLE in recorded_tables(tmp_path)


def test_completed_tables_are_not_read_again(
    portal: FakePortal, client: PoliteClient, tmp_path: Path
) -> None:
    record_catalogue(client, tmp_path)
    record_samples(client, tmp_path)
    record_rows(client, tmp_path, max_rows=100, max_bytes=10_000)
    portal.requests.clear()

    record_rows(client, tmp_path, max_rows=100, max_bytes=10_000)

    assert portal.requests == []


def test_tables_over_either_limit_are_left_out(client: PoliteClient, tmp_path: Path) -> None:
    record_catalogue(client, tmp_path)
    record_samples(client, tmp_path)

    record_rows(client, tmp_path, max_rows=5, max_bytes=10_000)
    assert recorded_tables(tmp_path) == [TREE_TABLE, CONTACT_TABLE, PERMIT_TABLE]

    record_rows(client, tmp_path, max_rows=100, max_bytes=150)
    assert recorded_tables(tmp_path) == [TREE_TABLE, CONTACT_TABLE, PERMIT_TABLE]


def test_a_table_that_keeps_changing_while_read_is_noted_as_failed(
    portal: FakePortal, client: PoliteClient, tmp_path: Path, small_pages: None
) -> None:
    record_catalogue(client, tmp_path)
    record_samples(client, tmp_path)
    rows = portal.tables[BICYCLE_TABLE]
    answer_normally = portal.search_table

    def drop_a_row_first(params: httpx2.QueryParams) -> httpx2.Response:
        if params["resource_id"] == BICYCLE_TABLE and params.get("offset") == "3":
            del rows[0]
        return answer_normally(params)

    portal.search_table = drop_a_row_first  # type: ignore[method-assign]

    record_rows(client, tmp_path, max_rows=100, max_bytes=10_000)

    directory = tmp_path / "rows" / BICYCLE_TABLE
    assert not (directory / "complete.json").exists()
    failure = json.loads((directory / "failed.json").read_bytes())
    assert failure["reason"].startswith("read ")
    assert (tmp_path / "rows" / TREE_TABLE / "complete.json").exists()


def test_a_table_that_changes_once_is_read_again_and_kept(
    portal: FakePortal, client: PoliteClient, tmp_path: Path, small_pages: None
) -> None:
    record_catalogue(client, tmp_path)
    record_samples(client, tmp_path)
    rows = portal.tables[BICYCLE_TABLE]
    answer_normally = portal.search_table
    changes = iter([True])

    def drop_a_row_once(params: httpx2.QueryParams) -> httpx2.Response:
        late_page = params["resource_id"] == BICYCLE_TABLE and params.get("offset") == "3"
        if late_page and next(changes, False):
            del rows[0]
        return answer_normally(params)

    portal.search_table = drop_a_row_once  # type: ignore[method-assign]

    record_rows(client, tmp_path, max_rows=100, max_bytes=10_000)

    complete = json.loads((tmp_path / "rows" / BICYCLE_TABLE / "complete.json").read_bytes())
    assert complete["total"] == 6


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (Reply(500, "text/html", b"<html>"), "status 500"),
        (Reply(200, "text/html", b"<html>"), "not JSON"),
        (Reply(200, "application/json", b'"a string"'), "does not report success"),
        (Reply(200, "application/json", b'{"success": false}'), "does not report success"),
        (Reply(200, "application/json", b'{"success": true, "result": []}'), "no result object"),
    ],
)
def test_anything_but_a_successful_result_is_an_error(reply: Reply, message: str) -> None:
    with pytest.raises(UnexpectedReplyError, match=message):
        action_result(reply, "package_show")


def test_table_size_is_estimated_from_the_sample() -> None:
    sample = {"records": [{"_id": 1, "NAME": "a"}, {"_id": 2, "NAME": "b"}], "total": 200}
    per_row = len(json.dumps(sample["records"])) / 2

    assert estimated_bytes(sample) == int(per_row * 200)
    assert estimated_bytes({"records": [], "total": 0}) == 0


def test_success_helper_matches_the_action_envelope() -> None:
    response = success({"count": 0})
    assert action_result(Reply(200, "application/json", response.content), "x") == {"count": 0}


def test_probes_keep_the_answer_to_each_request_even_a_refusal(
    portal: FakePortal, client: PoliteClient, tmp_path: Path
) -> None:
    probes = [
        {"name": "status", "action": "status_show", "params": {}},
        {"name": "missing_table", "action": "datastore_search", "params": {"resource_id": "x"}},
    ]

    record_probes(client, tmp_path, probes)

    status = json.loads((tmp_path / "probes" / "status.json").read_bytes())
    assert status["status"] == 200
    assert json.loads(status["body"])["result"]["ckan_version"] == CKAN_VERSION
    missing = json.loads((tmp_path / "probes" / "missing_table.json").read_bytes())
    assert missing == {
        "action": "datastore_search",
        "params": {"resource_id": "x"},
        "status": 404,
        "content_type": "text/html; charset=utf-8",
        "body": "<html><title>403/404 Error</title></html>",
    }

    portal.requests.clear()
    record_probes(client, tmp_path, probes)
    assert portal.requests == []


@pytest.mark.parametrize("name", ["", "../x", "Upper", "a b", "a.json"])
def test_a_probe_name_must_be_safe_as_a_file_name(
    portal: FakePortal, client: PoliteClient, tmp_path: Path, name: str
) -> None:
    with pytest.raises(ValueError, match="not a probe name"):
        record_probes(client, tmp_path, [{"name": name, "action": "status_show", "params": {}}])
    assert portal.requests == []
