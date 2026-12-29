"""Check that an installed server is the one that was measured.

Usage: python -m scripts.check_installed COMMAND [ARGUMENT ...]

COMMAND starts the server over stdio, as a client does, for example the `uvx`
command in the README. It is started once, with the recorded portal. It passes
if it lists the tools that the model was given, and if it answers every call of
the scripted callers with the same text as the server in this repository.

An installation brings the newest libraries that `pyproject.toml` allows, not
those in `uv.lock`, so this also shows whether the server still works with them.
"""

import json
import os
import sys
from collections.abc import Sequence

import anyio
from mcp import Client, StdioServerParameters
from mcp.types import CallToolResult, TextContent

from ckan_reader_mcp.upstream.frozen import FrozenPortal
from ckan_reader_mcp.upstream.snapshot import Snapshot, sha256_hex
from eval.harness.agent import RESULT_CHARACTERS, offered_tools
from eval.harness.conditions import build_designed_server
from eval.harness.questions import Question, load_questions
from eval.harness.scoring import is_accepted
from eval.harness.scripted import CALLERS, SPLITS_WITH_CALLERS
from scripts.held_out_run import SNAPSHOT, frozen_settings

CONDITION = "designed"


class DifferentServerError(Exception):
    """The installed server is not the one in this repository."""


def text_of(result: CallToolResult) -> str:
    """Return what a model reads of a result."""
    return "\n".join(block.text for block in result.content if isinstance(block, TextContent))


async def is_answered(installed: Client, here: Client, question: Question) -> bool:
    """Follow the question's caller with both servers and say whether its answer is right."""
    script = CALLERS[CONDITION][question.id]()
    requested = next(script)
    while True:
        result, expected = [
            await client.call_tool(requested.tool, requested.arguments)
            for client in (installed, here)
        ]
        if (text_of(result), result.is_error) != (text_of(expected), expected.is_error):
            raise DifferentServerError(f"{question.id}: {requested.tool} gives another result")
        try:
            requested = script.send(text_of(result)[:RESULT_CHARACTERS])
        except StopIteration as finished:
            return is_accepted(question.answer, str(finished.value))


async def check(command: Sequence[str]) -> None:
    """Start the server and compare it with the one here."""
    program, *arguments = [*command, "--snapshot", str(SNAPSHOT)]
    # Without `env` the SDK passes on only a few variables, and none of uv's settings.
    server = StdioServerParameters(command=program, args=arguments, env=dict(os.environ))
    portal = FrozenPortal(Snapshot(SNAPSHOT))
    failure = None
    async with Client(server) as installed, Client(build_designed_server(portal)) as here:
        try:
            listing = json.dumps(await offered_tools(installed), sort_keys=True)
            if sha256_hex(listing.encode()) != frozen_settings(CONDITION).tools_sha256:
                raise DifferentServerError("it lists other tools than the ones that were measured")
            for split in SPLITS_WITH_CALLERS:
                asked = [each for each in load_questions(split) if each.removed is None]
                answered = [await is_answered(installed, here, each) for each in asked]
                print(f"{split}: {sum(answered)} of {len(asked)} questions answered", flush=True)
        except DifferentServerError as error:
            failure = error
    # Raised in there, it would come out inside the exception groups of the client.
    if failure is not None:
        raise failure


def main(command: Sequence[str]) -> int:
    """Check the server that a command starts."""
    if not command:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        anyio.run(check, command)
    except DifferentServerError as error:
        print(f"not the measured server: {error}", file=sys.stderr)
        return 1
    print("the installed server answers as the one in this repository")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
