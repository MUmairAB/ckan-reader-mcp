"""Let a model try to answer one question with the tools of one server.

The loop is the same for both sets of tools: the same system prompt, the same
number of calls, the same room for each result. Only the server differs. It
gives the model the question's text and nothing else about the question.
Without tools there is one reply, and the prompt asks for it from memory.

A failure of the harness, the portal, the server or the model's host raises.
Such an attempt has no transcript, so it can be repeated but never scored.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from mcp import Client
from mcp.server import MCPServer
from mcp.types import TextContent

from ckan_reader_mcp.upstream.portal import Portal, PortalReply
from eval.harness.transcript import ToolCall, Transcript

CALL_LIMIT = 8
# What a model sees of one result. Servers keep to it themselves and say what
# they cut; the loop enforces it, so that it holds for error messages as well.
RESULT_CHARACTERS = 4_000
SYSTEM_PROMPT_FILE = Path(__file__).with_name("system_prompt.md")
PROMPT_WITHOUT_TOOLS_FILE = Path(__file__).with_name("system_prompt_without_tools.md")
# The deepest arguments that mean anything here have four levels. The SDK fails
# on its own somewhere between 250 and 300.
NESTING_LIMIT = 20
ARGUMENTS_NOT_NAMED = "Not run: the arguments must be an object of named values."
ARGUMENTS_TOO_DEEP = f"Not run: the arguments are nested more than {NESTING_LIMIT} levels deep."
LIMIT_REACHED = "Not run: all {call_limit} tool calls are used. Give your answer now."

type Message = dict[str, Any]


@dataclass(frozen=True)
class RequestedCall:
    """A tool call as a model asked for it, checked by nobody yet."""

    tool: str
    arguments: Any


@dataclass(frozen=True)
class Reply:
    """One reply of a model.

    `ran_out_of_room` says that the conversation or this reply did not fit the
    model's context, and `has_unreadable_call` that the model's host could make
    nothing of a tool call in it; `host_said` is what the host gave as the
    reason. Token counts are None if the model does not report them.
    """

    content: str = ""
    calls: tuple[RequestedCall, ...] = ()
    thinking: str = ""
    ran_out_of_room: bool = False
    has_unreadable_call: bool = False
    host_said: str = ""
    prompt_tokens: int | None = None
    reply_tokens: int | None = None


class Model(Protocol):
    """Whatever continues a conversation: a language model, or a script in its place.

    Messages and tool descriptions have the shape of Ollama's chat API.
    """

    async def reply(self, messages: Sequence[Message], tools: Sequence[Message]) -> Reply:
        """Return the next reply to the conversation so far."""
        ...


class ServerCrashError(Exception):
    """A tool failed in a way its server did not foresee."""


@dataclass
class WatchedPortal:
    """A portal that notes which tables were read, and whether it failed itself.

    A server turns whatever goes wrong inside a tool into a result for the
    model. The failure is kept here so that the loop can still stop for it.
    """

    portal: Portal
    tables_read: list[str] = field(default_factory=list)
    failure: Exception | None = None

    async def get(self, action: str, params: Mapping[str, str]) -> PortalReply:
        """Pass a request on, and note the table if its rows were searched, even only to count."""
        try:
            reply = await self.portal.get(action, params)
        except Exception as error:
            self.failure = error
            raise
        if action == "datastore_search" and reply.status == 200:
            self.tables_read.append(params.get("id") or params["resource_id"])
        return reply


def system_prompt(call_limit: int = CALL_LIMIT) -> str:
    """Return the instructions every model gets, whichever set of tools it has."""
    return SYSTEM_PROMPT_FILE.read_text(encoding="utf-8").format(call_limit=call_limit).strip()


def prompt_without_tools() -> str:
    """Return the instructions a model gets when it has no tools."""
    return PROMPT_WITHOUT_TOOLS_FILE.read_text(encoding="utf-8").strip()


def opening_messages(question_text: str, prompt: str) -> list[Message]:
    """Return everything a model is told before its first reply, apart from the tools."""
    return [
        {"role": "system", "content": prompt},
        {"role": "user", "content": question_text},
    ]


async def offered_tools(client: Client) -> list[Message]:
    """Describe a server's tools the way a model's host takes them."""
    listing = await client.list_tools()
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or "",
                "parameters": tool.input_schema,
            },
        }
        for tool in listing.tools
    ]


async def attempt_question(
    model: Model,
    question_text: str,
    server: MCPServer,
    watched: WatchedPortal,
    call_limit: int = CALL_LIMIT,
) -> Transcript:
    """Let a model try to answer a question with a server's tools.

    `watched` is the portal the server reads. Both must be new for each
    attempt, so that nothing is carried over from the one before.
    """
    async with Client(server) as client:
        try:
            return await _converse(model, question_text, client, watched, call_limit)
        except Exception as error:
            failure = error
    # Raised in there, it would come out inside the exception groups of the client.
    raise failure


async def _converse(
    model: Model, question_text: str, client: Client, watched: WatchedPortal, call_limit: int
) -> Transcript:
    """Pass replies and results back and forth until the model stops calling tools."""
    messages = opening_messages(question_text, system_prompt(call_limit))
    replies: list[Reply] = []
    calls: list[ToolCall] = []
    tools = await offered_tools(client)
    names = tuple(tool["function"]["name"] for tool in tools)
    while True:
        reply = await model.reply(messages, tools)
        replies.append(reply)
        if not reply.calls or reply.ran_out_of_room or len(calls) == call_limit:
            return _transcript(names, calls, replies, call_limit)
        messages.append(_as_message(reply))
        for requested in reply.calls:
            # One reply can ask for more calls than are left. The model is
            # told so, and still has its last reply to answer in.
            result = LIMIT_REACHED.format(call_limit=call_limit)
            if len(calls) < call_limit:
                calls.append(await _run(client, watched, requested, names))
                result = calls[-1].result
            messages.append({"role": "tool", "content": result, "tool_name": requested.tool})


async def answer_without_tools(model: Model, question_text: str) -> Transcript:
    """Ask a model the question with no tools: one question, one reply from memory."""
    reply = await model.reply(opening_messages(question_text, prompt_without_tools()), [])
    return _transcript((), [], [reply], CALL_LIMIT)


def _transcript(
    names: tuple[str, ...], calls: Sequence[ToolCall], replies: Sequence[Reply], call_limit: int
) -> Transcript:
    last = replies[-1]
    return Transcript(
        tools=names,
        calls=tuple(calls),
        final_message=last.content,
        asked_past_limit=bool(last.calls) and len(calls) == call_limit,
        ran_out_of_room=last.ran_out_of_room,
        ended_in_unreadable_call=last.has_unreadable_call,
        prompt_tokens=_total([reply.prompt_tokens for reply in replies]),
        reply_tokens=_total([reply.reply_tokens for reply in replies]),
    )


def _as_message(reply: Reply) -> Message:
    """Write a reply the way the conversation carries it on."""
    requested = [
        {"function": {"name": call.tool, "arguments": call.arguments}} for call in reply.calls
    ]
    message: Message = {"role": "assistant", "content": reply.content, "tool_calls": requested}
    return message | ({"thinking": reply.thinking} if reply.thinking else {})


async def _run(
    client: Client, watched: WatchedPortal, requested: RequestedCall, names: Sequence[str]
) -> ToolCall:
    """Make one requested call and keep what came back, as the model will see it.

    Raises what the portal raised, or `ServerCrashError`: neither is the model's doing.
    """
    tables_before = len(watched.tables_read)
    text = _problem_with(requested.arguments)
    is_unusable = is_error = text != ""
    if not is_unusable:
        result = await client.call_tool(requested.tool, requested.arguments)
        text = "\n".join(block.text for block in result.content if isinstance(block, TextContent))
        is_error = bool(result.is_error)
        if watched.failure is not None:
            raise watched.failure
        # The SDK's whole message for a crash. A refusal says more after the name.
        if is_error and text == f"Error executing tool {requested.tool}":
            raise ServerCrashError(f"the tool {requested.tool} crashed; its server logged why")
    return ToolCall(
        tool=requested.tool,
        arguments=requested.arguments,
        is_malformed=is_unusable or requested.tool not in names,
        result=text[:RESULT_CHARACTERS],
        is_error=is_error,
        tables_read=tuple(watched.tables_read[tables_before:]),
    )


def _problem_with(arguments: Any) -> str:
    """Return why a tool cannot be called with these arguments; empty if it can."""
    if not isinstance(arguments, dict):
        return ARGUMENTS_NOT_NAMED
    level: list[Any] = [arguments]
    for _ in range(NESTING_LIMIT):
        inside = [value for value in level if isinstance(value, dict | list)]
        level = [
            item
            for value in inside
            for item in (value.values() if isinstance(value, dict) else value)
        ]
    return ARGUMENTS_TOO_DEEP if any(isinstance(value, dict | list) for value in level) else ""


def _total(counts: Sequence[int | None]) -> int | None:
    """Add up token counts; the total is unknown if any count is."""
    known = [count for count in counts if count is not None]
    return sum(known) if len(known) == len(counts) else None
