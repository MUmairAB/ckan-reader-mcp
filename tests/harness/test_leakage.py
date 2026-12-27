"""Nothing from the evaluator's side reaches a model.

What a model can read is the system prompt, the tools' names, descriptions and
parameters, the question, and the results of its calls. The first three are
collected here as a model gets them. Results come from the snapshot, which the
baseline passes on as it is (`test_passthrough.py`), and from the messages of
the loop, the servers and the frozen portal, which are provoked here.
"""

import ast
import json
from collections.abc import Sequence
from itertools import batched

import pytest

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
from eval.harness.conditions import SERVERS
from eval.harness.passthrough import GIVEN_TWICE, NO_ACTION, NOT_AN_OBJECT, TOOL_NAME
from eval.harness.questions import SPLITS, Question, load_questions
from eval.harness.scoring import NUMBER_WORDS, is_mentioned, numbers_in, plain_text
from eval.harness.transcript import ToolCall
from tests.harness.fake_models import FakeModel, says
from tests.support.recorded_answers import PROJECT_ROOT, toronto_portal, toronto_snapshot

pytestmark = pytest.mark.anyio
QUESTIONS = [question for split in SPLITS for question in load_questions(split)]
TABLE = QUESTIONS[0].support.tables[0]
QUESTION_MARK = "<the question>"
# The numbers the standing text of any condition may hold.
LOOP_LIMITS = {0, CALL_LIMIT, RESULT_CHARACTERS}
# Those of each condition's tools: page sizes, defaults and bounds. The baseline's
# examples ask for one row and for a few datasets.
STATED_LIMITS = {
    "designed": LOOP_LIMITS | {1, 5, 10, 50, 100_000},
    "passthrough": LOOP_LIMITS | {1, 3, 100},
}
# Beside those, messages may hold the depth allowed, and for the designed tools
# the longest text, the length of a table's ID and the highest offset; for the
# baseline the statuses of refusals. The 3 also stands in the addresses of the
# portal's API.
MESSAGE_NUMBERS = {
    "designed": STATED_LIMITS["designed"] | {NESTING_LIMIT, 200, 36, 10_000_000},
    "passthrough": STATED_LIMITS["passthrough"] | {NESTING_LIMIT, 400, 403, 404, 409},
}
# Calls that fail, each with a part of the message about it.
FAILING_CALLS: dict[str, list[tuple[str, object, str]]] = {
    "designed": [
        ("search_datasets", ["schools"], ARGUMENTS_NOT_NAMED),
        ("search_table", {}, "Unknown tool: search_table. This server has: search_datasets, "),
        ("search_datasets", {}, "query: is needed"),
        ("search_datasets", {"query": "schools", "rows": 5}, "rows: this tool has no argument"),
        ("search_datasets", {"query": "schools", "limit": 11}, "from 1 to 10"),
        ("search_datasets", {"query": "schools", "offset": -1}, "from 0 to 10,000,000"),
        ("search_datasets", {"query": "schools", "portal": "ottawa"}, "must be one of: toronto"),
        ("search_datasets", {"query": "schools " * 100}, "at most 200 characters"),
        ("get_dataset", {"dataset_id": "Schools of the city"}, "not a title"),
        ("get_dataset", {"dataset_id": "no-such-dataset"}, "no dataset with this ID"),
        ("describe_table", {"table_id": "Schools"}, "36 characters long"),
        ("describe_table", {"table_id": "0" * 8 + TABLE[8:]}, "no queryable table with this ID"),
        ("query_table", {"table_id": TABLE, "limit": 51}, "from 0 to 50"),
        ("query_table", {"table_id": TABLE, "columns": ["x"]}, "no column with that name"),
        ("query_table", {"table_id": TABLE, "sort_by": "x"}, "no column with that name"),
        ("query_table", {"table_id": TABLE, "filters": {"x": 1}}, "no column with that name"),
        ("query_table", {"table_id": TABLE, "filters": "x"}, "at most 10 columns"),
        ("query_table", {"table_id": TABLE, "descending": "perhaps"}, "must be true or false"),
        ("aggregate_table", {"table_id": TABLE, "operation": "median"}, "must be one of: count"),
        ("aggregate_table", {"table_id": TABLE, "operation": "sum"}, "is needed for sum"),
        (
            "aggregate_table",
            {"table_id": TABLE, "operation": "count", "group_by": "x"},
            "no column with that name",
        ),
    ],
    "passthrough": [
        (TOOL_NAME, ["package_list"], ARGUMENTS_NOT_NAMED),
        ("open_table", {}, f"Unknown tool: open_table. This server has: {TOOL_NAME}."),
        (
            TOOL_NAME,
            {"action": "package_list", "params": {"limit": 1}, "limit": 100},
            f"{GIVEN_TWICE} limit",
        ),
        (TOOL_NAME, {"params": {}}, NO_ACTION),
        (TOOL_NAME, {"action": "package_list", "params": "{limit}"}, NOT_AN_OBJECT),
        (TOOL_NAME, {"action": "package_delete"}, "Action name not known"),
        (TOOL_NAME, {"action": "datastore_search"}, "Missing value"),
        (
            TOOL_NAME,
            {"action": "datastore_search", "params": {"resource_id": TABLE, "sort": "x"}},
            "invalid value",
        ),
    ],
}
each_condition = pytest.mark.parametrize("condition", SERVERS)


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


async def given_to_a_model(question: Question, condition: str) -> str:
    """Return all a model is given before its first reply, as one text."""
    model = FakeModel(says("ANSWER: 0"))
    watched = WatchedPortal(toronto_portal())
    await attempt_question(model, question.question, SERVERS[condition](watched), watched)
    return json.dumps([model.conversations[0], model.tools], ensure_ascii=False)


@pytest.mark.parametrize(
    "secret",
    ["held-07", QUESTIONS[0].question, QUESTIONS[0].dataset, QUESTIONS[0].support.table],
)
def test_evaluator_material_is_noticed(secret: str) -> None:
    assert evaluator_material(f"Beginning {secret} end") == [secret]


def test_an_answer_is_noticed_however_it_is_written() -> None:
    assert evaluator_material("such as TORONTO DOWNTOWN WEST.") == ["Toronto Downtown West"]


@each_condition
async def test_all_questions_are_put_in_the_same_words(condition: str) -> None:
    standing = set()
    for question in QUESTIONS:
        given = await given_to_a_model(question, condition)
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
    (prompt,) = {conversation[0]["content"] for conversation in model.conversations}
    assert evaluator_material(prompt) == []
    assert not list(numbers_in(prompt))
    assert not NUMBER_WORDS.keys() & set(plain_text(prompt).split()) - {"one"}
    asked = [conversation[1:] for conversation in model.conversations]
    assert asked == [[{"role": "user", "content": item.question}] for item in QUESTIONS]


@each_condition
async def test_the_only_numbers_given_are_limits(condition: str) -> None:
    question = QUESTIONS[0]
    given = await given_to_a_model(question, condition)

    standing = given.replace(json.dumps(question.question, ensure_ascii=False), QUESTION_MARK)

    assert {int(number) for number in numbers_in(standing)} <= STATED_LIMITS[condition]
    assert NUMBER_WORDS.keys() & set(plain_text(standing).split()) <= {"one"}


async def results_of(condition: str, calls: Sequence[tuple[str, object]]) -> list[ToolCall]:
    """Make calls through the loop, as many at a time as a model may make."""
    made: list[ToolCall] = []
    for some in batched(calls, CALL_LIMIT):
        asked = Reply(calls=tuple(RequestedCall(tool, arguments) for tool, arguments in some))
        watched = WatchedPortal(toronto_portal())
        model = FakeModel(asked, says("ANSWER: 0"))
        transcript = await attempt_question(model, "Where?", SERVERS[condition](watched), watched)
        made.extend(transcript.calls)
    return made


def nothing_but_what_failed(condition: str, message: str) -> None:
    """Fail if a message holds evaluator's material or a number that is no limit."""
    # The address of the validation library's page has its version in it.
    own_words = message.partition("    For further information")[0]
    assert evaluator_material(own_words) == []
    assert {int(number) for number in numbers_in(own_words)} <= MESSAGE_NUMBERS[condition]
    assert NUMBER_WORDS.keys() & set(plain_text(own_words).split()) <= {"one"}


@each_condition
async def test_no_message_about_a_failed_call_says_more_than_what_failed(condition: str) -> None:
    nested: dict[str, object] = {}
    for _ in range(NESTING_LIMIT):
        nested = {"params": nested}
    tool = FAILING_CALLS[condition][0][0]
    failing = [*FAILING_CALLS[condition], (tool, nested, ARGUMENTS_TOO_DEEP)]

    results = await results_of(condition, [(tool, given) for tool, given, _ in failing])

    for call, (_, _, says_so) in zip(results, failing, strict=True):
        assert call.is_error
        assert says_so in call.result
        nothing_but_what_failed(condition, call.result)


@each_condition
async def test_the_message_after_the_last_call_says_only_that(condition: str) -> None:
    tool = FAILING_CALLS[condition][0][0]
    calls = Reply(calls=(RequestedCall(tool, {}),) * (CALL_LIMIT + 1))
    model = FakeModel(calls, says("ANSWER: 0"))
    watched = WatchedPortal(toronto_portal())

    await attempt_question(model, "Where?", SERVERS[condition](watched), watched)

    message = model.conversations[-1][-1]["content"]
    assert LIMIT_REACHED.format(call_limit=CALL_LIMIT) in message
    nothing_but_what_failed(condition, message)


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


@each_condition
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
async def test_arguments_shaped_like_paths_get_refusals_only(path: str, condition: str) -> None:
    calls: dict[str, list[tuple[str, object]]] = {
        "designed": [
            (path, {}),
            ("search_datasets", {"query": "schools", "portal": path}),
            ("get_dataset", {"dataset_id": path}),
            ("describe_table", {"table_id": path}),
            ("query_table", {"table_id": path}),
            ("query_table", {"table_id": TABLE, "filters": {path: path}}),
            ("query_table", {"table_id": TABLE, "columns": [path]}),
            ("query_table", {"table_id": TABLE, "sort_by": path}),
            ("aggregate_table", {"table_id": path, "operation": "count"}),
            ("aggregate_table", {"table_id": TABLE, "operation": path}),
            ("aggregate_table", {"table_id": TABLE, "operation": "sum", "column": path}),
        ],
        "passthrough": [
            (TOOL_NAME, {"action": action, "params": params})
            for action, params in [
                (path, {}),
                ("package_show", {"id": path}),
                ("resource_show", {"id": path}),
                ("datastore_info", {"id": path}),
                ("datastore_search", {"resource_id": path}),
            ]
        ],
    }

    results = await results_of(condition, calls[condition])

    assert len(results) == len(calls[condition])
    assert all(call.is_error for call in results)
    answered = "\n".join(call.result for call in results).replace(path, "")
    assert evaluator_material(answered) == []


@pytest.mark.parametrize("path", ["../questions/held_out.json", "eval/questions/reserve.json"])
async def test_a_path_in_a_search_is_a_text_like_any_other(path: str) -> None:
    """Its words may be found in the catalogue, but no file is opened."""
    results = await results_of(
        "designed",
        [
            ("search_datasets", {"query": path}),
            ("query_table", {"table_id": TABLE, "search": path}),
        ],
    )

    assert not any(call.is_error for call in results)
    answered = "\n".join(call.result for call in results)
    assert not [item.id for item in QUESTIONS if item.id in answered or item.question in answered]


def test_the_package_does_not_import_the_evaluation() -> None:
    for module in (PROJECT_ROOT / "src").rglob("*.py"):
        for node in ast.walk(ast.parse(module.read_bytes())):
            names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            assert not [name for name in names if name.split(".")[0] in ("eval", "tests")], module
