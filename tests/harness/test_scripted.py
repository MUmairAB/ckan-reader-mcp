"""The scripted callers answer the development questions, using only what they were shown."""

import ast
import inspect
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from eval.callers import passthrough
from eval.harness.agent import CALL_LIMIT, RequestedCall
from eval.harness.passthrough import build_passthrough_server
from eval.harness.questions import Question, load_questions
from eval.harness.scoring import plain_text, score
from eval.harness.scripted import Script, follow, result_file
from eval.harness.transcript import Transcript
from tests.support.recorded_answers import PROJECT_ROOT, SNAPSHOT_DIRECTORY, toronto_portal

pytestmark = pytest.mark.anyio
RESULT_FILE = PROJECT_ROOT / "eval" / "results" / "passthrough-ceiling-development.json"
DEVELOPMENT = load_questions("development")
each_question = pytest.mark.parametrize("question", DEVELOPMENT, ids=lambda question: question.id)
PAGE_SIZES = {"150", "200"}
# Values a caller writes in the table's own form, which its first look showed.
REWRITTEN = {"2011-09-19T00:00:00": "19 September 2011", "2015-06": "June 2015"}


async def followed(question: Question) -> Transcript:
    caller = passthrough.CALLERS[question.id]
    return await follow(caller, question, build_passthrough_server, toronto_portal())


def test_only_development_questions_have_a_caller() -> None:
    assert set(passthrough.CALLERS) == {question.id for question in DEVELOPMENT}


def test_the_committed_result_is_what_the_callers_reach() -> None:
    assert RESULT_FILE.read_bytes() == result_file(SNAPSHOT_DIRECTORY)


def names_used(params: dict[str, Any]) -> Iterator[str]:
    """Yield the datasets, tables and columns a call names."""
    yield from (params[key] for key in ("id", "resource_id") if key in params)
    if "resource_id" in params:
        yield from params.get("filters", {})
        yield from params["q"] if isinstance(params.get("q"), dict) else ()
        yield from filter(None, params.get("fields", "").split(","))
        yield from filter(None, [params.get("sort", "").removesuffix(" desc")])


@each_question
async def test_a_caller_names_only_what_it_was_shown(question: Question) -> None:
    transcript = await followed(question)

    assert 0 < len(transcript.calls) <= CALL_LIMIT
    shown = ""
    for call in transcript.calls:
        params = call.arguments["params"]
        for name in names_used(params):
            assert json.dumps(name) in shown or f"/datastore/dump/{name}" in shown
        for value in params.get("filters", {}).values():
            assert str(REWRITTEN.get(value, value)) in question.question + shown
        shown += call.result


def test_no_answer_is_written_down_in_a_caller() -> None:
    """Every answer is read or worked out from results, so none stands in the source."""
    source = Path(passthrough.__file__).read_bytes()
    written = {
        plain_text(str(node.value))
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant)
    }

    for question in DEVELOPMENT:
        spellings = (str(question.answer.value), *question.answer.forms)
        assert not written & {plain_text(spelling) for spelling in spellings}


@each_question
def test_a_caller_starts_only_from_what_the_question_says(question: Question) -> None:
    """The years, dates and codes written into a caller stand in its question."""
    source = ast.parse(inspect.getsource(passthrough.CALLERS[question.id]))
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
