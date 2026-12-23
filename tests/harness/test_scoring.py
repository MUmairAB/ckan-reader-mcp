"""The scorer accepts what the rubric accepts and labels failures in the rubric's order."""

import re
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from eval.harness.questions import (
    QUESTIONS_DIRECTORY,
    SPLITS,
    Answer,
    Question,
    Support,
    load_questions,
)
from eval.harness.scoring import (
    LABELS,
    Score,
    dates_in,
    given_answer,
    is_accepted,
    is_answered,
    is_call_as_text,
    is_mentioned,
    numbers_in,
    says_there_is_no_answer,
    score,
)
from eval.harness.transcript import ToolCall, Transcript

QUESTIONS = [question for split in SPLITS for question in load_questions(split)]
TABLE = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
SECOND_TABLE = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
TITLE = "Cafés & Terraces"
INTEGER = Answer(type="integer", value=1234)
NUMBER = Answer(type="number", value=37.5, tolerance=0.1)
TEXT = Answer(type="text", value="Analytics & Innovation", forms=("A&I unit",))
DAY = Answer(type="date", value="2024-03-05")


def question(table: str | None = TABLE, **answer: Any) -> Question:
    return Question(
        id="test-01",
        split="development",
        category="row_lookup" if table else "catalogue_lookup",
        dataset="cafes-and-terraces",
        question="How many?",
        answer=Answer(**(answer or {"type": "integer", "value": 12})),
        support=Support(
            table=table, same_answer_in=(SECOND_TABLE,) if table else (), fields=("n",)
        ),
        provenance="machine_proposed",
    )


def call(**changes: Any) -> ToolCall:
    """Build a successful call that read the supporting table, with any part changed."""
    parts: dict[str, Any] = {
        "tool": "search",
        "arguments": {"q": "cafe"},
        "is_malformed": False,
        "result": "12 rows",
        "is_error": False,
        "tables_read": (TABLE,),
    }
    return ToolCall(**(parts | changes))


def attempt(
    *calls: ToolCall, says: str = "ANSWER: 99", past_limit: bool = False, no_room: bool = False
) -> Transcript:
    return Transcript(
        ("search",), calls, says, asked_past_limit=past_limit, ran_out_of_room=no_room
    )


REFUSED = call(is_error=True, tables_read=(), result="no such column")
MALFORMED = call(tool="lookup", is_malformed=True, is_error=True, tables_read=())
ELSEWHERE = call(tables_read=("cccccccc-cccc-4ccc-8ccc-cccccccccccc",))


@pytest.mark.parametrize("asked", QUESTIONS, ids=lambda asked: asked.id)
def test_every_reference_answer_is_accepted_in_each_of_its_forms(asked: Question) -> None:
    for spelling in (str(asked.answer.value), *asked.answer.forms):
        message = f"This is what the data says.\n\n**ANSWER: {spelling}**"
        assert score(asked, attempt(says=message), "") == Score(True, True, None)


@pytest.mark.parametrize(
    ("message", "answer"),
    [
        ("ANSWER: 12", "12"),
        ("It has 12.\nANSWER: 12\n", "12"),
        ("ANSWER: 11\nOn reflection:\nANSWER: 12", "12"),
        ("**ANSWER:** 12", "12"),
        ("**ANSWER**: 12", "12"),
        ("- Answer: 12", "12"),
        ("ANSWER: 12\n\nANSWER:", "12"),
        ("ANSWER: ratio 1:2", "ratio 1:2"),
        ("The answer: 12", None),
        ("The answer is 12", None),
        ("ANSWER:\n12", None),
        ("ANSWER: **", None),
        ("", None),
    ],
)
def test_the_last_line_with_an_answer_is_read(message: str, answer: str | None) -> None:
    assert given_answer(message) == answer


@pytest.mark.parametrize(
    ("answer", "line", "is_right"),
    [
        (INTEGER, "1234", True),
        (INTEGER, "1,234", True),
        (INTEGER, "1234.0", True),
        (INTEGER, "1,234 licences.", True),
        (INTEGER, "**1234** (1,234)", True),
        (INTEGER, "1234 of 5000", False),
        (INTEGER, "12,34", False),
        (INTEGER, "-1234", False),
        (INTEGER, "12345", False),
        (INTEGER, "about a thousand", False),
        (Answer(type="integer", value=6), "Six", True),
        (Answer(type="integer", value=6), "six rows", False),
        (Answer(type="integer", value=2014), "2010-2014", False),
        (NUMBER, "37.5", True),
        (NUMBER, "37.6%", True),
        (NUMBER, "37.61", False),
        (NUMBER, "0.375", False),
        (TEXT, "analytics and innovation", True),
        (TEXT, "The Analytics & Innovation", True),
        (TEXT, "`Analytics   &  Innovation.`", True),
        (TEXT, "a & i UNIT", True),
        (TEXT, "Analytics & Innovation of the Toronto Police Service", False),
        (TEXT, "Analytics", False),
        (DAY, "2024-03-05", True),
        (DAY, "2024/3/5", True),
        (DAY, "2024-03-05T00:00:00", True),
        (DAY, "March 5, 2024", True),
        (DAY, "Tuesday, Mar. 5th, 2024 at 10:30", True),
        (DAY, "5 March 2024", True),
        (DAY, "2024-03-05 (5 March 2024)", True),
        (DAY, "03/05/2024", False),
        (DAY, "2024-03-05 to 2024-03-07", False),
        (DAY, "March 2024", False),
        (DAY, "2024-03-06", False),
    ],
)
def test_an_answer_is_compared_as_its_type(answer: Answer, line: str, is_right: bool) -> None:
    assert is_accepted(answer, line) is is_right


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (INTEGER, "ANSWER: 1\N{NO-BREAK SPACE}234"),
        (INTEGER, "ANSWER: 1\N{NARROW NO-BREAK SPACE}234"),
        (INTEGER, "ANSWER\N{FULLWIDTH COLON}1234"),
        (INTEGER, "ANSWER: \N{FULLWIDTH DIGIT ONE}\N{FULLWIDTH DIGIT TWO}34"),
        (INTEGER, "ANSWER: 1234\N{SUPERSCRIPT TWO}"),
        (INTEGER, "ANSWER: 1234 km\N{SUPERSCRIPT TWO}"),
        (INTEGER, "ANSWER: $1{,}234$"),
        (INTEGER, r"\boxed{ANSWER: 1234}"),
        (TEXT, r"ANSWER: $\boxed{\text{Analytics & Innovation}}$"),
        (TEXT, "ANSWER: Analytics &amp; Innovation"),
        (TEXT, "ANSWER: Analytics\N{ZERO WIDTH SPACE} &#38; Innovation"),
        (TEXT, "ANSWER: Ana\N{SOFT HYPHEN}lytics & Inno\N{ZERO WIDTH SPACE}vation"),
        (DAY, "ANSWER: 2024\N{NON-BREAKING HYPHEN}03\N{NON-BREAKING HYPHEN}05"),
        (DAY, "ANSWER: 2024\N{EN DASH}03\N{EN DASH}05"),
        (DAY, "ANSWER: March\N{NO-BREAK SPACE}5, 2024"),
    ],
)
def test_typography_makes_no_difference(answer: Answer, message: str) -> None:
    line = given_answer(message)

    assert line is not None
    assert is_accepted(answer, line)
    assert is_mentioned(answer, message)


@pytest.mark.parametrize(
    "line",
    [
        "1 234",
        "2\N{NO-BREAK SPACE}1234",
        "1234\N{VULGAR FRACTION ONE HALF}",
        "1\N{NO-BREAK SPACE}234\N{NO-BREAK SPACE}5",
    ],
)
def test_two_numbers_are_not_joined(line: str) -> None:
    assert not is_accepted(INTEGER, line)


def test_a_form_is_accepted_for_an_answer_of_any_type() -> None:
    answer = Answer(type="integer", value=2, forms=("a pair",))

    assert is_accepted(answer, "A pair.")


def test_numbers_and_dates_are_read_out_of_a_text() -> None:
    assert numbers_in("1,234.5, .5 and \N{MINUS SIGN}3 in 2010-2014") == {
        Decimal("1234.5"),
        Decimal("0.5"),
        Decimal(-3),
        Decimal(2010),
        Decimal(2014),
    }
    assert dates_in("from 2024-02-30 or 1 Sept 2023") == {date(2023, 9, 1)}


@pytest.mark.parametrize(
    ("answer", "message", "is_there"),
    [
        (INTEGER, "There were 1,234 in 2015, I believe.", True),
        (INTEGER, "There were 1,235.", False),
        (Answer(type="integer", value=6), "It has six of them.", True),
        (TEXT, "The unit is Analytics and Innovation, says the record.", True),
        (TEXT, "The unit is Analytics.", False),
        (Answer(type="text", value="High Park"), "In Highpark or High Parkway.", False),
        (
            Answer(type="text", value="S"),
            "It is in Toronto's and the city\N{RIGHT SINGLE QUOTATION MARK}s data.",
            False,
        ),
        (Answer(type="text", value="S"), "The level is 'S'.", True),
        (DAY, "It was posted on March 5, 2024, a Tuesday.", True),
        (DAY, "It was posted on 03/05/2024.", False),
    ],
)
def test_the_lenient_score_looks_anywhere(answer: Answer, message: str, is_there: bool) -> None:
    assert is_mentioned(answer, message) is is_there


def test_a_right_value_without_the_line_counts_leniently_only() -> None:
    result = score(question(), attempt(call(), says="There are 12."), TITLE)

    assert result == Score(is_correct=False, is_correct_leniently=True, label="gave_up")


@pytest.mark.parametrize(
    ("line", "gives_none"),
    [
        ("Unknown", True),
        ("N/A", True),
        ("Not available in the data", True),
        ("I couldn't find it.", True),
        ("I don\N{RIGHT SINGLE QUOTATION MARK}t know", True),
        ("unable to determine", True),
        ("None", True),
        ("I'm sorry, I cannot say.", True),
        ("The answer could not be determined", True),
        ("The data does not say", True),
        ("There is no data for 2022", True),
        ("Dataset not found", True),
        ("Information unavailable", True),
        ("<value>", True),
        ("None of them", False),
        ("Na Schools", False),
        ("12, though two rows could not be read", False),
        ("Not 12", False),
        ("Will not be Refreshed", False),
        ("0", False),
        ("Nathan Phillips Square", False),
        ("Notting Hill", False),
    ],
)
def test_a_line_can_say_that_there_is_no_answer(line: str, gives_none: bool) -> None:
    assert says_there_is_no_answer(line) is gives_none


@pytest.mark.parametrize(
    ("message", "is_call"),
    [
        ('<tool_call>\n{"name": "search"}\n</tool_call>', True),
        ("<function=search><parameter=q>cafe</parameter></function>", True),
        ('[TOOL_CALLS] [{"name": "search"}]', True),
        ('```json\n{"name": "search", "arguments": {"q": "cafe"}}\n```', True),
        ('{"type": "function", "function": {"name": "search", "parameters": {}}}', True),
        ('search(q="cafe")', True),
        ('I will look:\n`search(q="cafe")`', True),
        ('I will call search(q="cafe") now.', True),
        ('print(search("cafe"))', True),
        ('{"action": "find", "params": {"q": "cafe"}}', True),
        ('{"arguments": {"q": "cafe"}, "name": "search"}', True),
        ('{"name": "search", "arguments": "{\\"q\\": 1}"}', True),
        ('{"name": "search", "arguments": {"q": "cafe"', True),
        ("{'name': 'search', 'arguments': {'q': 'cafe'}}\nANSWER: 99", True),
        ('Action: search\nAction Input: {"q": "cafe"}', True),
        ("```tool_call\nsearch\n```", True),
        ('<invoke name="search">', True),
        ("The <function results> say so.\nANSWER: 12", False),
        ('It is {"name": "Field", "function": "sports", "input": "none"}.', False),
        ("The research(ers) counted 12.", False),
        ('search(q="cafe") returned 12 rows.\nANSWER: 12', False),
        ("I would search (again) for it.", False),
        ('The record is {"name": "Cafe", "seats": 12}.', False),
        ("An open brace { and nothing else", False),
        ("ANSWER: 12", False),
    ],
)
def test_a_call_written_as_text_is_recognised(message: str, is_call: bool) -> None:
    assert is_call_as_text(message, ("search",)) is is_call


@pytest.mark.parametrize(
    ("transcript", "label"),
    [
        (attempt(call(), MALFORMED), "malformed_tool_call"),
        (attempt(call(), says='<tool_call>{"q": 1}</tool_call>'), "malformed_tool_call"),
        (attempt(), "answered_without_looking"),
        (attempt(REFUSED), "answered_without_looking"),
        (attempt(call(), says="", no_room=True), "context_overflow"),
        (attempt(call(), says="", past_limit=True), "step_limit"),
        (attempt(call(), says="I do not know."), "gave_up"),
        (attempt(call(), says="ANSWER: unknown"), "gave_up"),
        (attempt(says="ANSWER: unknown"), "gave_up"),
        (attempt(ELSEWHERE), "wrong_source"),
        (attempt(call(is_error=True), ELSEWHERE), "wrong_source"),
        (attempt(call(), REFUSED), "bad_arguments"),
        (attempt(MALFORMED, call()), "wrong_answer"),
        (attempt(REFUSED, call()), "wrong_answer"),
        (attempt(call(tables_read=(SECOND_TABLE,))), "wrong_answer"),
    ],
)
def test_a_failed_attempt_gets_its_label(transcript: Transcript, label: str) -> None:
    assert score(question(), transcript, TITLE).label == label


def test_the_first_label_that_applies_is_given() -> None:
    """Take the reasons away one at a time; the label moves down the rubric's list."""
    ladder = [
        attempt(MALFORMED, past_limit=True, no_room=True),
        attempt(REFUSED, past_limit=True, no_room=True),
        attempt(ELSEWHERE, REFUSED, past_limit=True, no_room=True),
        attempt(ELSEWHERE, REFUSED, says="", past_limit=True),
        attempt(ELSEWHERE, REFUSED, says=""),
        attempt(ELSEWHERE, REFUSED),
        attempt(call(), REFUSED),
        attempt(call()),
    ]

    labels = [score(question(), transcript, TITLE).label for transcript in ladder]

    assert labels == list(LABELS)


@pytest.mark.parametrize(
    ("result", "label"),
    [
        ('{"name": "cafes-and-terraces"}', "wrong_answer"),
        ("1. Cafés & Terraces", "wrong_answer"),
        ('{"title": "Caf\\u00e9s & Terraces"}', "wrong_answer"),
        ("1. Parks", "wrong_source"),
    ],
)
def test_a_catalogue_question_needs_a_result_that_names_the_dataset(
    result: str, label: str
) -> None:
    asked = question(table=None, type="text", value="Daily")
    transcript = attempt(call(tables_read=(), result=result))

    assert score(asked, transcript, TITLE).label == label


def test_a_dataset_without_a_title_is_not_named_by_every_result() -> None:
    asked = question(table=None, type="text", value="Daily")
    transcript = attempt(call(tables_read=(), result="1. Parks"))

    assert score(asked, transcript, "").label == "wrong_source"


def test_the_labels_are_the_ones_the_rubric_lists() -> None:
    rubric = (QUESTIONS_DIRECTORY / "rubric.md").read_text(encoding="utf-8")
    section = rubric.split("## Why a run failed")[1].split("\n## ")[0]

    assert re.findall(r"^\| `(\w+)` \|", section, re.MULTILINE) == list(LABELS)


def test_two_right_repeats_of_three_answer_a_question() -> None:
    right = Score(True, True, None)
    wrong = Score(False, False, "gave_up")

    assert is_answered([right, wrong, right])
    assert not is_answered([wrong, wrong, right])
    with pytest.raises(ValueError, match="3 repeats, not 2"):
        is_answered([right, right])
