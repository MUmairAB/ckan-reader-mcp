"""Nothing from the evaluator's side reaches a model.

What a model can read is the system prompt, the tools' names, descriptions and
parameters, the question, and the results of its calls. The first three are
collected here as a model gets them. Results come from the snapshot, which the
baseline passes on as it is (`test_passthrough.py`), and from the messages of
the loop, the servers and the frozen portal, which are provoked here.
"""

import ast
import json
from collections.abc import Callable

import pytest
from mcp.server import MCPServer

from ckan_reader_mcp.upstream.portal import Portal
from eval.harness.agent import (
    ARGUMENTS_NOT_NAMED,
    ARGUMENTS_TOO_DEEP,
    CALL_LIMIT,
    LIMIT_REACHED,
    NESTING_LIMIT,
    RESULT_CHARACTERS,
    Reply,
    RequestedCall,
    WatchedPortal,
    answer_without_tools,
    attempt_question,
)
from eval.harness.passthrough import MISPLACED, TOOL_NAME, build_passthrough_server
from eval.harness.questions import SPLITS, Question, load_questions
from eval.harness.scoring import NUMBER_WORDS, is_mentioned, numbers_in, plain_text
from tests.harness.fake_models import FakeModel, asks, says
from tests.support.recorded_answers import PROJECT_ROOT, toronto_portal, toronto_snapshot

pytestmark = pytest.mark.anyio
QUESTIONS = [question for split in SPLITS for question in load_questions(split)]
# Every condition with tools. A new one is added here before a model meets it.
SERVERS: dict[str, Callable[[Portal], MCPServer]] = {"passthrough": build_passthrough_server}
# The numbers the standing text may hold: limits, page sizes and offsets.
STATED_LIMITS = {0, CALL_LIMIT, 100, RESULT_CHARACTERS}
# Beside those, messages may hold the statuses of refusals, the depth allowed, a
# count of one wrong argument, and the 3 in the addresses of the portal's API.
MESSAGE_NUMBERS = STATED_LIMITS | {NESTING_LIMIT, 400, 403, 404, 409, 1, 3}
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
    assert NUMBER_WORDS.keys() & set(plain_text(standing).split()) <= {"one"}


async def test_no_message_about_a_failed_call_says_more_than_what_failed() -> None:
    nested: dict[str, object] = {}
    for _ in range(NESTING_LIMIT):
        nested = {"params": nested}
    table = QUESTIONS[0].support.table
    failing: list[tuple[str, object, str]] = [
        (TOOL_NAME, ["package_list"], ARGUMENTS_NOT_NAMED),
        (TOOL_NAME, nested, ARGUMENTS_TOO_DEEP),
        ("open_table", {}, "Unknown tool: open_table"),
        (TOOL_NAME, {"action": "package_list", "limit": 100}, f"{MISPLACED} limit"),
        (TOOL_NAME, {"params": {}}, "Field required"),
        (TOOL_NAME, {"action": "package_delete"}, "Action name not known"),
        (TOOL_NAME, {"action": "datastore_search"}, "Missing value"),
        (
            TOOL_NAME,
            {"action": "datastore_search", "params": {"resource_id": table, "sort": "x"}},
            "invalid value",
        ),
        (TOOL_NAME, {"action": "package_list"}, LIMIT_REACHED),
    ]
    assert len(failing) == CALL_LIMIT + 1
    calls = Reply(calls=tuple(RequestedCall(tool, arguments) for tool, arguments, _ in failing))
    model = FakeModel(calls, says("ANSWER: 0"))
    watched = WatchedPortal(toronto_portal())

    await attempt_question(model, "Where?", build_passthrough_server(watched), watched)

    messages = [message["content"] for message in model.conversations[-1][-len(failing) :]]
    for message, (_, _, says_so) in zip(messages, failing, strict=True):
        assert says_so in message
        # The address of the validation library's page has its version in it.
        own_words = message.partition("    For further information")[0]
        assert evaluator_material(own_words) == []
        assert {int(number) for number in numbers_in(own_words)} <= MESSAGE_NUMBERS
        assert NUMBER_WORDS.keys() & set(plain_text(own_words).split()) == set()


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
