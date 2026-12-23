"""Trim recorded probe answers into the file the conformance test compares with.

Usage: python -m eval.harness.build_answers --work DIRECTORY --probes FILE
       --snapshot DIRECTORY --out FILE

Reads only the recording; sends nothing. The file holds one JSON object per
line: first where the answers come from, then one per probe, in the order of
the probe list. What each kind of answer keeps:

- rows and table descriptions: the body as the portal sent it, to the byte;
- a dataset search: the count, the sort, the facets, and of the datasets
  found, in order, the names that are in the snapshot, with scores if asked;
- a dataset or resource record: the record, cleaned like the snapshot's;
- a refusal: its messages, without the query text the portal quotes;
- an HTML page: its title only, because the page carries the City's logo;
- a list the frozen portal does not offer: that it was answered, nothing else.
"""

import argparse
import json
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ckan_reader_mcp.upstream.snapshot import Snapshot
from eval.harness.build_snapshot import LICENCE, BuildError, clean_dataset
from eval.harness.record import REQUEST_LOG_FILE
from eval.harness.screening import EMAIL_ADDRESS

NOTICE_FILE = "NOTICE.md"
TITLE = re.compile(r"<title>(.*?)</title>", re.DOTALL)
LISTS_NOT_OFFERED = frozenset({"group_list", "license_list", "organization_list", "tag_list"})
# A search that asks for these fields only is kept as names and scores.
RANKING_FIELDS = frozenset({"name", "score"})


def trim_error(error: Mapping[str, Any]) -> dict[str, Any]:
    """Keep what a refusal says, without the SQL or engine query the portal quotes."""
    trimmed = dict(error)
    if "info" in trimmed:
        first_line = trimmed["info"]["orig"][0].split("\n")[0]
        trimmed["info"] = {"orig": [f"{first_line}\n"]}
    if trimmed.get("__type") == "Search Error":
        trimmed["message"] = trimmed["message"].split(": {")[0]
    return trimmed


def trim_search(
    result: Mapping[str, Any], known: Mapping[str, Any], fields: frozenset[str]
) -> dict[str, Any]:
    """Keep what a dataset search found, restricted to the datasets of the snapshot."""
    found = [record for record in result["results"] if record.get("name") in known]
    trimmed: dict[str, Any] = {
        "count": result["count"],
        "sort": result["sort"],
        "facets": result["facets"],
        "search_facets": result["search_facets"],
        "outside_snapshot": len(result["results"]) - len(found),
    }
    if "score" in fields:
        trimmed["scores"] = [record.get("score") for record in found]
    if fields - RANKING_FIELDS and len(found) == 1:
        trimmed["records"] = found
    trimmed["names"] = [record["name"] for record in found]
    return trimmed


def trim_answer(
    probe: Mapping[str, Any], answer: Mapping[str, Any], snapshot: Snapshot
) -> dict[str, Any]:
    """Return what the conformance test needs of one recorded answer."""
    kept = {"status": answer["status"], "content_type": answer["content_type"]}
    action = probe["action"]
    if answer["content_type"].startswith("text/html"):
        title = TITLE.search(answer["body"])
        return {**kept, "title": title.group(1) if title else ""}
    body = json.loads(answer["body"])
    if isinstance(body, str):
        return {**kept, "body": answer["body"]}
    if "error" in body:
        return {**kept, "error": trim_error(body["error"])}
    if action in LISTS_NOT_OFFERED:
        return kept
    if action.startswith("datastore_"):
        return {**kept, "body": answer["body"]}
    result = body["result"]
    known = {dataset["name"]: dataset for dataset in snapshot.datasets}
    if action == "package_search":
        fields = frozenset(filter(None, probe["params"].get("fl", "").split(",")))
        return {**kept, **trim_search(result, known, fields)}
    if action == "package_list":
        names = [name for name in result if name in known]
        return {**kept, "names": names, "outside_snapshot": len(result) - len(names)}
    kept_tables = set(snapshot.manifest.tables)
    if action == "package_show":
        return {**kept, "record": clean_dataset(result, kept_tables)}
    if action == "resource_show":
        [resource] = clean_dataset({"resources": [result]}, kept_tables)["resources"]
        return {**kept, "record": resource}
    raise BuildError(f"no rule for trimming an answer to {action}")


def recorded_dates(work: Path) -> dict[tuple[str, str], str]:
    """Return the date each request was last sent, by action and parameters."""
    dates: dict[tuple[str, str], str] = {}
    for line in (work / REQUEST_LOG_FILE).read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        dates[entry["action"], json.dumps(entry["params"], sort_keys=True)] = entry["at"][:10]
    return dates


def build_answers(work: Path, probes: list[dict[str, Any]], snapshot: Snapshot) -> list[str]:
    """Return the lines of the answers file; refuse one that holds an e-mail address."""
    dates = recorded_dates(work)
    answers = []
    for probe in probes:
        recorded = json.loads((work / "probes" / f"{probe['name']}.json").read_bytes())
        if recorded["action"] != probe["action"] or recorded["params"] != probe["params"]:
            raise BuildError(f"{probe['name']}: the recorded request is not the listed one")
        request = (probe["action"], json.dumps(probe["params"], sort_keys=True))
        trimmed = trim_answer(probe, recorded, snapshot)
        answers.append({"name": probe["name"], "recorded": dates[request], **trimmed})
    days = sorted({answer["recorded"] for answer in answers})
    about = {
        "source": snapshot.manifest.api_base,
        "recorded_on": days,
        "licence": LICENCE.name,
        "licence_url": LICENCE.url,
        "attribution": LICENCE.attribution,
        "answers": len(answers),
    }
    lines = [json.dumps(entry, ensure_ascii=False) for entry in [about, *answers]]
    for answer, line in zip(answers, lines[1:], strict=True):
        if EMAIL_ADDRESS.search(line):
            raise BuildError(f"{answer['name']}: the trimmed answer holds an e-mail address")
    return lines


def notice(api_base: str, days: list[str], answers: int) -> str:
    """Return the licence notice that travels with the answers."""
    return f"""# Notice for the recorded portal answers

`answers.jsonl` holds trimmed copies of {answers} answers from the City of Toronto Open Data catalogue. They were recorded from the portal's public CKAN API at <{api_base}> on {" and ".join(days)} with the requests listed in `probes.json`.

{LICENCE.attribution}

Licence: {LICENCE.name}, <{LICENCE.url}>.

The licence of this repository's code does not apply to these answers. The City of Toronto has not reviewed or endorsed this project.

## What was changed

- A dataset search keeps the count, the facets and the names of the datasets under the licence above, with their scores where they were asked for.
- Contact fields are removed from dataset records, and e-mail addresses in the remaining text are masked.
- A refusal keeps its messages; the database or search query that the portal quotes is removed.
- An HTML error page is reduced to its title.
"""  # noqa: E501


def build_parser() -> argparse.ArgumentParser:
    """Describe the command line."""
    parser = argparse.ArgumentParser(
        prog="python -m eval.harness.build_answers",
        description="Trim recorded probe answers for the conformance test, without any request.",
    )
    parser.add_argument("--work", type=Path, required=True, help="the recording to read")
    parser.add_argument("--probes", type=Path, required=True, help="the list of probe requests")
    parser.add_argument("--snapshot", type=Path, required=True, help="the snapshot to restrict to")
    parser.add_argument("--out", type=Path, required=True, help="the file to write")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Build the answers file and its notice."""
    arguments = build_parser().parse_args(argv)
    snapshot = Snapshot(arguments.snapshot)
    probes = json.loads(arguments.probes.read_bytes())
    try:
        lines = build_answers(arguments.work, probes, snapshot)
    except BuildError as error:
        print(f"build_answers: {error}", file=sys.stderr)
        return 1
    # Written as bytes so the files are the same on every system.
    arguments.out.write_bytes("".join(f"{line}\n" for line in lines).encode())
    about = json.loads(lines[0])
    text = notice(about["source"], about["recorded_on"], about["answers"])
    (arguments.out.parent / NOTICE_FILE).write_bytes(text.encode())
    print(f"{len(lines) - 1} answers, {arguments.out.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
