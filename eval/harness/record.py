"""Record the City of Toronto's open data portal for the frozen evaluation snapshot.

Usage: python -m eval.harness.record --work DIRECTORY --stage STAGE [options]

Stages, run in this order:
  catalogue  the portal's version and every dataset record, from `package_search`
  samples    the row count, columns and first rows of every queryable table
  rows       all rows of each table small enough to keep (--max-rows, --max-bytes)
  probes     the portal's answers to the requests listed in a file (--probes), which
             the tests later compare with the frozen portal's answers

Each answer is saved as received under the work directory, which is private
working space, and a stage that is run again continues where it stopped. The
portal is asked one question a second. Run this by hand and never from CI.
"""

import argparse
import json
import re
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eval.harness.polite_client import PoliteClient, Reply, build_http_client
from eval.harness.screening import personal_column, published_fields

OPEN_LICENCE_ID = "open-government-licence-toronto"
CATALOGUE_PAGE_DATASETS = 100
SAMPLE_ROWS = 5
# The most rows the portal returns for one request. A table within this is read
# in a single request, so it cannot change between pages.
ROW_PAGE_ROWS = 32_000
DEFAULT_MAX_ROWS = 20_000
DEFAULT_MAX_BYTES = 2_000_000
PROGRESS_EVERY_TABLES = 50
# A resource ID becomes a file name, so only the portal's own ID form is accepted.
RESOURCE_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
STAGES = ("catalogue", "samples", "rows", "probes")
PROBE_NAME = re.compile(r"[a-z0-9_]+")
COMPLETE_FILE = "complete.json"
FAILED_FILE = "failed.json"
STATUS_FILE = "status.json"
REQUEST_LOG_FILE = "requests.jsonl"


class UnexpectedReplyError(Exception):
    """The portal's answer was not a successful action result."""


@dataclass(frozen=True)
class Table:
    """A queryable table: a resource the portal serves rows for."""

    resource_id: str
    dataset_name: str


def save(path: Path, body: bytes) -> None:
    """Write a file so that an interrupted run never leaves half of one behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.partial")
    partial.write_bytes(body)
    partial.replace(path)


def save_json(path: Path, value: Any) -> None:
    """Write a small JSON note."""
    save(path, json.dumps(value, indent=2).encode())


def action_result(reply: Reply, action: str) -> dict[str, Any]:
    """Return the `result` of a successful action call, or raise."""
    if reply.status != 200:
        raise UnexpectedReplyError(f"{action}: status {reply.status} ({reply.content_type})")
    try:
        payload = json.loads(reply.body)
    except ValueError as error:
        raise UnexpectedReplyError(f"{action}: the answer is not JSON") from error
    if not isinstance(payload, dict) or payload.get("success") is not True:
        raise UnexpectedReplyError(f"{action}: the answer does not report success")
    result = payload.get("result")
    if not isinstance(result, dict):
        raise UnexpectedReplyError(f"{action}: the answer has no result object")
    return result


def saved_result(path: Path) -> dict[str, Any]:
    """Read the `result` of an answer saved earlier."""
    return json.loads(path.read_bytes())["result"]


def request_log(work: Path) -> Callable[[dict[str, Any]], None]:
    """Return a function that appends one line per request to the recording's log."""

    def append(entry: dict[str, Any]) -> None:
        with (work / REQUEST_LOG_FILE).open("a", encoding="utf-8") as log:
            log.write(json.dumps(entry) + "\n")

    return append


def record_catalogue(client: PoliteClient, work: Path) -> int:
    """Save the portal's status and every page of its dataset listing.

    Returns how many datasets the portal reports.
    """
    status = work / STATUS_FILE
    if not status.exists():
        reply = client.get("status_show", {})
        action_result(reply, "status_show")
        save(status, reply.body)
    start = 0
    count = 0
    while start == 0 or start < count:
        path = work / "catalogue" / f"page-{start:06d}.json"
        if path.exists():
            result = saved_result(path)
        else:
            reply = client.get(
                "package_search",
                {"rows": CATALOGUE_PAGE_DATASETS, "start": start, "sort": "name asc"},
            )
            result = action_result(reply, "package_search")
            save(path, reply.body)
        count = result["count"]
        start += CATALOGUE_PAGE_DATASETS
    return count


def read_catalogue(work: Path) -> list[dict[str, Any]]:
    """Return every recorded dataset once, ordered by name."""
    datasets: dict[str, dict[str, Any]] = {}
    for path in sorted((work / "catalogue").glob("page-*.json")):
        for dataset in saved_result(path)["results"]:
            datasets[dataset["id"]] = dataset
    return sorted(datasets.values(), key=lambda dataset: dataset["name"])


def queryable_tables(datasets: list[dict[str, Any]]) -> Iterator[Table]:
    """Yield the tables of datasets that carry the portal's open licence."""
    for dataset in datasets:
        if dataset.get("license_id") != OPEN_LICENCE_ID:
            continue
        for resource in dataset.get("resources", []):
            resource_id = resource.get("id")
            if resource.get("datastore_active") is not True or not isinstance(resource_id, str):
                continue
            if RESOURCE_ID.fullmatch(resource_id):
                yield Table(resource_id=resource_id, dataset_name=dataset["name"])


def sample_path(work: Path, table: Table) -> Path:
    """Return where a table's sample answer is kept."""
    return work / "samples" / f"{table.resource_id}.json"


def record_samples(client: PoliteClient, work: Path) -> None:
    """Save the first rows of every queryable table, with its row count and columns."""
    tables = list(queryable_tables(read_catalogue(work)))
    for number, table in enumerate(tables, start=1):
        path = sample_path(work, table)
        failure = path.with_suffix(".failed.json")
        if not path.exists() and not failure.exists():
            reply = client.get(
                "datastore_search", {"resource_id": table.resource_id, "limit": SAMPLE_ROWS}
            )
            try:
                action_result(reply, "datastore_search")
            except UnexpectedReplyError as error:
                save_json(failure, {"reason": str(error)})
            else:
                save(path, reply.body)
        report_progress("samples", number, len(tables))


def estimated_bytes(sample: dict[str, Any]) -> int:
    """Estimate the size of a whole table as JSON from its first rows."""
    records = sample["records"]
    if not records:
        return 0
    return len(json.dumps(records)) * sample["total"] // len(records)


def record_rows(client: PoliteClient, work: Path, *, max_rows: int, max_bytes: int) -> None:
    """Save all rows of every sampled table that the snapshot could keep.

    Tables over either limit are skipped, and so are tables the personal-data
    screen already rules out by their column names: there is no reason to
    fetch rows that will not be published.
    """
    tables = [
        table
        for table in queryable_tables(read_catalogue(work))
        if sample_path(work, table).exists()
    ]
    for number, table in enumerate(tables, start=1):
        sample = saved_result(sample_path(work, table))
        directory = work / "rows" / table.resource_id
        settled = (directory / COMPLETE_FILE).exists() or (directory / FAILED_FILE).exists()
        if (
            not settled
            and sample["total"] <= max_rows
            and estimated_bytes(sample) <= max_bytes
            and personal_column(published_fields(table.dataset_name, sample["fields"])) is None
        ):
            record_table(client, directory, table.resource_id)
        report_progress("rows", number, len(tables))


def record_table(client: PoliteClient, directory: Path, resource_id: str) -> None:
    """Save one table's rows in pages, and note whether the pages form a whole table.

    A table that changes while it is read is read once more; if it changes
    again it is noted as failed, because its pages would not add up.
    """
    reason = ""
    for _attempt in range(2):
        try:
            totals, pages = fetch_pages(client, directory, resource_id)
        except UnexpectedReplyError as error:
            reason = str(error)
            break
        row_ids = [
            record["_id"] for page in pages for record in saved_result(directory / page)["records"]
        ]
        if len(set(totals)) == 1 and len(row_ids) == len(set(row_ids)) == totals[0]:
            save_json(directory / COMPLETE_FILE, {"total": totals[0], "pages": pages})
            return
        reason = (
            f"read {len(set(row_ids))} distinct rows while the portal reported "
            f"{sorted(set(totals))} in all"
        )
    save_json(directory / FAILED_FILE, {"reason": reason})


def fetch_pages(
    client: PoliteClient, directory: Path, resource_id: str
) -> tuple[list[int], list[str]]:
    """Fetch a table in row-number order; return each page's reported row count and file name."""
    totals: list[int] = []
    pages: list[str] = []
    offset = 0
    while offset == 0 or offset < totals[-1]:
        reply = client.get(
            "datastore_search",
            {
                "resource_id": resource_id,
                "limit": ROW_PAGE_ROWS,
                "offset": offset,
                "sort": "_id asc",
            },
        )
        totals.append(action_result(reply, "datastore_search")["total"])
        name = f"page-{offset:08d}.json"
        save(directory / name, reply.body)
        pages.append(name)
        offset += ROW_PAGE_ROWS
    return totals, pages


def record_probes(client: PoliteClient, work: Path, probes: list[dict[str, Any]]) -> None:
    """Save the portal's answer to each named request, whatever its status.

    Each probe has a `name`, an `action` and its `params`. Error answers are
    kept too: how the portal refuses a request is part of what is compared.
    """
    for probe in probes:
        name = probe["name"]
        if not PROBE_NAME.fullmatch(name):
            raise ValueError(f"not a probe name: {name!r}")
        path = work / "probes" / f"{name}.json"
        if path.exists():
            continue
        reply = client.get(probe["action"], probe["params"])
        save_json(
            path,
            {
                "action": probe["action"],
                "params": probe["params"],
                "status": reply.status,
                "content_type": reply.content_type,
                "body": reply.body.decode("utf-8", errors="replace"),
            },
        )


def report_progress(stage: str, done: int, total: int) -> None:
    """Print a progress line now and then, and at the end."""
    if done % PROGRESS_EVERY_TABLES == 0 or done == total:
        print(f"{stage}: {done} of {total} tables", file=sys.stderr, flush=True)


def build_parser() -> argparse.ArgumentParser:
    """Describe the command line."""
    parser = argparse.ArgumentParser(
        prog="python -m eval.harness.record",
        description="Record the Toronto open data portal, one request a second.",
    )
    parser.add_argument("--work", type=Path, required=True, help="private working directory")
    parser.add_argument("--stage", choices=STAGES, required=True)
    parser.add_argument(
        "--max-rows",
        type=int,
        default=DEFAULT_MAX_ROWS,
        help="rows stage: skip tables with more rows than this (default: %(default)s)",
    )
    parser.add_argument(
        "--max-bytes",
        type=int,
        default=DEFAULT_MAX_BYTES,
        help="rows stage: skip tables estimated to be larger than this (default: %(default)s)",
    )
    parser.add_argument(
        "--probes", type=Path, help="probes stage: JSON file listing the requests to record"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run one stage against the live portal."""
    parser = build_parser()
    arguments = parser.parse_args(argv)
    if arguments.stage == "probes" and arguments.probes is None:
        parser.error("--stage probes needs --probes FILE")
    work: Path = arguments.work
    work.mkdir(parents=True, exist_ok=True)
    with build_http_client() as http:
        client = PoliteClient(http, on_request=request_log(work))
        if arguments.stage == "catalogue":
            count = record_catalogue(client, work)
            print(f"catalogue: {count} datasets", file=sys.stderr)
        elif arguments.stage == "samples":
            record_samples(client, work)
        elif arguments.stage == "rows":
            record_rows(client, work, max_rows=arguments.max_rows, max_bytes=arguments.max_bytes)
        else:
            record_probes(client, work, json.loads(arguments.probes.read_bytes()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
