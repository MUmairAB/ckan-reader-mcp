"""The domain functions read what the two live portals really answered.

The answers were recorded with `python -m eval.harness.record_portals` and are
given back only to exactly the requests they were given to. So these tests also
fail if the server starts to ask a portal in a way nobody has seen it answer.
"""

import json
from functools import cache
from typing import Any

import anyio
import pytest
from pydantic import BaseModel

from ckan_reader_mcp.bounds import RESULT_CHARACTERS, size
from ckan_reader_mcp.catalog import SUMMARY_CHARACTERS
from ckan_reader_mcp.config import CANADA, TORONTO, PortalSettings
from ckan_reader_mcp.errors import ReaderError, UnknownDatasetError, UnknownTableError
from ckan_reader_mcp.results import (
    Aggregate,
    DatasetDetail,
    DatasetSearch,
    RowResult,
    TableDescription,
)
from eval.harness.record_portals import (
    CALLS,
    MEETINGS,
    MEETINGS_DATASET,
    RECALLS,
    RECALLS_DATASET,
    RecordedPortal,
    outcomes,
    read_answers,
)
from tests.support.recorded_answers import PROJECT_ROOT, toronto_portal

FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "portals"
PORTALS = {settings.key: settings for settings in (TORONTO, CANADA)}
EVERY_CALL = [(key, call.name) for key, calls in CALLS.items() for call in calls]
RECALL_NUMBER = "Recall # | Numero du rappel"


@cache
def recorded(key: str) -> dict[str, BaseModel | ReaderError]:
    """Return what every call of a portal's list gives on its recorded answers."""
    _, answers = read_answers(FIXTURES / f"{key}.jsonl")
    return anyio.run(outcomes, PORTALS[key], RecordedPortal(answers), CALLS[key])


def result[Kind: BaseModel](kind: type[Kind], key: str, name: str) -> Kind:
    """Return one call's result, which must be of the kind given."""
    found = recorded(key)[name]
    assert isinstance(found, kind), found
    return found


def sent_rows(key: str, **params: str) -> dict[str, Any]:
    """Return a portal's own answer to the one row search with these parameters."""
    _, answers = read_answers(FIXTURES / f"{key}.jsonl")
    (body,) = [
        answer["body"]
        for answer in answers
        if answer["action"] == "datastore_search" and params.items() <= answer["params"].items()
    ]
    return json.loads(body)["result"]


@pytest.mark.parametrize(("key", "name"), EVERY_CALL)
def test_every_result_is_bounded_and_says_where_it_comes_from(key: str, name: str) -> None:
    found = recorded(key)[name]
    settings: PortalSettings = PORTALS[key]
    if isinstance(found, ReaderError):
        assert name.startswith("unknown_")
        return
    assert size(found) <= RESULT_CHARACTERS
    source = found.model_dump(mode="json")["source"]
    assert source["portal"] == settings.title
    assert source["retrieved_at"].startswith("2026-12-2")
    if isinstance(found, DatasetSearch):
        assert (source["page"], source["attribution"]) == (settings.home_page, None)
    else:
        (licence,) = settings.licences.values()
        assert source["page"] == settings.page_of(source["dataset_id"])
        assert (source["licence"], source["attribution"]) == (licence.name, licence.attribution)


@pytest.mark.parametrize("key", PORTALS)
def test_an_unknown_id_is_reported_as_such(key: str) -> None:
    """Toronto answers it with an HTML page and Canada with JSON; both with status 404."""
    assert isinstance(recorded(key)["unknown_dataset"], UnknownDatasetError)
    assert isinstance(recorded(key)["unknown_table"], UnknownTableError)
    _, answers = read_answers(FIXTURES / f"{key}.jsonl")
    kinds = {answer["content_type"].split(";")[0] for answer in answers if answer["status"] == 404}
    assert kinds == {"text/html" if key == "toronto" else "application/json"}


@pytest.mark.parametrize(
    ("key", "column", "sort"),
    [
        ("toronto", "No. of Agenda Items", '"No. of Agenda Items" desc nulls last,"_id"'),
        ("canada", RECALL_NUMBER, f'"{RECALL_NUMBER}" desc nulls last,"_id"'),
    ],
)
def test_rows_are_the_portals_and_the_cut_is_reported(key: str, column: str, sort: str) -> None:
    rows = result(RowResult, key, "sorted")
    sent = sent_rows(key, sort=sort)

    shown = len(rows.rows)
    assert 0 < shown < len(sent["records"]) == 50 < sent["total"] == rows.total
    whole = [{name: row[name] for name in rows.rows[0]} for row in sent["records"][:shown]]
    assert rows.rows == whole
    values = [row[column] for row in rows.rows]
    assert values == sorted(values, reverse=True)
    assert rows.next_offset == shown
    assert (
        f"{shown} of the 50 rows asked for fit. For the next ones, call again with offset "
        f"{shown}. With fewer columns, more rows fit."
    ) in rows.notes


def test_toronto_and_its_frozen_copy_give_the_same_results() -> None:
    """The table is closed, so only the time and the size of the catalogue may differ."""
    frozen = anyio.run(outcomes, TORONTO, toronto_portal(), CALLS["toronto"])

    for name, live in recorded("toronto").items():
        copy = frozen[name]
        if isinstance(live, ReaderError):
            assert repr(live) == repr(copy)
        elif isinstance(live, DatasetSearch):
            assert isinstance(copy, DatasetSearch)
            assert live.datasets[0] == copy.datasets[0]
        else:
            assert isinstance(copy, BaseModel)
            left_out = {"source": {"retrieved_at"}}
            assert live.model_dump(exclude=left_out) == copy.model_dump(exclude=left_out)


def test_toronto_dates_can_be_filtered_by_one_or_a_list() -> None:
    dates = ["2015-02-10T00:00:00", "2015-03-31T00:00:00"]

    one, two = [result(RowResult, "toronto", name) for name in ("one_date", "two_dates")]

    assert [row["Meeting Date"] for row in one.rows] == dates[:1]
    assert [row["Meeting Date"] for row in two.rows] == dates
    assert (one.total, two.total) == (1, 2)


@pytest.mark.parametrize(("key", "word"), [("toronto", "committee"), ("canada", "sobeys")])
def test_a_search_finds_a_word_as_it_is_written(key: str, word: str) -> None:
    found = result(RowResult, key, "words")

    assert found.total > len(found.rows) == 2
    assert all(word in str(row.values()).lower() for row in found.rows)
    assert found.next_offset == 2


def test_toronto_figures_equal_those_worked_out_from_the_rows() -> None:
    table = result(TableDescription, "toronto", "table")
    average = result(Aggregate, "toronto", "average_by_group")
    latest = result(Aggregate, "toronto", "latest")

    rows = sent_rows("toronto", fields="No. of Agenda Items,Decision Body")["records"]
    council = [row for row in rows if row["Decision Body"] == "City Council"]
    items = [row["No. of Agenda Items"] for row in council]
    assert average.groups[0].group == "City Council"
    assert average.groups[0].value == pytest.approx(sum(items) / len(items))
    assert average.groups[0].rows == len(council)
    assert average.rows == average.rows_used == table.rows == len(rows)
    dates = [row["Meeting Date"] for row in sent_rows("toronto", fields="Meeting Date")["records"]]
    assert latest.value == max(dates)


def test_toronto_is_found_and_described() -> None:
    search = result(DatasetSearch, "toronto", "search")
    dataset = result(DatasetDetail, "toronto", "dataset")

    assert search.datasets[0].dataset_id == dataset.dataset_id == MEETINGS_DATASET
    assert MEETINGS in [table.table_id for table in dataset.tables]
    assert dataset.owner_division == "City Clerk's Office"
    assert dataset.refresh_rate == "Will not be Refreshed"
    assert dataset.is_retired is True


def test_canada_is_found_and_described() -> None:
    first = result(DatasetSearch, "canada", "search")
    then = result(DatasetSearch, "canada", "search_next")
    dataset = result(DatasetDetail, "canada", "dataset")
    table = result(TableDescription, "canada", "table")

    seen = [found.dataset_id for found in [*first.datasets, *then.datasets]]
    assert len(seen) == len(set(seen)) == 6
    assert (first.next_offset, then.next_offset) == (3, 6)
    assert first.total == then.total
    assert any(
        len(found.summary) == SUMMARY_CHARACTERS and found.summary.endswith("…")
        for found in first.datasets
    )
    assert RECALLS_DATASET in seen
    # The portal's names for these are `frequency` and an organization in two languages.
    assert dataset.refresh_rate == "as_needed"
    assert dataset.publisher == (
        "Canadian Food Inspection Agency | Agence canadienne d'inspection des aliments"
    )
    assert dataset.is_retired is None
    # The portal's text starts with an invisible character.
    assert dataset.description.startswith("This is a list of all high risk recalls")
    assert RECALLS in [table.table_id for table in dataset.tables]
    assert table.rows == sent_rows("canada", limit="3", sort='"_id"')["total"]
    assert [column.name for column in table.columns][:2] == [RECALL_NUMBER, "Class"]


def test_canada_rows_are_filtered_by_a_list_of_values() -> None:
    found = result(RowResult, "canada", "two_values")

    firms = {row["Recalling Firm"] for row in found.rows}
    assert firms == {"SOBEYS INC.", "LA COCINA DYCK"}
    assert found.total == len(found.rows)
    assert list(found.rows[0]) == [RECALL_NUMBER, "Recalling Firm"]


def test_canada_figures_equal_those_worked_out_from_the_rows() -> None:
    groups = result(Aggregate, "canada", "count_by_group")
    highest = result(Aggregate, "canada", "highest")

    firms = [
        row["Recalling Firm"] for row in sent_rows("canada", fields="Recalling Firm")["records"]
    ]
    assert groups.rows == len(firms)
    assert groups.group_count == len(set(firms))
    assert [group.value for group in groups.groups] == [
        firms.count(group.group) for group in groups.groups
    ]
    assert groups.groups[0].value == max(map(firms.count, firms))
    # The portal compares words by their stems; asked otherwise it finds none of these.
    assert (
        result(RowResult, "canada", "words").total == sum("SOBEYS" in firm for firm in firms) == 5
    )
    numbers = [row[RECALL_NUMBER] for row in sent_rows("canada", fields=RECALL_NUMBER)["records"]]
    assert highest.value == max(map(int, numbers))


def test_the_notice_covers_both_files() -> None:
    text = (FIXTURES / "NOTICE.md").read_text(encoding="utf-8")

    for key, settings in PORTALS.items():
        about, answers = read_answers(FIXTURES / f"{key}.jsonl")
        assert about["answers"] == len(answers)
        assert f"`{key}.jsonl` holds {len(answers)} answers of {settings.title}" in text
