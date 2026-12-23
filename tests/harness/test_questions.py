"""Every question fits the draw, and its answer is recomputed from the snapshot."""

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from ckan_reader_mcp.upstream.snapshot import RecordedTable
from eval.harness.questions import (
    CATEGORIES,
    QUESTIONS_DIRECTORY,
    SPLITS,
    Question,
    as_ranges,
    from_ranges,
    load_questions,
    question_file,
    write_questions,
)
from eval.questions.references import REFERENCES, Reference, Source
from eval.questions.references.reading import (
    NO_VALUE,
    highest,
    in_order,
    lowest,
    most_frequent,
    rows_of,
    said_in,
    the_row,
)
from tests.support.recorded_answers import toronto_snapshot

QUESTIONS = [question for split in SPLITS for question in load_questions(split)]
IDENTIFIER = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-")
each_question = pytest.mark.parametrize("question", QUESTIONS, ids=lambda question: question.id)


def dataset_of(question: Question) -> dict[str, Any]:
    (dataset,) = [
        dataset for dataset in toronto_snapshot().datasets if dataset["name"] == question.dataset
    ]
    return dataset


def recorded_table(resource_id: str) -> RecordedTable:
    table = toronto_snapshot().table(resource_id)
    assert table is not None
    return table


def recomputed(question: Question, resource_id: str | None) -> Reference:
    rows = [] if resource_id is None else rows_of(recorded_table(resource_id))
    return REFERENCES[question.id](Source(dataset_of(question), rows))


def test_the_questions_are_the_ones_the_draw_asks_for() -> None:
    draw = json.loads((QUESTIONS_DIRECTORY / "datasets.json").read_bytes())
    asked = [
        (item["split"], item["dataset"], category)
        for item in draw["drawn"]
        for category in item["categories"]
    ]

    written = [(question.split, question.dataset, question.category) for question in QUESTIONS]

    assert written == asked
    assert {question.category for question in QUESTIONS} == set(CATEGORIES)


def test_each_file_holds_its_own_split() -> None:
    for split in SPLITS:
        assert {question.split for question in load_questions(split)} == {split}


def test_every_question_has_its_own_identifier_and_one_reference_script() -> None:
    identifiers = [question.id for question in QUESTIONS]

    assert len(set(identifiers)) == len(identifiers)
    assert set(identifiers) == set(REFERENCES)
    assert len(set(REFERENCES.values())) == len(REFERENCES)


@each_question
def test_the_reference_answer_recomputes(question: Question) -> None:
    answer = recomputed(question, question.support.table)

    assert answer.value == question.answer.value
    assert type(answer.value) is type(question.answer.value)
    assert as_ranges(answer.rows) == question.support.rows


@each_question
def test_other_tables_named_as_support_give_the_same_answer(question: Question) -> None:
    for resource_id in question.support.same_answer_in:
        assert recomputed(question, resource_id).value == question.answer.value


@each_question
def test_the_support_exists_in_the_dataset(question: Question) -> None:
    dataset = dataset_of(question)
    support = question.support

    if support.table is None:
        assert question.category == "catalogue_lookup"
        assert set(support.fields) <= set(dataset)
        return
    table = recorded_table(support.table)
    assert set(support.tables) <= {resource["id"] for resource in dataset["resources"]}
    assert set(support.fields) <= {field["id"] for field in table.fields}
    assert set(from_ranges(support.rows)) <= {row["_id"] for row in rows_of(table)}
    assert support.rows


@each_question
def test_the_answer_has_the_shape_of_its_type(question: Question) -> None:
    answer = question.answer

    assert answer.value not in NO_VALUE
    match answer.type:
        case "integer":
            assert isinstance(answer.value, int)
        case "number":
            assert isinstance(answer.value, (int, float))
        case "date":
            assert date.fromisoformat(str(answer.value)).isoformat() == answer.value
        case "text":
            assert isinstance(answer.value, str)
    assert answer.type == "number" or answer.tolerance == 0
    spellings = [str(answer.value), *answer.forms]
    assert len({spelling.casefold() for spelling in spellings}) == len(spellings)


@each_question
def test_the_wording_gives_away_neither_identifiers_nor_the_answer(question: Question) -> None:
    text = question.question

    assert text == text.strip()
    assert question.id not in text
    assert question.dataset not in text
    assert IDENTIFIER.search(text) is None
    for spelling in (str(question.answer.value), *question.answer.forms):
        assert not re.search(rf"(?<![\w']){re.escape(spelling)}(?!\w)", text, re.IGNORECASE)


def test_the_files_are_in_the_layout_the_writer_gives_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    committed = {split: question_file(split).read_bytes() for split in SPLITS}
    questions = {split: load_questions(split) for split in SPLITS}
    monkeypatch.setattr("eval.harness.questions.QUESTIONS_DIRECTORY", tmp_path)

    for split in SPLITS:
        write_questions(split, questions[split])

        assert question_file(split).parent == tmp_path
        assert question_file(split).read_bytes() == committed[split]


@pytest.mark.parametrize(
    ("row_ids", "ranges"),
    [((), ""), ((3,), "3"), ((3, 17, 18, 19), "3, 17-19"), ((5, 4, 5, 9), "4-5, 9")],
)
def test_row_numbers_are_written_as_ranges(row_ids: tuple[int, ...], ranges: str) -> None:
    assert as_ranges(row_ids) == ranges
    assert from_ranges(ranges) == tuple(sorted(set(row_ids)))


def rows(*sizes: Any) -> list[dict[str, Any]]:
    return [{"_id": number, "size": size} for number, size in enumerate(sizes, start=1)]


def test_a_shared_extreme_is_refused() -> None:
    assert highest(rows(1, 3, 2), "size")["_id"] == 2
    assert lowest(rows(1, 3, 2), "size")["_id"] == 1

    with pytest.raises(ValueError, match="highest size is shared"):
        highest(rows(1, 3, 3), "size")
    with pytest.raises(ValueError, match="lowest size is shared"):
        lowest(rows(1, 1, 3), "size")


def test_a_shared_first_place_is_refused() -> None:
    assert most_frequent(rows("a", "b", "a"), "size") == ("a", 2)

    with pytest.raises(ValueError, match="most frequent size is shared"):
        most_frequent(rows("a", "b"), "size")


def test_words_for_no_value_are_left_out() -> None:
    values = rows("None", "b", None, "", "a", "None", "None", "b")

    assert [row["size"] for row in in_order(values, "size")] == ["a", "b", "b"]
    assert most_frequent(values, "size") == ("b", 2)


def test_a_lookup_that_fits_no_row_or_two_is_refused() -> None:
    assert the_row(rows("a", "b"), {"size": "b"})["_id"] == 2

    for size in ("a", "c"):
        with pytest.raises(ValueError, match="not one"):
            the_row(rows("a", "a"), {"size": size})


def test_a_description_must_say_it_once() -> None:
    assert said_in("2 = service alert", r"2 = (.+)").value == "service alert"

    with pytest.raises(ValueError, match="fits 0 places"):
        said_in("nothing here", r"2 = (.+)")
