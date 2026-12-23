"""Let a model try to answer one question with the tools of one server.

The loop is the same for every condition: the same system prompt, the same
number of calls, the same room for each result. Only the server differs. It
gives the model the question's text and nothing else about the question.

A failure of the harness, the server or the model's host raises. Such an
attempt has no transcript, so it can be repeated but never scored.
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
ARGUMENTS_NOT_NAMED = "Not run: the arguments must be an object of named values."
LIMIT_REACHED = f"Not run: all {CALL_LIMIT} tool calls are used. Give your answer now."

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
    model's context. Token counts are None if the model does not report them.
    """

    content: str = ""
    calls: tuple[RequestedCall, ...] = ()
    thinking: str = ""
    ran_out_of_room: bool = False
    prompt_tokens: int | None = None
    reply_tokens: int | None = None


class Model(Protocol):
    """Whatever continues a conversation: a language model, or a script in its place.

    Messages and tool descriptions have the shape of Ollama's chat API.
    """

    async def reply(self, messages: Sequence[Message], tools: Sequence[Message]) -> Reply:
        """Return the next reply to the conversation so far."""
        ...


@dataclass
class WatchedPortal:
    """A portal that notes which tables rows were read from."""

    portal: Portal
    tables_read: list[str] = field(default_factory=list)

    async def get(self, action: str, params: Mapping[str, str]) -> PortalReply:
        """Pass a request on, and note the table if rows came back."""
        reply = await self.portal.get(action, params)
        if action == "datastore_search" and reply.status == 200:
            self.tables_read.append(params.get("id") or params["resource_id"])
        return reply


def system_prompt() -> str:
    """Return the instructions every model gets, whatever tools it has."""
    return SYSTEM_PROMPT_FILE.read_text(encoding="utf-8").format(call_limit=CALL_LIMIT).strip()


def opening_messages(question_text: str) -> list[Message]:
    """Return everything a model is told before its first reply, apart from the tools."""
    return [
        {"role": "system", "content": system_prompt()},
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
    model: Model, question_text: str, server: MCPServer, watched: WatchedPortal
) -> Transcript:
    """Let a model try to answer a question with a server's tools.

    `watched` is the portal the server reads. Both must be new for each
    attempt, so that nothing is carried over from the one before.
    """
    messages = opening_messages(question_text)
    replies: list[Reply] = []
    calls: list[ToolCall] = []
    async with Client(server) as client:
        tools = await offered_tools(client)
        names = tuple(tool["function"]["name"] for tool in tools)
        while True:
            reply = await model.reply(messages, tools)
            replies.append(reply)
            if not reply.calls or reply.ran_out_of_room or len(calls) == CALL_LIMIT:
                return _transcript(names, calls, replies)
            messages.append(_as_message(reply))
            for requested in reply.calls:
                # One reply can ask for more calls than are left. The model is
                # told so, and still has its last reply to answer in.
                result = LIMIT_REACHED
                if len(calls) < CALL_LIMIT:
                    calls.append(await _run(client, watched, requested, names))
                    result = calls[-1].result
                messages.append({"role": "tool", "content": result, "tool_name": requested.tool})


async def answer_without_tools(model: Model, question_text: str) -> Transcript:
    """Ask a model the question with no tools: one question, one reply."""
    return _transcript((), [], [await model.reply(opening_messages(question_text), [])])


def _transcript(
    names: tuple[str, ...], calls: Sequence[ToolCall], replies: Sequence[Reply]
) -> Transcript:
    last = replies[-1]
    return Transcript(
        tools=names,
        calls=tuple(calls),
        final_message=last.content,
        asked_past_limit=bool(last.calls) and len(calls) == CALL_LIMIT,
        ran_out_of_room=last.ran_out_of_room,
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
    """Make one requested call and keep what came back, as the model will see it."""
    has_named_arguments = isinstance(requested.arguments, dict)
    tables_before = len(watched.tables_read)
    if has_named_arguments:
        result = await client.call_tool(requested.tool, requested.arguments)
        text = "\n".join(block.text for block in result.content if isinstance(block, TextContent))
        is_error = bool(result.is_error)
    else:
        text, is_error = ARGUMENTS_NOT_NAMED, True
    return ToolCall(
        tool=requested.tool,
        arguments=requested.arguments,
        is_malformed=not has_named_arguments or requested.tool not in names,
        result=text[:RESULT_CHARACTERS],
        is_error=is_error,
        tables_read=tuple(watched.tables_read[tables_before:]),
    )


def _total(counts: Sequence[int | None]) -> int | None:
    """Add up token counts; the total is unknown if any count is."""
    known = [count for count in counts if count is not None]
    return sum(known) if len(known) == len(counts) else None
