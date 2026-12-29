"""Change the data under the scripted callers and see that their answers change with it.

A caller that carried its answer, or read it from the wrong place, would go on
giving the old one. The reference scripts say what the answer to the changed
data is.
"""

import copy
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import pytest

from ckan_reader_mcp.upstream.frozen import FrozenPortal
from ckan_reader_mcp.upstream.portal import PortalReply
from ckan_reader_mcp.upstream.snapshot import RecordedTable, Snapshot
from eval.harness.questions import Answer, Question, from_ranges, load_questions
from eval.harness.scoring import given_answer, is_accepted
from eval.harness.scripted import CALLERS, SPLITS_WITH_CALLERS, follow_condition
from eval.questions.references import REFERENCES, Source
from eval.questions.references.reading import NO_VALUE, rows_of
from tests.support.recorded_answers import toronto_portal, toronto_snapshot

pytestmark = pytest.mark.anyio
QUESTIONS = [question for split in SPLITS_WITH_CALLERS for question in load_questions(split)]
# What a condition's tools do not show, so that its caller can only say it does not know.
OUT_OF_REACH = {("designed", "held-31")}
MARK = " II"
# What a text that holds a day, with or without a time after it, begins with.
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?![0-9])")

type Tables = dict[str, RecordedTable]


class AlteredSnapshot(Snapshot):
    """The committed snapshot with some tables and one dataset record replaced."""

    def __init__(self, dataset: dict[str, Any], tables: Tables) -> None:
        recorded = toronto_snapshot()
        self.manifest = recorded.manifest
        self.datasets = [
            dataset if known["name"] == dataset["name"] else known for known in recorded.datasets
        ]
        self._altered = tables

    def table(self, resource_id: str) -> RecordedTable | None:
        """Return a table, the altered one if there is one."""
        return self._altered.get(resource_id) or toronto_snapshot().table(resource_id)


@dataclass
class SearchedAsRecorded:
    """Answers from altered data, but finds datasets as before.

    Indexing the whole catalogue again takes far longer than all the rest. It is
    done only for a search that counts the values of a field.
    """

    altered: FrozenPortal

    async def get(self, action: str, params: Mapping[str, str]) -> PortalReply:
        finds = action == "package_search" and "facet.field" not in params
        portal = toronto_portal() if finds else self.altered
        return await portal.get(action, params)


def changed(value: Any) -> Any:
    """Return another value of the same kind; different values stay different."""
    if value in NO_VALUE:
        return value
    if isinstance(value, str) and DAY.match(value):
        next_day = date.fromisoformat(value[:10]) + timedelta(days=1)
        return next_day.isoformat() + value[10:]
    if isinstance(value, str):
        return str(int(value) + 1) if value.isdigit() else value + MARK
    return value + 1


def alterations(question: Question) -> Iterator[tuple[dict[str, Any], Tables]]:
    """Yield changes to what an answer rests on: a record, a column, or a row left out."""
    dataset = next(
        known for known in toronto_snapshot().datasets if known["name"] == question.dataset
    )
    if question.support.table is None:
        (field,) = question.support.fields
        answer = str(question.answer.value)
        yield {**dataset, field: dataset[field].replace(answer, changed(answer))}, {}
        return
    tables: Tables = {}
    for resource_id in question.support.tables:
        table = toronto_snapshot().table(resource_id)
        assert table is not None
        tables[resource_id] = table
    for name in question.support.fields:
        altered = copy.deepcopy(tables)
        for table in altered.values():
            place = [field["id"] for field in table.fields].index(name)
            for record in table.records:
                record[place] = changed(record[place])
        yield dataset, altered
    for row_id in from_ranges(question.support.rows):
        altered = copy.deepcopy(tables)
        for table in altered.values():
            table.records[:] = [record for record in table.records if record[0] != row_id]
        yield dataset, altered


def with_another_answer(question: Question) -> tuple[AlteredSnapshot, Answer]:
    """Return changed data to which the reference script gives another answer, and that answer."""
    for dataset, tables in alterations(question):
        table_id = question.support.table
        rows = [] if table_id is None else rows_of(tables[table_id])
        try:
            answer = REFERENCES[question.id](Source(dataset, rows)).value
        except (ValueError, IndexError):
            # The change left no row that fits, or made two rows tie.
            continue
        if answer != question.answer.value:
            other = question.answer.model_copy(update={"value": answer, "forms": ()})
            return AlteredSnapshot(dataset, tables), other
    raise AssertionError(f"no change to the data gives {question.id} another answer")


@pytest.mark.parametrize("condition", CALLERS)
@pytest.mark.parametrize("question", QUESTIONS, ids=lambda question: question.id)
async def test_a_callers_answer_follows_the_data(question: Question, condition: str) -> None:
    snapshot, answer = with_another_answer(question)
    portal = SearchedAsRecorded(FrozenPortal(snapshot))

    transcript = await follow_condition(condition, question, portal)

    line = given_answer(transcript.final_message)
    if (condition, question.id) in OUT_OF_REACH:
        assert line == "unknown"
        return
    assert line is not None
    assert is_accepted(answer, line)
    assert not is_accepted(question.answer, line)
