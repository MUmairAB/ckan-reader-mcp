"""The conditions that are compared: two sets of tools, each a server over one portal, and none.

A model meets no other server than these, and the leakage tests go through
this list.
"""

import hashlib
import json
from collections.abc import Callable, Mapping

from mcp import Client
from mcp.server import MCPServer

from ckan_reader_mcp.config import TORONTO
from ckan_reader_mcp.server import build_server
from ckan_reader_mcp.upstream.ckan import CkanClient
from ckan_reader_mcp.upstream.portal import Portal
from eval.harness.agent import (
    CALL_LIMIT,
    Model,
    WatchedPortal,
    answer_without_tools,
    attempt_question,
    offered_tools,
    prompt_without_tools,
    system_prompt,
)
from eval.harness.passthrough import build_passthrough_server
from eval.harness.transcript import Transcript

type BuildServer = Callable[[Portal], MCPServer]


def build_designed_server(portal: Portal) -> MCPServer:
    """Create the published server over a portal, as `--snapshot` starts it.

    Answers are not kept between calls, so that every table a call reads is
    seen at the portal.
    """
    return build_server({TORONTO.key: CkanClient(TORONTO, portal)})


SERVERS: Mapping[str, BuildServer] = {
    "designed": build_designed_server,
    "passthrough": build_passthrough_server,
}
NO_TOOLS = "no_tools"
CONDITIONS = (*SERVERS, NO_TOOLS)


def prompt_for(condition: str, call_limit: int = CALL_LIMIT) -> str:
    """Return the system prompt of a condition: the same one for both sets of tools."""
    return prompt_without_tools() if condition == NO_TOOLS else system_prompt(call_limit)


async def attempt(
    condition: str,
    model: Model,
    question_text: str,
    portal: Portal,
    call_limit: int = CALL_LIMIT,
) -> Transcript:
    """Let a model try to answer a question under a condition, with nothing left from before."""
    if condition == NO_TOOLS:
        return await answer_without_tools(model, question_text)
    watched = WatchedPortal(portal)
    server = SERVERS[condition](watched)
    return await attempt_question(model, question_text, server, watched, call_limit)


async def tools_sha256(condition: str, portal: Portal) -> str:
    """Return a hash of the tools a model is offered: names, descriptions and parameters."""
    tools = []
    if condition != NO_TOOLS:
        async with Client(SERVERS[condition](portal)) as client:
            tools = await offered_tools(client)
    return hashlib.sha256(json.dumps(tools, sort_keys=True).encode()).hexdigest()
