"""The agent loop, driven by scripted models over a small frozen portal, through the scorer."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ckan_reader_mcp.upstream.frozen import FrozenPortal
from ckan_reader_mcp.upstream.portal import Portal, PortalReply
from ckan_reader_mcp.upstream.snapshot import Snapshot, SnapshotError
from eval.harness.agent import (
    ARGUMENTS_TOO_DEEP,
    CALL_LIMIT,
    LIMIT_REACHED,
    NESTING_LIMIT,
    RESULT_CHARACTERS,
    Model,
    Reply,
    RequestedCall,
    ServerCrashError,
    WatchedPortal,
    answer_without_tools,
    attempt_question,
    prompt_without_tools,
    system_prompt,
)
from eval.harness.questions import Answer, Question, Support
from eval.harness.scoring import Score, score
from eval.harness.transcript import Transcript
from tests.harness.fake_models import FakeModel, asks, says
from tests.support.snapshots import PLACES_TABLE, write_small_snapshot

pytestmark = pytest.mark.anyio
QUESTION = Question(
    id="test-01",
    split="development",
    category="row_lookup",
    dataset="places",
    question="How many visits did High Park have?",
    answer=Answer(type="integer", value=450),
    support=Support(table=PLACES_TABLE, rows="2", fields=("NAME", "VISITS")),
    provenance="machine_proposed",
)
READ_PLACES = asks("read_rows", {"table": PLACES_TABLE})
# A run can set its limit, so what holds for the usual one has to hold for others.
LIMITS = (CALL_LIMIT, 12, 7)


def reading_server(portal: Portal) -> MCPServer:
    """Build a server with a tool that reads a table, one that says too much and one that fails."""
    server = MCPServer("reading", log_level=None)

    @server.tool()
    async def read_rows(table: str) -> str:
        """Return a table's rows."""
        reply = await portal.get("datastore_search", {"resource_id": table})
        if reply.status != 200:
            raise ToolError("there is no such table")
        return reply.body.decode()

    @server.tool()
    def ramble() -> str:
        """Return a long text."""
        return "word " * RESULT_CHARACTERS

    @server.tool()
    def crash() -> str:
        """Fail in a way no tool should."""
        raise KeyError("a mistake in the server")

    return server


@pytest.fixture
def frozen(tmp_path: Path) -> FrozenPortal:
    write_small_snapshot(tmp_path)
    return FrozenPortal(Snapshot(tmp_path))


async def attempt(model: Model, portal: Portal, call_limit: int = CALL_LIMIT) -> Transcript:
    watched = WatchedPortal(portal)
    server = reading_server(watched)
    return await attempt_question(model, QUESTION.question, server, watched, call_limit)


async def test_a_model_that_looks_and_answers_is_right(frozen: FrozenPortal) -> None:
    model = FakeModel(READ_PLACES, says("High Park had 450.\nANSWER: 450"))

    transcript = await attempt(model, frozen)

    assert score(QUESTION, transcript, "Places") == Score(True, True, None)
    (call,) = transcript.calls
    assert "High Park" in call.result
    assert (call.is_error, call.is_malformed, call.tables_read) == (False, False, (PLACES_TABLE,))


async def test_a_model_sees_the_prompt_the_question_the_tools_and_each_result(
    frozen: FrozenPortal,
) -> None:
    first = asks("read_rows", {"table": PLACES_TABLE}, thinking="I need the rows.")
    model = FakeModel(first, says("ANSWER: 450"))

    transcript = await attempt(model, frozen)

    opening, second = model.conversations
    assert opening == [
        {"role": "system", "content": system_prompt()},
        {"role": "user", "content": QUESTION.question},
    ]
    assert second[2:] == [
        {
            "role": "assistant",
            "content": "",
            "thinking": "I need the rows.",
            "tool_calls": [
                {"function": {"name": "read_rows", "arguments": {"table": PLACES_TABLE}}}
            ],
        },
        {"role": "tool", "tool_name": "read_rows", "content": transcript.calls[0].result},
    ]
    assert [tool["function"]["name"] for tool in model.tools] == ["read_rows", "ramble", "crash"]
    assert model.tools[0]["function"]["description"] == "Return a table's rows."
    assert model.tools[0]["function"]["parameters"]["required"] == ["table"]


async def test_a_model_that_calls_a_missing_tool_gets_an_error_and_a_label(
    frozen: FrozenPortal,
) -> None:
    model = FakeModel(READ_PLACES, asks("open_table", {"id": 1}), says("ANSWER: 120"))

    transcript = await attempt(model, frozen)

    assert [call.is_malformed for call in transcript.calls] == [False, True]
    assert transcript.calls[1].is_error
    assert "open_table" in model.conversations[-1][-1]["content"]
    assert score(QUESTION, transcript, "Places").label == "malformed_tool_call"


async def test_arguments_without_names_are_not_sent(frozen: FrozenPortal) -> None:
    model = FakeModel(asks("read_rows", [PLACES_TABLE]), says("ANSWER: 120"))

    transcript = await attempt(model, frozen)

    (call,) = transcript.calls
    assert (call.is_malformed, call.is_error, call.tables_read) == (True, True, ())
    assert "object of named values" in call.result


def nested(levels: int) -> dict[str, Any]:
    """Build arguments with the given number of levels, the outermost one included."""
    inner: Any = PLACES_TABLE
    for _ in range(levels - 1):
        inner = [inner]
    return {"table": inner}


@pytest.mark.parametrize(
    ("levels", "is_malformed"),
    [(1, False), (NESTING_LIMIT, False), (NESTING_LIMIT + 1, True), (300, True)],
)
async def test_arguments_nested_too_deep_are_not_sent(
    levels: int, is_malformed: bool, frozen: FrozenPortal
) -> None:
    model = FakeModel(Reply(calls=(RequestedCall("read_rows", nested(levels)),)), says("ANSWER: 1"))

    transcript = await attempt(model, frozen)

    (call,) = transcript.calls
    assert call.is_malformed is is_malformed
    assert (call.result == ARGUMENTS_TOO_DEEP) is is_malformed


async def test_each_call_keeps_the_tables_it_read_itself(frozen: FrozenPortal) -> None:
    model = FakeModel(READ_PLACES, asks("ramble"), READ_PLACES, says("ANSWER: 450"))

    transcript = await attempt(model, frozen)

    assert [call.tables_read for call in transcript.calls] == [(PLACES_TABLE,), (), (PLACES_TABLE,)]


@pytest.mark.parametrize("call_limit", LIMITS)
async def test_a_model_that_never_stops_is_stopped(frozen: FrozenPortal, call_limit: int) -> None:
    model = FakeModel(READ_PLACES)

    transcript = await attempt(model, frozen, call_limit)

    assert len(transcript.calls) == call_limit
    assert len(model.conversations) == call_limit + 1
    assert transcript.asked_past_limit
    assert score(QUESTION, transcript, "Places").label == "step_limit"


@pytest.mark.parametrize("call_limit", LIMITS)
async def test_a_model_may_answer_after_its_last_call(
    frozen: FrozenPortal, call_limit: int
) -> None:
    model = FakeModel(*[READ_PLACES] * call_limit, says("ANSWER: 450"))

    transcript = await attempt(model, frozen, call_limit)

    assert len(transcript.calls) == call_limit
    assert score(QUESTION, transcript, "Places").is_correct


@pytest.mark.parametrize(("call_limit", "refused"), [(CALL_LIMIT, 2), (7, 3)])
async def test_calls_asked_for_together_count_one_by_one(
    frozen: FrozenPortal, call_limit: int, refused: int
) -> None:
    several = Reply(calls=(RequestedCall("read_rows", {"table": PLACES_TABLE}),) * 5)
    model = FakeModel(several, several, says("ANSWER: 450"))

    transcript = await attempt(model, frozen, call_limit)

    assert len(transcript.calls) == call_limit
    results = [message["content"] for message in model.conversations[-1][-5:]]
    refusal = LIMIT_REACHED.format(call_limit=call_limit)
    assert [result == refusal for result in results] == [False] * (5 - refused) + [True] * refused
    assert not transcript.asked_past_limit
    assert score(QUESTION, transcript, "Places").is_correct


async def test_a_refused_read_is_an_error_and_reads_nothing(frozen: FrozenPortal) -> None:
    model = FakeModel(asks("read_rows", {"table": "visits"}), says("ANSWER: 120"))

    transcript = await attempt(model, frozen)

    (call,) = transcript.calls
    assert (call.is_malformed, call.is_error, call.tables_read) == (False, True, ())
    assert score(QUESTION, transcript, "Places").label == "answered_without_looking"


async def test_a_result_longer_than_allowed_is_cut(frozen: FrozenPortal) -> None:
    model = FakeModel(asks("ramble"), says("ANSWER: 1"))

    transcript = await attempt(model, frozen)

    assert len(transcript.calls[0].result) == RESULT_CHARACTERS
    assert model.conversations[-1][-1]["content"] == transcript.calls[0].result


async def test_a_reply_that_ran_out_of_room_ends_the_attempt(frozen: FrozenPortal) -> None:
    model = FakeModel(asks("read_rows", {"table": PLACES_TABLE}, ran_out_of_room=True))

    transcript = await attempt(model, frozen)

    assert transcript.calls == ()
    assert transcript.ran_out_of_room
    assert not transcript.asked_past_limit
    assert score(QUESTION, transcript, "Places").label == "context_overflow"


async def test_tokens_are_added_up_only_if_every_reply_reports_them(frozen: FrozenPortal) -> None:
    counted = asks("ramble", prompt_tokens=100, reply_tokens=10)
    ending = says("ANSWER: 1", prompt_tokens=250, reply_tokens=5)

    known = await attempt(FakeModel(counted, ending), frozen)
    unknown = await attempt(FakeModel(counted, says("ANSWER: 1")), frozen)

    assert (known.prompt_tokens, known.reply_tokens) == (350, 15)
    assert (unknown.prompt_tokens, unknown.reply_tokens) == (None, None)


async def test_a_model_that_fails_raises_instead_of_being_scored(frozen: FrozenPortal) -> None:
    class Unreachable:
        async def reply(self, messages: object, tools: object) -> Reply:
            raise ConnectionError("the model's host does not answer")

    with pytest.raises(ConnectionError):
        await attempt(Unreachable(), frozen)


async def test_a_portal_that_fails_raises_instead_of_being_scored(frozen: FrozenPortal) -> None:
    class Damaged:
        async def get(self, action: str, params: Mapping[str, str]) -> PortalReply:
            raise SnapshotError("a table does not match its hash")

    model = FakeModel(READ_PLACES, says("ANSWER: 450"))

    with pytest.raises(SnapshotError):
        await attempt(model, Damaged())
    assert len(model.conversations) == 1


async def test_a_server_that_crashes_raises_instead_of_being_scored(frozen: FrozenPortal) -> None:
    model = FakeModel(asks("crash"), says("ANSWER: 450"))

    with pytest.raises(ServerCrashError):
        await attempt(model, frozen)
    assert len(model.conversations) == 1


async def test_without_tools_there_is_one_reply_and_nothing_looked_up() -> None:
    model = FakeModel(says("ANSWER: 100"))

    transcript = await answer_without_tools(model, QUESTION.question)

    assert len(model.conversations) == 1
    assert model.tools == []
    assert model.conversations == [
        [
            {"role": "system", "content": prompt_without_tools()},
            {"role": "user", "content": QUESTION.question},
        ]
    ]
    assert score(QUESTION, transcript, "Places").label == "answered_without_looking"


def test_without_tools_a_model_is_asked_to_answer_from_memory() -> None:
    """Told that it can make calls, a model writes some down and never tries to answer."""
    prompt = prompt_without_tools()
    parts, usual = prompt.split("\n\n"), system_prompt().split("\n\n")

    assert "You have no tools" in prompt
    assert "Answer from memory" in prompt
    assert "best guess" in prompt
    assert not {"call", "calls", "result"} & set(prompt.casefold().split())
    # What the questions are about and how an answer is written is told as with tools.
    assert (parts[0], parts[-2:]) == (usual[0], usual[-2:])
    assert parts[1].partition(". ")[0] == usual[1].partition(". ")[0]


@pytest.mark.parametrize("call_limit", LIMITS)
async def test_the_prompt_states_the_limit_the_loop_keeps(
    frozen: FrozenPortal, call_limit: int
) -> None:
    model = FakeModel(says("ANSWER: 1"))

    await attempt(model, frozen, call_limit)

    prompt = model.conversations[0][0]["content"]
    assert prompt == system_prompt(call_limit)
    assert f"at most {call_limit} tool calls" in prompt
