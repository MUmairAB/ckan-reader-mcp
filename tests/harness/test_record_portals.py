"""Recording live portals: politely, once per request, and only what may be published."""

import json
from functools import partial
from pathlib import Path
from typing import Any

import httpx2
import pytest

from ckan_reader_mcp.catalog import get_dataset, search_datasets
from ckan_reader_mcp.config import CANADA, TORONTO, PortalSettings
from ckan_reader_mcp.errors import UnknownDatasetError
from ckan_reader_mcp.upstream.portal import Portal, PortalReply
from ckan_reader_mcp.upstream.transport import LivePortal
from eval.harness import record_portals
from eval.harness.build_snapshot import BuildError
from eval.harness.record_portals import (
    CALLS,
    SECONDS_BETWEEN_REQUESTS,
    NotRecordedError,
    Pace,
    RecordedPortal,
    SampleCall,
    SavingPortal,
    outcomes,
    read_answers,
    record,
    record_live,
    trim,
    write_answers,
)
from tests.support.portals import RETRIEVED, TABLE, SayingPortal, said
from tests.support.unread import unread

pytestmark = pytest.mark.anyio
RECORD = {
    "id": "i1",
    "name": "things",
    "title": "Things",
    "license_id": "ca-ogl-lgo",
    "maintainer_email": "someone@example.org",
    "position_name": {"en": "A Person"},
    "organization": {"title": "Office", "image_url": "https://example.org/logo.png"},
    "resources": [{"id": TABLE, "name": "T", "datastore_active": True, "hash": "x"}],
}
ROWS = {
    "resource_id": TABLE,
    "fields": [{"id": "SIZE", "type": "int4"}],
    "records": [{"SIZE": 1}],
    "total": 1,
}


class Clock:
    """A clock that only sleeping moves."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


def answer(action: str, result: Any, **params: str) -> dict[str, Any]:
    """Return a successful answer as the recorder keeps it."""
    return {
        "action": action,
        "params": params,
        "status": 200,
        "content_type": "application/json",
        "retrieved_at": RETRIEVED.isoformat(),
        "body": json.dumps({"success": True, "result": result}),
    }


def test_each_portal_is_asked_at_its_own_pace() -> None:
    assert SECONDS_BETWEEN_REQUESTS == {"toronto": 1.0, "canada": 20.0}
    assert set(CALLS) == set(SECONDS_BETWEEN_REQUESTS)


async def test_retries_and_redirects_are_paced_like_any_request() -> None:
    clock = Clock()
    sent: list[float] = []
    answers = [
        httpx2.Response(503),
        httpx2.Response(302, headers={"location": "/data/moved"}),
        httpx2.Response(200, content=b"{}"),
    ]

    def handle(_request: httpx2.Request) -> httpx2.Response:
        sent.append(clock.now)
        return unread(answers.pop(0))

    pace = Pace(20, clock=clock, sleep=clock.sleep)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as http:
        http.event_hooks = {"request": [pace.before_request]}
        await LivePortal(CANADA, http, clock=clock, sleep=clock.sleep).get("package_show", {})

    assert sent == [0, 20, 40]


@pytest.mark.parametrize("settings", [TORONTO, CANADA], ids=lambda settings: settings.key)
async def test_a_live_recording_holds_back_every_request(
    settings: PortalSettings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A redirect too, which the portal's client follows without asking the recorder."""
    clock = Clock()
    sent: list[float] = []
    moved = httpx2.Response(302, headers={"location": "/moved"})
    found = httpx2.Response(200, content=json.dumps({"success": True, "result": RECORD}).encode())
    answers = [moved, found, found]

    def handle(_request: httpx2.Request) -> httpx2.Response:
        sent.append(clock.now)
        return unread(answers.pop(0))

    def offline_client(_settings: PortalSettings) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(transport=httpx2.MockTransport(handle))

    async def do_not_record(_settings: Any, portal: Portal, _calls: Any) -> list[dict[str, Any]]:
        for number in range(2):
            await portal.get("package_show", {"id": str(number)})
        return []

    monkeypatch.setattr(record_portals, "Pace", partial(Pace, clock=clock, sleep=clock.sleep))
    monkeypatch.setattr(record_portals, "build_http_client", offline_client)
    monkeypatch.setattr(record_portals, "record", do_not_record)
    await record_live(settings, tmp_path)

    pause = SECONDS_BETWEEN_REQUESTS[settings.key]
    assert sent == [0, pause, 2 * pause]
    assert len(list((tmp_path / settings.key).iterdir())) == 2


async def test_the_pause_starts_when_an_answer_has_arrived(tmp_path: Path) -> None:
    clock = Clock()
    asked: list[float] = []

    class SlowPortal:
        async def get(self, action: str, params: Any) -> PortalReply:
            asked.append(clock.now)
            clock.now += 7
            return said({})

    portal = SavingPortal(SlowPortal(), tmp_path, Pace(20, clock=clock, sleep=clock.sleep))
    for number in range(3):
        await portal.get("package_show", {"id": str(number)})

    assert asked == [0, 27, 54]


async def test_a_saved_answer_is_not_asked_for_again(tmp_path: Path) -> None:
    live = SayingPortal(package_show=said(RECORD))
    first = SavingPortal(live, tmp_path, Pace(0))
    reply = await first.get("package_show", {"id": "x"})

    again = SavingPortal(live, tmp_path, Pace(0))

    assert await again.get("package_show", {"id": "x"}) == reply
    assert await again.get("package_show", {"id": "x"}) == reply
    assert len(live.asked) == len(again.used) == 1


async def test_a_recorded_portal_answers_only_the_recorded_request() -> None:
    portal = RecordedPortal([answer("package_show", RECORD, id="x")])

    assert (await portal.get("package_show", {"id": "x"})).retrieved_at == RETRIEVED
    with pytest.raises(NotRecordedError):
        await portal.get("package_show", {"id": "y"})
    with pytest.raises(NotRecordedError):
        await portal.get("resource_show", {"id": "x"})


def test_a_record_keeps_only_the_listed_fields() -> None:
    (kept,) = trim([answer("package_show", RECORD, id="x")], CANADA)

    assert json.loads(kept["body"])["result"] == {
        "id": "i1",
        "name": "things",
        "title": "Things",
        "license_id": "ca-ogl-lgo",
        "organization": {"title": "Office"},
        "resources": [{"id": TABLE, "name": "T", "datastore_active": True}],
    }


def test_rows_are_kept_to_the_byte() -> None:
    answers = [answer("package_show", RECORD, id="x"), answer("datastore_search", ROWS)]

    assert trim(answers, CANADA)[1]["body"] == answers[1]["body"]


@pytest.mark.parametrize(
    ("answers", "reason"),
    [
        ([answer("package_show", RECORD | {"license_id": "qc-cc-by"})], "open licence"),
        ([answer("package_show", RECORD | {"license_id": None})], "open licence"),
        (
            [answer("package_search", {"count": 1, "results": [RECORD | {"license_id": "x"}]})],
            "open licence",
        ),
        ([answer("datastore_search", ROWS)], "no recorded dataset"),
        ([answer("resource_show", {"id": TABLE})], "no recorded dataset"),
        ([answer("package_show", RECORD | {"notes": "Ask a@example.org"})], "e-mail address"),
        (
            [
                answer("package_show", RECORD),
                answer("datastore_search", ROWS | {"records": [{"SIZE": "a@example.org"}]}),
            ],
            "e-mail address",
        ),
        (
            [
                answer("package_show", RECORD),
                answer("datastore_search", ROWS | {"fields": [{"id": "Phone", "type": "text"}]}),
            ],
            "may name people",
        ),
        ([answer("package_show", RECORD | {"notes": "Call\n416-555-0123."})], "phone number"),
        (
            [
                answer("package_show", RECORD),
                answer("datastore_search", ROWS | {"records": [{"SIZE": "(416) 555-0123"}]}),
            ],
            "phone number",
        ),
        (
            [
                answer("package_show", RECORD),
                answer(
                    "datastore_search", ROWS | {"records": [{"SIZE": "Tel:\u00a0416-555-0123"}]}
                ),
            ],
            "phone number",
        ),
    ],
    ids=range(11),
)
def test_what_may_not_be_published_stops_the_recording(
    answers: list[dict[str, Any]], reason: str
) -> None:
    with pytest.raises(BuildError, match=reason):
        trim(answers, CANADA)


def test_a_page_and_a_refusal_are_reduced() -> None:
    page = {
        **answer("package_show", None),
        "status": 404,
        "content_type": "text/html; charset=utf-8",
        "body": "<html><title>403/404 Error</title><img src='logo.png'></html>",
    }
    quoted = {"query": ["Invalid"], "info": {"statement": ["SELECT 1"], "orig": ["bad\nLINE 1"]}}
    refusal = {
        **answer("datastore_search", None),
        "status": 409,
        "body": json.dumps({"success": False, "error": quoted}),
    }

    short_page, short_refusal = trim([page, refusal], TORONTO)

    assert short_page["body"] == "<title>403/404 Error</title>"
    assert json.loads(short_refusal["body"])["error"] == {
        "query": ["Invalid"],
        "info": {"orig": ["bad\n"]},
    }


async def test_an_error_is_an_outcome_like_a_result() -> None:
    missing = PortalReply(404, "application/json", b"{}", RETRIEVED)
    calls = [
        SampleCall("found", search_datasets, {"query": "things"}),
        SampleCall("missing", get_dataset, {"dataset_id": "things"}),
    ]
    portal = SayingPortal(
        package_search=said({"count": 1, "results": [RECORD]}), package_show=missing
    )

    seen = await outcomes(CANADA, portal, calls)

    assert isinstance(seen["missing"], UnknownDatasetError)
    assert list(seen) == ["found", "missing"]


async def test_trimming_that_changes_a_result_stops_the_recording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = [SampleCall("dataset", get_dataset, {"dataset_id": "things"})]
    live = SayingPortal(package_show=said(RECORD))

    assert len(await record(CANADA, SavingPortal(live, tmp_path, Pace(0)), calls)) == 1
    assert "someone" not in capsys.readouterr().out
    monkeypatch.setattr(record_portals, "DATASET_FIELDS", ("id", "name", "license_id"))
    with pytest.raises(BuildError, match="dataset: the trimmed answers give another result"):
        await record(CANADA, SavingPortal(live, tmp_path, Pace(0)), calls)


def test_the_files_say_where_they_come_from(tmp_path: Path) -> None:
    write_answers(tmp_path, CANADA, trim([answer("package_show", RECORD, id="x")], CANADA))
    path = write_answers(tmp_path, TORONTO, [])

    about, answers = read_answers(tmp_path / "canada.jsonl")
    text = (tmp_path / "NOTICE.md").read_text(encoding="utf-8")

    assert path.name == "toronto.jsonl"
    assert len(answers) == about["answers"] == 1
    assert about["recorded_on"] == ["2026-12-20"]
    for settings in (TORONTO, CANADA):
        (licence,) = settings.licences.values()
        assert licence.attribution in text
        assert licence.url in text
        assert settings.api_base in text
