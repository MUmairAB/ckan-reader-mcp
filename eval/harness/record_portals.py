"""Record what the two live portals answer to a fixed list of tool calls, for the tests.

Usage: python -m eval.harness.record_portals --portal NAME --work DIRECTORY --out DIRECTORY

Runs the server's own functions against a live portal, through the server's own
HTTP client. Every answer is saved as received under the work directory, which
is private working space; a request whose answer is there is not sent again.
The answers are then trimmed to what may be published and written to the output
directory, but only if the same calls give the same results on the trimmed
copies.

Toronto is asked one question a second and Canada one every 20 seconds, the
delay its robots.txt asks for. Run this by hand and never from CI.
"""

import argparse
import hashlib
import json
import re
import sys
import time
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import anyio
import httpx2
from pydantic import BaseModel

from ckan_reader_mcp.aggregate import aggregate_table
from ckan_reader_mcp.catalog import get_dataset, search_datasets
from ckan_reader_mcp.config import CANADA, TORONTO, PortalSettings
from ckan_reader_mcp.errors import ReaderError
from ckan_reader_mcp.tables import describe_table, query_table
from ckan_reader_mcp.upstream.ckan import CkanClient
from ckan_reader_mcp.upstream.portal import Portal, PortalReply
from ckan_reader_mcp.upstream.transport import LivePortal, build_http_client
from eval.harness.build_answers import TITLE, trim_error
from eval.harness.build_snapshot import BuildError
from eval.harness.record import save_json
from eval.harness.screening import EMAIL_ADDRESS, PHONE_NUMBER, personal_column

NOTICE_FILE = "NOTICE.md"
SECONDS_BETWEEN_REQUESTS = {TORONTO.key: 1.0, CANADA.key: 20.0}
# What is kept of a dataset's record and of a resource's. Contact fields are
# not among them, and neither is any other field the server does not read.
DATASET_FIELDS = (
    "id",
    "name",
    "title",
    "notes",
    "excerpt",
    "license_id",
    "license_title",
    "organization",
    "owner_division",
    "owner_section",
    "owner_unit",
    "refresh_rate",
    "frequency",
    "last_refreshed",
    "date_modified",
    "is_retired",
    "resources",
)
RESOURCE_FIELDS = ("id", "package_id", "name", "format", "datastore_active")
UNKNOWN_ID = "00000000-0000-4000-8000-000000000000"
# Council meetings 2014 to 2018: closed statistics with text, number and date columns.
MEETINGS_DATASET = "council-and-standing-committee-meeting-statistics"
MEETINGS = "b63b44b2-5911-41e6-81a3-6ed5aa1efa3f"
# Food recalls 2018 to 2019: a closed list with columns in both languages.
RECALLS_DATASET = "a36ff706-d43f-46d6-9475-c4b468de86e6"
RECALLS = "ff52731f-bf82-4896-ade7-feca9b1a5a94"

type Tool = Callable[..., Awaitable[BaseModel]]


@dataclass(frozen=True)
class SampleCall:
    """One call of a tool's function, by a name the tests use."""

    name: str
    tool: Tool
    arguments: Mapping[str, Any]


CALLS: Mapping[str, tuple[SampleCall, ...]] = {
    TORONTO.key: (
        SampleCall("search", search_datasets, {"query": "council meeting statistics", "limit": 3}),
        SampleCall("dataset", get_dataset, {"dataset_id": MEETINGS_DATASET}),
        SampleCall("unknown_dataset", get_dataset, {"dataset_id": "no-such-dataset-here"}),
        SampleCall("unknown_table", describe_table, {"table_id": UNKNOWN_ID}),
        SampleCall("table", describe_table, {"table_id": MEETINGS}),
        SampleCall(
            "one_date",
            query_table,
            {"table_id": MEETINGS, "filters": {"Meeting Date": "2015-02-10"}},
        ),
        SampleCall(
            "two_dates",
            query_table,
            {"table_id": MEETINGS, "filters": {"Meeting Date": ["2015-02-10", "2015-03-31"]}},
        ),
        SampleCall("words", query_table, {"table_id": MEETINGS, "search": "committee", "limit": 2}),
        SampleCall(
            "sorted",
            query_table,
            {
                "table_id": MEETINGS,
                "sort_by": "No. of Agenda Items",
                "descending": True,
                "limit": 50,
            },
        ),
        SampleCall(
            "average_by_group",
            aggregate_table,
            {
                "table_id": MEETINGS,
                "operation": "average",
                "column": "No. of Agenda Items",
                "group_by": "Decision Body",
            },
        ),
        SampleCall(
            "latest",
            aggregate_table,
            {"table_id": MEETINGS, "operation": "maximum", "column": "Meeting Date"},
        ),
    ),
    CANADA.key: (
        SampleCall("search", search_datasets, {"query": "food recall incidents", "limit": 3}),
        SampleCall(
            "search_next",
            search_datasets,
            {"query": "food recall incidents", "limit": 3, "offset": 3},
        ),
        SampleCall("dataset", get_dataset, {"dataset_id": RECALLS_DATASET}),
        SampleCall("unknown_dataset", get_dataset, {"dataset_id": UNKNOWN_ID}),
        SampleCall("unknown_table", describe_table, {"table_id": UNKNOWN_ID}),
        SampleCall("table", describe_table, {"table_id": RECALLS}),
        SampleCall(
            "two_values",
            query_table,
            {
                "table_id": RECALLS,
                "filters": {"Recalling Firm": ["SOBEYS INC.", "LA COCINA DYCK"]},
                "columns": ["Recall # | Numero du rappel", "Recalling Firm"],
            },
        ),
        SampleCall("words", query_table, {"table_id": RECALLS, "search": "sobeys", "limit": 2}),
        SampleCall(
            "sorted",
            query_table,
            {
                "table_id": RECALLS,
                "sort_by": "Recall # | Numero du rappel",
                "descending": True,
                "limit": 50,
            },
        ),
        SampleCall(
            "count_by_group",
            aggregate_table,
            {"table_id": RECALLS, "operation": "count", "group_by": "Recalling Firm"},
        ),
        SampleCall(
            "highest",
            aggregate_table,
            {
                "table_id": RECALLS,
                "operation": "maximum",
                "column": "Recall # | Numero du rappel",
            },
        ),
    ),
}


class Pace:
    """Keeps a set time between one request, or its answer, and the next request."""

    def __init__(
        self,
        seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = anyio.sleep,
    ) -> None:
        self._seconds = seconds
        self._clock = clock
        self._sleep = sleep
        self._next = clock()

    async def wait(self) -> None:
        """Wait until the next request may be sent."""
        remaining = self._next - self._clock()
        if remaining > 0:
            await self._sleep(remaining)

    def restart(self) -> None:
        """Count the time to the next request from now."""
        self._next = self._clock() + self._seconds

    async def before_request(self, _request: httpx2.Request) -> None:
        """Hold back a request of the HTTP client, a repeated one and a redirect included."""
        await self.wait()
        self.restart()


class SavingPortal:
    """Asks a portal each question once and keeps the answers as received in a directory."""

    def __init__(self, portal: Portal, directory: Path, pace: Pace) -> None:
        self._portal = portal
        self._directory = directory
        self._pace = pace
        self.used: list[dict[str, Any]] = []

    async def get(self, action: str, params: Mapping[str, str]) -> PortalReply:
        """Return the saved answer, asking the portal for it if there is none."""
        request = json.dumps([action, dict(params)], sort_keys=True)
        path = self._directory / f"{hashlib.sha256(request.encode()).hexdigest()[:16]}.json"
        if not path.exists():
            # Waiting here leaves the time limit of the call to the portal.
            await self._pace.wait()
            reply = await self._portal.get(action, params)
            self._pace.restart()
            save_json(
                path,
                {
                    "action": action,
                    "params": dict(params),
                    "status": reply.status,
                    "content_type": reply.content_type,
                    "retrieved_at": reply.retrieved_at.isoformat(timespec="seconds"),
                    "body": reply.body.decode(),
                },
            )
        answer = json.loads(path.read_bytes())
        if answer not in self.used:
            self.used.append(answer)
        return reply_of(answer)


class NotRecordedError(Exception):
    """A request that the recording holds no answer to."""


class RecordedPortal:
    """A `Portal` that gives recorded answers, to exactly the recorded requests."""

    def __init__(self, answers: Iterable[Mapping[str, Any]]) -> None:
        self._answers = {
            (answer["action"], tuple(sorted(answer["params"].items()))): reply_of(answer)
            for answer in answers
        }

    async def get(self, action: str, params: Mapping[str, str]) -> PortalReply:
        """Return the recorded answer; raise `NotRecordedError` if the request is another one."""
        try:
            return self._answers[action, tuple(sorted(params.items()))]
        except KeyError:
            raise NotRecordedError(f"{action} with {dict(params)}") from None


def reply_of(answer: Mapping[str, Any]) -> PortalReply:
    """Return a kept answer in the form a portal gives it."""
    return PortalReply(
        status=answer["status"],
        content_type=answer["content_type"],
        body=answer["body"].encode(),
        retrieved_at=datetime.fromisoformat(answer["retrieved_at"]),
    )


async def outcomes(
    settings: PortalSettings, portal: Portal, calls: Sequence[SampleCall]
) -> dict[str, BaseModel | ReaderError]:
    """Make the calls in order; return each one's result, or the error a model is told."""
    client = CkanClient(settings, portal)
    seen: dict[str, BaseModel | ReaderError] = {}
    for call in calls:
        try:
            seen[call.name] = await call.tool(client, **call.arguments)
        except ReaderError as error:
            seen[call.name] = error
    return seen


def trim(answers: Sequence[Mapping[str, Any]], settings: PortalSettings) -> list[dict[str, Any]]:
    """Return the answers as they may be published, or raise `BuildError`.

    Only data under the portal's own open licence passes: every dataset must
    carry it, and every table must belong to such a dataset.
    """
    datasets = [record for answer in answers for record in _dataset_records(answer)]
    for record in datasets:
        if record.get("license_id") not in settings.licences:
            raise BuildError(f"{record['name']}: not under the portal's own open licence")
    tables = {resource["id"] for record in datasets for resource in record.get("resources", [])}
    trimmed = []
    for answer in answers:
        kept = {**answer, "body": _trimmed_body(answer, tables)}
        is_page = answer["content_type"].startswith("text/html")
        content = kept["body"] if is_page else json.loads(kept["body"])
        # Read out of the JSON first: written as escapes, an address can look like something else.
        texts = list(_texts({**kept, "body": content}))
        for pattern, what in (
            (EMAIL_ADDRESS, "an e-mail address"),
            (PHONE_NUMBER, "a phone number"),
        ):
            if any(map(pattern.search, texts)):
                raise BuildError(f"{answer['action']} {answer['params']}: holds {what}")
        trimmed.append(kept)
    return trimmed


def _texts(value: Any) -> Iterator[str]:
    """Yield every text in a JSON value, names of fields included."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for name, inner in value.items():
            yield name
            yield from _texts(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _texts(inner)


def _dataset_records(answer: Mapping[str, Any]) -> list[dict[str, Any]]:
    if answer["status"] != 200 or answer["action"] not in ("package_search", "package_show"):
        return []
    result = json.loads(answer["body"])["result"]
    return result["results"] if answer["action"] == "package_search" else [result]


def _trimmed_body(answer: Mapping[str, Any], tables: set[str]) -> str:
    """Return the part of an answer's body that is kept; rows are kept to the byte."""
    if answer["content_type"].startswith("text/html"):
        # The page itself carries the City's logo, which the licence does not cover.
        title = TITLE.search(answer["body"])
        return f"<title>{title.group(1) if title else ''}</title>"
    body = json.loads(answer["body"])
    if "error" in body:
        return json.dumps({**body, "error": trim_error(body["error"])}, ensure_ascii=False)
    result = body["result"]
    if answer["action"] == "datastore_search":
        if result["resource_id"] not in tables:
            raise BuildError(f"{result['resource_id']}: rows of a table of no recorded dataset")
        column = personal_column(result["fields"])
        if column is not None:
            raise BuildError(f"{result['resource_id']}: the column {column!r} may name people")
        return answer["body"]
    if answer["action"] == "resource_show":
        if result["id"] not in tables:
            raise BuildError(f"{result['id']}: a table of no recorded dataset")
        kept = _only(result, RESOURCE_FIELDS)
    elif answer["action"] == "package_show":
        kept = _trimmed_dataset(result)
    else:
        found = [_trimmed_dataset(record) for record in result["results"]]
        kept = {"count": result["count"], "results": found}
    return json.dumps({"success": True, "result": kept}, ensure_ascii=False)


def _trimmed_dataset(record: Mapping[str, Any]) -> dict[str, Any]:
    kept = _only(record, DATASET_FIELDS)
    if kept.get("organization"):
        kept["organization"] = _only(kept["organization"], ("title",))
    kept["resources"] = [_only(each, RESOURCE_FIELDS) for each in kept.get("resources", [])]
    return kept


def _only(record: Mapping[str, Any], names: Sequence[str]) -> dict[str, Any]:
    return {name: record[name] for name in names if name in record}


def described(settings: PortalSettings, answers: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Return the first line of a file of answers: where they come from and their licence."""
    (licence,) = settings.licences.values()
    return {
        "portal": settings.title,
        "source": settings.api_base,
        "recorded_on": sorted({answer["retrieved_at"][:10] for answer in answers}),
        "licence": licence.name,
        "licence_url": licence.url,
        "attribution": licence.attribution,
        "answers": len(answers),
    }


def notice(files: Mapping[str, Mapping[str, Any]]) -> str:
    """Return the licence notice for the files of answers, given each one's first line."""
    parts = []
    for name, about in files.items():
        parts.append(
            f"`{name}` holds {about['answers']} answers of {about['portal']}, recorded from its "
            f"public CKAN API at <{about['source']}> on {' and '.join(about['recorded_on'])}. "
            f"{about['attribution']} Licence: {about['licence']}, <{about['licence_url']}>."
        )
    sources = "\n\n".join(parts)
    return f"""# Notice for the portals' recorded answers

{sources}

The licence of this repository's code does not apply to these answers. Neither the City of Toronto nor the Government of Canada has reviewed or endorsed this project.

## What was changed

- Dataset and resource records keep only the fields the server reads. Contact fields are not among them.
- An HTML error page is reduced to its title, and a refusal loses the database query the portal quotes.
- Rows are as the portal sent them.
"""  # noqa: E501


def read_answers(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return the first line of a file of answers, and the answers."""
    about, *answers = [json.loads(line) for line in path.read_bytes().splitlines()]
    return about, answers


def write_answers(out: Path, settings: PortalSettings, answers: Sequence[dict[str, Any]]) -> Path:
    """Write a portal's file of answers and the notice for all files beside it."""
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{settings.key}.jsonl"
    lines = [described(settings, answers), *answers]
    # Written as bytes so the files are the same on every system.
    path.write_bytes(
        "".join(f"{json.dumps(line, ensure_ascii=False)}\n" for line in lines).encode()
    )
    files = {each.name: read_answers(each)[0] for each in sorted(out.glob("*.jsonl"))}
    (out / NOTICE_FILE).write_bytes(notice(files).encode())
    return path


async def record(
    settings: PortalSettings, portal: SavingPortal, calls: Sequence[SampleCall]
) -> list[dict[str, Any]]:
    """Make the calls and return the trimmed answers, checked to give the same results."""
    before = await outcomes(settings, portal, calls)
    answers = trim(portal.used, settings)
    after = await outcomes(settings, RecordedPortal(answers), calls)
    for name, result in before.items():
        # Two errors are the same if a model is told the same.
        if repr(result) != repr(after[name]):
            raise BuildError(f"{name}: the trimmed answers give another result")
        shown = result.model_dump_json() if isinstance(result, BaseModel) else repr(result)
        print(f"{name}: {re.sub(r'\s+', ' ', shown)}")
    return answers


async def record_live(settings: PortalSettings, work: Path) -> list[dict[str, Any]]:
    """Make a portal's calls against the live portal."""
    pace = Pace(SECONDS_BETWEEN_REQUESTS[settings.key])
    async with build_http_client(settings) as http:
        http.event_hooks = {"request": [pace.before_request]}
        portal = SavingPortal(LivePortal(settings, http), work / settings.key, pace)
        return await record(settings, portal, CALLS[settings.key])


def build_parser() -> argparse.ArgumentParser:
    """Describe the command line."""
    parser = argparse.ArgumentParser(
        prog="python -m eval.harness.record_portals",
        description="Record a live portal's answers to a fixed list of tool calls.",
    )
    parser.add_argument("--portal", choices=sorted(CALLS), required=True)
    parser.add_argument("--work", type=Path, required=True, help="private working directory")
    parser.add_argument("--out", type=Path, required=True, help="directory for the trimmed answers")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Record one portal."""
    arguments = build_parser().parse_args(argv)
    settings = {portal.key: portal for portal in (TORONTO, CANADA)}[arguments.portal]
    try:
        answers = anyio.run(record_live, settings, arguments.work)
    except BuildError as error:
        print(f"record_portals: {error}", file=sys.stderr)
        return 1
    path = write_answers(arguments.out, settings, answers)
    print(f"{len(answers)} answers, {path.stat().st_size} bytes", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
