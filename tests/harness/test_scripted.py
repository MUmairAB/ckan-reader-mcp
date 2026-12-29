"""The scripted callers answer the development questions, using only what they were shown."""

import ast
import inspect
import json
import re
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from eval.callers import designed, passthrough
from eval.harness.agent import CALL_LIMIT, RequestedCall
from eval.harness.conditions import SERVERS, build_designed_server
from eval.harness.passthrough import build_passthrough_server
from eval.harness.questions import Question, load_questions
from eval.harness.scoring import plain_text, score
from eval.harness.scripted import CALLERS, Script, follow, follow_condition, result_file
from eval.harness.transcript import Transcript
from tests.support.recorded_answers import PROJECT_ROOT, SNAPSHOT_DIRECTORY, toronto_portal

pytestmark = pytest.mark.anyio
RESULTS = PROJECT_ROOT / "eval" / "results"
DEVELOPMENT = load_questions("development")
each_question = pytest.mark.parametrize("question", DEVELOPMENT, ids=lambda question: question.id)
each_condition = pytest.mark.parametrize("condition", CALLERS)
PAGE_SIZES = {"150", "200"}
# Values a caller writes in the table's own form, which its first look showed.
REWRITTEN = {
    "2011-09-19T00:00:00": "19 September 2011",
    "2011-09-19": "19 September 2011",
    "2015-06": "June 2015",
}


async def followed(condition: str, question: Question) -> Transcript:
    return await follow_condition(condition, question, toronto_portal())


@each_condition
def test_only_development_questions_have_a_caller(condition: str) -> None:
    assert set(CALLERS[condition]) == {question.id for question in DEVELOPMENT}


@each_condition
def test_the_committed_result_is_what_the_callers_reach(condition: str) -> None:
    committed = json.loads((RESULTS / f"{condition}-ceiling-development.json").read_bytes())
    reached = json.loads(result_file(condition, SNAPSHOT_DIRECTORY))

    asked, now = (content.pop("question_set_sha256") for content in (committed, reached))
    assert committed == reached
    # A person's review marks the questions, which changes the hash of their file and no result.
    assert asked == now or any(each.provenance == "human_reviewed" for each in DEVELOPMENT)


def names_used(params: dict[str, Any]) -> Iterator[str]:
    """Yield the datasets, tables and columns a call names, in either condition."""
    singles = ("id", "resource_id", "dataset_id", "table_id", "column", "group_by", "sort_by")
    yield from (params[key] for key in singles if key in params)
    yield from params.get("columns", [])
    if "resource_id" in params or "table_id" in params:
        yield from params.get("filters", {})
        yield from params["q"] if isinstance(params.get("q"), dict) else ()
        yield from filter(None, params.get("fields", "").split(","))
        yield from filter(None, [params.get("sort", "").removesuffix(" desc")])


def words_in(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


def words_searched(params: dict[str, Any]) -> set[str]:
    """Return the words a call searches for, in either condition."""
    given = [params[key] for key in ("query", "search", "q") if key in params]
    return words_in(
        " ".join(" ".join(each.values()) if isinstance(each, dict) else each for each in given)
    )


@each_condition
@each_question
async def test_a_caller_searches_only_for_words_of_its_question(
    question: Question, condition: str
) -> None:
    transcript = await followed(condition, question)

    calls = [call.arguments.get("params", call.arguments) for call in transcript.calls]
    searched = set[str]().union(*map(words_searched, calls))
    assert searched
    assert searched <= words_in(question.question)


@each_condition
@each_question
async def test_a_caller_names_only_what_it_was_shown(question: Question, condition: str) -> None:
    transcript = await followed(condition, question)

    assert 0 < len(transcript.calls) <= CALL_LIMIT
    shown = ""
    for call in transcript.calls:
        params = call.arguments.get("params", call.arguments)
        for name in names_used(params):
            assert json.dumps(name) in shown or f"/datastore/dump/{name}" in shown
        for value in params.get("filters", {}).values():
            assert str(REWRITTEN.get(value, value)) in question.question + shown
        shown += call.result


@pytest.mark.parametrize("module", [designed, passthrough])
def test_no_answer_is_written_down_in_a_caller(module: ModuleType) -> None:
    """Every answer is read or worked out from results, so none stands in the source."""
    source = Path(str(module.__file__)).read_bytes()
    written = {
        plain_text(str(node.value))
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant)
    }

    for question in DEVELOPMENT:
        spellings = (str(question.answer.value), *question.answer.forms)
        assert not written & {plain_text(spelling) for spelling in spellings}


@each_condition
@each_question
def test_a_caller_starts_only_from_what_the_question_says(
    question: Question, condition: str
) -> None:
    """The years, dates and codes written into a caller stand in its question."""
    source = ast.parse(inspect.getsource(CALLERS[condition][question.id]))
    constants = [node.value for node in ast.walk(source) if isinstance(node, ast.Constant)]
    years = {str(value) for value in constants if isinstance(value, int) and value > CALL_LIMIT}
    values = {value for value in constants if isinstance(value, str) and re.search("[0-9]", value)}

    for value in (years - PAGE_SIZES) | values:
        assert REWRITTEN.get(value, value) in question.question


async def test_a_caller_that_reads_the_wrong_place_is_marked_wrong() -> None:
    question = DEVELOPMENT[0]

    def reads_another_table() -> Script:
        yield RequestedCall(
            "ckan_api",
            {"action": "datastore_search", "params": {"resource_id": "nowhere"}},
        )
        yield RequestedCall("ckan_api", {"action": "package_list", "params": {"limit": 1}})
        return 15

    transcript = await follow(
        reads_another_table, question, build_passthrough_server, toronto_portal()
    )

    assert [call.is_error for call in transcript.calls] == [True, False]
    assert score(question, transcript, "").label == "wrong_source"


async def test_a_refused_call_of_a_designed_tool_is_passed_on_as_an_error() -> None:
    def names_no_table() -> Script:
        problem = yield RequestedCall("query_table", {"table_id": "Schools"})
        return problem.split(": ")[1]

    transcript = await follow(
        names_no_table, DEVELOPMENT[0], build_designed_server, toronto_portal()
    )

    assert [(call.is_error, call.tables_read) for call in transcript.calls] == [(True, ())]
    assert transcript.final_message == "ANSWER: table_id"


@each_condition
async def test_a_caller_may_not_call_more_often_than_a_model(condition: str) -> None:
    tool = "search_datasets" if condition == "designed" else "ckan_api"

    def calls_on_and_on() -> Script:
        while True:
            yield RequestedCall(tool, {})

    transcript = await follow(calls_on_and_on, DEVELOPMENT[0], SERVERS[condition], toronto_portal())

    assert len(transcript.calls) == CALL_LIMIT
    assert transcript.asked_past_limit


def test_every_condition_has_callers() -> None:
    assert CALLERS.keys() == SERVERS.keys()
