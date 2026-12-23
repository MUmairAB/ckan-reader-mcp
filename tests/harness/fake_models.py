"""Models that follow a script, for testing the agent loop without a language model."""

import copy
from collections.abc import Sequence
from typing import Any

from eval.harness.agent import Message, Reply, RequestedCall


class FakeModel:
    """Gives the replies it was made with, the last one again and again, and keeps what it saw."""

    def __init__(self, *replies: Reply) -> None:
        self._replies = replies
        self.conversations: list[list[Message]] = []
        self.tools: list[Message] = []

    async def reply(self, messages: Sequence[Message], tools: Sequence[Message]) -> Reply:
        """Return the next scripted reply."""
        self.conversations.append(copy.deepcopy(list(messages)))
        self.tools = list(tools)
        turn = min(len(self.conversations), len(self._replies)) - 1
        return self._replies[turn]


def asks(tool: str, arguments: Any = None, **more: Any) -> Reply:
    """Build a reply that asks for one tool call."""
    return Reply(calls=(RequestedCall(tool, {} if arguments is None else arguments),), **more)


def says(text: str, **more: Any) -> Reply:
    """Build a reply that is only text."""
    return Reply(content=text, **more)
