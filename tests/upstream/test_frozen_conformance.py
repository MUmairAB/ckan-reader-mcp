"""Replay every recorded request against the frozen portal and compare the answers.

An answer must be the recorded one to the byte, with the exceptions that
`docs/frozen-portal.md` describes. The ones that follow from the portal
itself are handled in the comparison: rows that tie on the sort keys come in
no fixed order, and the live catalogue holds datasets the snapshot leaves out.
The rest are listed in `DIFFERENT_ANSWERS` with what the frozen portal says
instead, so that a new difference fails here and a mended one does too.
"""

import csv
import json
import re
from collections.abc import Mapping
from typing import Any

import pytest

from ckan_reader_mcp.upstream.frozen.catalogue_index import first_term
from ckan_reader_mcp.upstream.portal import PortalReply
from tests.support.recorded_answers import (
    RecordedAnswer,
    recorded_answers,
    toronto_portal,
    toronto_snapshot,
)

ANSWERS = recorded_answers()
SORT_DIRECTION = re.compile(r"\s+(asc|desc)(\s+nulls\s+(first|last))?\s*$", re.IGNORECASE)
MOST_ROWS = "32000"

# Requests the frozen portal answers with another status, and that status.
DIFFERENT_STATUS = {
    # Actions it does not have.
    "tag_list": 400,
    "organization_list": 400,
    "group_list": 400,
    "license_list": 400,
    # A search configuration and a search option it refuses by name.
    "text_language_french": 409,
    "search_deftype": 409,
}
# Catalogue searches that find other datasets, and by how many: missing, extra.
DIFFERENT_DATASETS = {
    # The words also stand in contact addresses, which the snapshot leaves out.
    "all_hyphenated": (28, 0),
    "all_service_requests": (6, 0),
    # Recorded three days after the snapshot; datasets had changed since.
    "all_date_range": (4, 0),
    "all_fq_date_math": (0, 7),
}


def names_of(*, action: str = "", having: str = "") -> list[str]:
    """Return the probes to compare one way, without those known to differ in status."""
    return [
        name
        for name, answer in ANSWERS.items()
        if name not in DIFFERENT_STATUS
        and answer.action.startswith(action)
        and (not having or having in answer.kept)
    ]


async def ask(answer: RecordedAnswer, **changes: str | None) -> PortalReply:
    """Send a probe's request to the frozen portal; a parameter set to None is dropped."""
    params = {**answer.params, **changes}
    kept = {name: value for name, value in params.items() if value is not None}
    return await toronto_portal().get(answer.action, kept)


def result_of(body: bytes | str) -> Any:
    return json.loads(body)["result"]


def as_objects(result: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return the rows of an answer as objects, whatever format they were asked in."""
    records = result["records"]
    columns = [field["id"] for field in result["fields"]]
    if isinstance(records, str):
        delimiter = "\t" if result["records_format"] == "tsv" else ","
        records = list(csv.reader(records.splitlines(), delimiter=delimiter))
    return [
        row if isinstance(row, dict) else dict(zip(columns, row, strict=True)) for row in records
    ]


def ordering_columns(answer: RecordedAnswer, rows: list[dict[str, Any]]) -> list[str]:
    """Return the columns that decide the order of an answer, as far as it shows them."""
    sort = answer.params.get("sort")
    if sort:
        clauses = [SORT_DIRECTION.sub("", clause).strip() for clause in sort.split(",")]
        return [clause.strip('"') for clause in clauses]
    return [name for name in rows[0] if name.startswith("rank")]


@pytest.mark.anyio
@pytest.mark.parametrize("name", sorted(ANSWERS))
async def test_status_and_content_type_are_the_recorded_ones(name: str) -> None:
    answer = ANSWERS[name]

    reply = await ask(answer)

    assert reply.status == DIFFERENT_STATUS.get(name, answer.kept["status"])
    assert reply.content_type == answer.kept["content_type"]


@pytest.mark.anyio
@pytest.mark.parametrize("name", names_of(action="datastore_search", having="body"))
async def test_a_row_search_gives_the_recorded_rows(name: str) -> None:
    answer = ANSWERS[name]
    reply = await ask(answer)
    if reply.body.decode() == answer.kept["body"]:
        return

    ours, theirs = result_of(reply.body), result_of(answer.kept["body"])
    assert list(ours) == list(theirs)
    without_rows = {"records": None}
    assert {**ours, **without_rows} == {**theirs, **without_rows}
    our_rows, their_rows = as_objects(ours), as_objects(theirs)
    if ours.get("distinct"):
        assert sorted(map(json.dumps, our_rows)) == sorted(map(json.dumps, their_rows))
        return

    # What is left may differ in the order of tied rows, and in which of them a page shows.
    assert "sort" in answer.params or {"q", "full_text"} & set(answer.params)
    columns = ordering_columns(answer, their_rows)
    assert [[row[column] for column in columns] for row in our_rows] == [
        [row[column] for column in columns] for row in their_rows
    ]
    everything = await ask(answer, limit=MOST_ROWS, offset=None)
    found = {json.dumps(row) for row in as_objects(result_of(everything.body))}
    assert {json.dumps(row) for row in their_rows} <= found


@pytest.mark.anyio
@pytest.mark.parametrize("name", names_of(action="datastore_info", having="body"))
async def test_a_table_description_is_the_recorded_one_without_its_sizes(name: str) -> None:
    answer = ANSWERS[name]
    ours, theirs = result_of((await ask(answer)).body), result_of(answer.kept["body"])

    for size in ("size", "db_size", "idx_size"):
        assert ours["meta"].pop(size) is None
        assert theirs["meta"].pop(size) > 0
    for field in theirs["fields"]:
        # An empty label is in this answer only; row searches, which the snapshot is
        # built from, leave it out.
        if "info" in field:
            assert field["info"].pop("label") == ""
    assert ours == theirs


@pytest.mark.anyio
@pytest.mark.parametrize("name", names_of(having="error"))
async def test_a_refusal_says_what_the_portal_said(name: str) -> None:
    answer = ANSWERS[name]

    error = json.loads((await ask(answer)).body)["error"]

    expected = answer.kept["error"]
    if expected["__type"] == "Search Error":
        assert error["message"].startswith(expected["message"])
        error = {**error, "message": expected["message"]}
    assert error == expected
    assert list(error) == list(expected)


@pytest.mark.anyio
@pytest.mark.parametrize("name", names_of(having="title"))
async def test_an_error_page_has_the_recorded_title(name: str) -> None:
    answer = ANSWERS[name]

    page = (await ask(answer)).body.decode()

    assert f"<title>{answer.kept['title']}</title>" in page


@pytest.mark.anyio
async def test_an_unknown_action_is_refused_in_the_portals_words() -> None:
    answer = ANSWERS["unknown_action"]

    assert (await ask(answer)).body.decode() == answer.kept["body"]


@pytest.mark.anyio
@pytest.mark.parametrize("name", names_of(having="record"))
async def test_a_record_is_the_recorded_one(name: str) -> None:
    answer = ANSWERS[name]

    assert result_of((await ask(answer)).body) == answer.kept["record"]


@pytest.mark.anyio
async def test_the_dataset_list_is_the_recorded_one_within_the_snapshot() -> None:
    names = result_of((await ask(ANSWERS["list_all"])).body)

    assert names == ANSWERS["list_all"].kept["names"]
    for probe in ("list_limit", "list_offset"):
        page = result_of((await ask(ANSWERS[probe])).body)
        offset = int(ANSWERS[probe].params.get("offset", 0))
        assert page == names[offset : offset + 5]


@pytest.mark.anyio
@pytest.mark.parametrize("name", names_of(action="package_search", having="names"))
async def test_a_catalogue_search_finds_the_recorded_datasets(name: str) -> None:
    answer = ANSWERS[name]
    ours = result_of((await ask(answer, rows="1000", start=None, fl="name")).body)
    found = {record["name"] for record in ours["results"]}

    recorded = set(answer.kept["names"])
    shows_all = len(recorded) + answer.kept["outside_snapshot"] == answer.kept["count"]
    missing, extra = DIFFERENT_DATASETS.get(name, (0, 0))
    assert len(recorded - found) == missing
    if shows_all:
        assert len(found - recorded) == extra
    assert ours["count"] == len(found)
    left_out = 557 - len(toronto_snapshot().datasets)
    assert 0 <= answer.kept["count"] - ours["count"] + extra <= left_out + missing + extra
    assert ours["sort"] == answer.kept["sort"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "name",
    [name for name in names_of(action="package_search", having="names") if "sort_" in name],
)
async def test_a_sorted_catalogue_search_keeps_the_recorded_order(name: str) -> None:
    answer = ANSWERS[name]
    order = [
        record["name"]
        for record in result_of((await ask(answer, rows="1000", fl="name")).body)["results"]
    ]

    order = [found for found in order if found in answer.kept["names"]]
    if answer.params.get("sort", "").startswith("title "):
        # Titles that share their first word in the alphabet tie.
        titles = {dataset["name"]: dataset["title"] for dataset in toronto_snapshot().datasets}
        assert [first_term(titles[found]) for found in order] == [
            first_term(titles[found]) for found in answer.kept["names"]
        ]
        assert set(order) == set(answer.kept["names"])
    else:
        assert order == answer.kept["names"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "name", [name for name in names_of(having="facets") if ANSWERS[name].kept["facets"]]
)
async def test_facets_count_no_more_than_the_live_catalogue(name: str) -> None:
    answer = ANSWERS[name]
    ours = result_of((await ask(answer)).body)

    assert list(ours["facets"]) == list(answer.kept["facets"])
    for field, counts in answer.kept["facets"].items():
        shared = set(counts) & set(ours["facets"][field])
        assert shared
        assert all(ours["facets"][field][value] <= counts[value] for value in shared)
        described = ours["search_facets"][field]
        assert described["title"] == answer.kept["search_facets"][field]["title"]
        recorded = {item["name"]: item for item in answer.kept["search_facets"][field]["items"]}
        for item in described["items"]:
            if item["name"] in recorded:
                assert item.keys() == recorded[item["name"]].keys()


@pytest.mark.anyio
@pytest.mark.parametrize("name", names_of(having="records"))
async def test_chosen_fields_are_written_as_the_portal_writes_them(name: str) -> None:
    answer = ANSWERS[name]
    [ours] = result_of((await ask(answer)).body)["results"]
    [theirs] = answer.kept["records"]

    assert list(ours) == list(theirs)
    changing = {"score", "metadata_modified"}
    assert {key: value for key, value in ours.items() if key not in changing} == {
        key: value for key, value in theirs.items() if key not in changing
    }


@pytest.mark.anyio
async def test_ranked_searches_mostly_agree_with_the_portals_order() -> None:
    """Scores depend on datasets the snapshot leaves out, so the order is close, not equal."""
    in_order = pairs = same_first = lists = 0
    for name in names_of(having="scores"):
        answer = ANSWERS[name]
        recorded = dict(zip(answer.kept["names"], answer.kept["scores"], strict=True))
        if None in recorded.values() or len(set(recorded.values())) < 2:
            continue
        results = result_of((await ask(answer, fl="name,score", rows="1000")).body)["results"]
        scores = {item["name"]: item["score"] for item in results if item["name"] in recorded}
        ranked = sorted(scores, key=lambda key: -recorded[key])
        for place, higher in enumerate(ranked):
            for lower in ranked[place + 1 :]:
                if recorded[higher] > recorded[lower]:
                    pairs += 1
                    in_order += scores[higher] > scores[lower]
        lists += 1
        best = max(recorded.values())
        same_first += recorded[max(scores, key=lambda key: scores[key])] == best

    print(f"{in_order} of {pairs} pairs in order; first result agrees in {same_first} of {lists}")
    assert in_order / pairs > 0.95
    assert same_first == lists
