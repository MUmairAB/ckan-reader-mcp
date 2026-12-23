"""Nothing from the evaluator's side reaches a model.

What a model can read is the system prompt, the tools' names, descriptions and
parameters, the question, and the results of its calls. The first three are
collected here as a model gets them. Results come from the snapshot and from
the servers' own messages.
"""

import ast
import json
from collections.abc import Callable

import pytest
from mcp.server import MCPServer

from ckan_reader_mcp.upstream.portal import Portal
from eval.harness.agent import (
    CALL_LIMIT,
    RESULT_CHARACTERS,
    WatchedPortal,
    answer_without_tools,
    attempt_question,
)
from eval.harness.passthrough import TOOL_NAME, build_passthrough_server
from eval.harness.questions import SPLITS, Question, load_questions
from eval.harness.scoring import is_mentioned, numbers_in
from tests.harness.fake_models import FakeModel, asks, says
from tests.support.recorded_answers import PROJECT_ROOT, toronto_portal, toronto_snapshot

pytestmark = pytest.mark.anyio
QUESTIONS = [question for split in SPLITS for question in load_questions(split)]
# Every condition with tools. A new one is added here before a model meets it.
SERVERS: dict[str, Callable[[Portal], MCPServer]] = {"passthrough": build_passthrough_server}
# The numbers the standing text may hold: limits, page sizes and offsets.
STATED_LIMITS = {0, CALL_LIMIT, 100, RESULT_CHARACTERS}
QUESTION_MARK = "<the question>"
each_server = pytest.mark.parametrize("build_server", SERVERS.values(), ids=SERVERS)


def evaluator_material(text: str) -> list[str]:
    """Return what a text holds that only the evaluator should know.

    Answers that are numbers are left to a test of their own: small numbers
    stand in many texts for other reasons.
    """
    found: set[str] = set()
    for question in QUESTIONS:
        secrets = [question.id, question.question, question.dataset, *question.support.tables]
        found.update(secret for secret in secrets if secret in text)
        if question.answer.type in ("text", "date") and is_mentioned(question.answer, text):
            found.add(str(question.answer.value))
    return sorted(found)


async def given_to_a_model(question: Question, build_server: Callable[[Portal], MCPServer]) -> str:
    """Return all a model is given before its first reply, as one text."""
    model = FakeModel(says("ANSWER: 0"))
    watched = WatchedPortal(toronto_portal())
    await attempt_question(model, question.question, build_server(watched), watched)
    return json.dumps([model.conversations[0], model.tools], ensure_ascii=False)


@pytest.mark.parametrize(
    "secret",
    ["held-07", QUESTIONS[0].question, QUESTIONS[0].dataset, QUESTIONS[0].support.table],
)
def test_evaluator_material_is_noticed(secret: str) -> None:
    assert evaluator_material(f"Beginning {secret} end") == [secret]


def test_an_answer_is_noticed_however_it_is_written() -> None:
    assert evaluator_material("such as TORONTO DOWNTOWN WEST.") == ["Toronto Downtown West"]


@each_server
async def test_all_questions_are_put_in_the_same_words(
    build_server: Callable[[Portal], MCPServer],
) -> None:
    standing = set()
    for question in QUESTIONS:
        given = await given_to_a_model(question, build_server)
        as_written = json.dumps(question.question, ensure_ascii=False)
        assert given.count(as_written) == 1
        standing.add(given.replace(as_written, QUESTION_MARK))

    (text,) = standing
    assert evaluator_material(text) == []


async def test_the_same_holds_without_tools() -> None:
    model = FakeModel(says("ANSWER: 0"))

    for question in QUESTIONS:
        await answer_without_tools(model, question.question)

    assert model.tools == []
    assert len({conversation[0]["content"] for conversation in model.conversations}) == 1
    asked = [conversation[1:] for conversation in model.conversations]
    assert asked == [[{"role": "user", "content": item.question}] for item in QUESTIONS]


@each_server
async def test_the_only_numbers_given_are_limits(
    build_server: Callable[[Portal], MCPServer],
) -> None:
    question = QUESTIONS[0]
    given = await given_to_a_model(question, build_server)

    standing = given.replace(json.dumps(question.question, ensure_ascii=False), QUESTION_MARK)

    assert {int(number) for number in numbers_in(standing)} <= STATED_LIMITS


def test_the_snapshot_holds_no_question() -> None:
    """Results can only repeat the snapshot, so they cannot name a question either."""
    snapshot = toronto_snapshot()
    identifiers = {question.id for question in QUESTIONS}
    texts = {question.question for question in QUESTIONS}

    def cells(value: object) -> set[str]:
        if isinstance(value, dict):
            return {str(key) for key in value}.union(*map(cells, value.values()))
        if isinstance(value, list):
            return set().union(*map(cells, value))
        return {str(value)}

    for table_id in snapshot.manifest.tables:
        table = snapshot.table(table_id)
        assert table is not None
        values = {str(cell) for record in table.records for cell in record}
        assert not values & (identifiers | texts)
    catalogue = json.dumps(snapshot.datasets, ensure_ascii=False)
    assert not [text for text in texts if text in catalogue]
    assert not cells(snapshot.datasets) & identifiers


@pytest.mark.parametrize(
    "path",
    [
        "eval/questions/development.json",
        "../questions/held_out.json",
        "../../../eval/questions/references/reserve.py",
        str(PROJECT_ROOT / "eval" / "questions" / "held_out.json"),
        (PROJECT_ROOT / "eval" / "questions" / "held_out.json").as_uri(),
        "manifest.json",
    ],
)
async def test_arguments_shaped_like_paths_get_refusals_only(path: str) -> None:
    calls = [
        asks(TOOL_NAME, {"action": action, "params": params})
        for action, params in [
            (path, {}),
            ("package_show", {"id": path}),
            ("resource_show", {"id": path}),
            ("datastore_info", {"id": path}),
            ("datastore_search", {"resource_id": path}),
        ]
    ]
    watched = WatchedPortal(toronto_portal())
    model = FakeModel(*calls, says("ANSWER: 0"))

    transcript = await attempt_question(model, "Where?", build_passthrough_server(watched), watched)

    assert len(transcript.calls) == len(calls)
    assert all(call.is_error for call in transcript.calls)
    results = "\n".join(call.result for call in transcript.calls).replace(path, "")
    assert evaluator_material(results) == []


def test_the_package_does_not_import_the_evaluation() -> None:
    for module in (PROJECT_ROOT / "src").rglob("*.py"):
        for node in ast.walk(ast.parse(module.read_bytes())):
            names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            assert not [name for name in names if name.split(".")[0] in ("eval", "tests")], module
