"""What is kept of one attempt to answer a question.

The agent loop writes it and the scorer reads it. It holds nothing from the
evaluator's side: no question ID and no reference answer.
"""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ToolCall:
    """One call a model made and what it got back.

    `arguments` are kept as the model wrote them. A call is malformed if it
    names a tool that was not offered, or if its arguments are not a set of
    named values or are nested too deep to send. `tables_read` holds the tables
    whose rows the portal searched for the call, a mere count included. It is
    seen at the portal and not taken from the arguments, so that it means the
    same for every set of tools.
    """

    tool: str
    arguments: Any
    is_malformed: bool
    result: str
    is_error: bool
    tables_read: tuple[str, ...] = ()


@dataclass(frozen=True)
class Transcript:
    """One attempt: the tools offered, the calls made, and the text it ended with.

    `final_message` is the text of the model's last reply. `asked_past_limit`
    says that this reply asked for another call after the last one allowed, and
    `ran_out_of_room` that the conversation or a reply was longer than the
    model's context. `ended_in_unreadable_call` says that the last reply held a
    tool call the model's host could not read. Token counts are totals over all
    replies, or None if the model does not report them.
    """

    tools: tuple[str, ...]
    calls: tuple[ToolCall, ...]
    final_message: str
    asked_past_limit: bool = False
    ran_out_of_room: bool = False
    ended_in_unreadable_call: bool = False
    prompt_tokens: int | None = None
    reply_tokens: int | None = None
