"""Check that an installed server is the one that was measured.

Usage: python -m scripts.check_installed COMMAND [ARGUMENT ...]

COMMAND starts the server over stdio, as a client does, for example the `uvx`
command in the README. It is started once, with the recorded portal. The
server passes if it lists the tools that the model was given, and if the
scripted callers get as far with it as `eval/results` says for this repository:
the same questions answered, with as many calls and results of the same length.

An installation brings the newest libraries that `pyproject.toml` allows, not
those in `uv.lock`, so this also shows whether the server still works with them.
"""

import json
import os
import sys
from collections.abc import Sequence
from typing import Any

import anyio
from mcp import Client, StdioServerParameters
from mcp.types import TextContent

from ckan_reader_mcp.upstream.snapshot import sha256_hex
from eval.harness.agent import RESULT_CHARACTERS, offered_tools
from eval.harness.questions import Question, load_questions
from eval.harness.scoring import is_accepted
from eval.harness.scripted import CALLERS, SPLITS_WITH_CALLERS
from scripts.held_out_run import RESULTS, SNAPSHOT, frozen_settings

CONDITION = "designed"
# What the record of a scripted question holds that can be seen from outside the server.
COMPARED = ("is_correct", "tool_calls", "tool_errors", "result_characters")


async def answer(client: Client, question: Question) -> dict[str, Any]:
    """Follow the question's caller and return what its record should say."""
    script = CALLERS[CONDITION][question.id]()
    calls = errors = characters = 0
    requested = next(script)
    while True:
        result = await client.call_tool(requested.tool, requested.arguments)
        text = "\n".join(block.text for block in result.content if isinstance(block, TextContent))
        shown = text[:RESULT_CHARACTERS]
        calls += 1
        errors += bool(result.is_error)
        characters += len(shown)
        try:
            requested = script.send(shown)
        except StopIteration as finished:
            is_correct = is_accepted(question.answer, str(finished.value))
            return dict(zip(COMPARED, (is_correct, calls, errors, characters), strict=True))


async def differences(command: Sequence[str]) -> list[str]:
    """Start the server and name everything that is not as recorded."""
    program, *arguments = [*command, "--snapshot", str(SNAPSHOT)]
    # Without `env` the SDK passes on only a few variables, and none of uv's settings.
    server = StdioServerParameters(command=program, args=arguments, env=dict(os.environ))
    async with Client(server) as client:
        listing = json.dumps(await offered_tools(client), sort_keys=True)
        if sha256_hex(listing.encode()) != frozen_settings(CONDITION).tools_sha256:
            return ["the tools it lists are not the ones that were measured"]
        found = []
        for split in SPLITS_WITH_CALLERS:
            name = f"{CONDITION}-ceiling-{split.replace('_', '-')}.json"
            record = json.loads((RESULTS / name).read_text(encoding="utf-8"))
            recorded = {each["question"]: each for each in record["results"]}
            asked = [each for each in load_questions(split) if each.id in recorded]
            answered = 0
            for question in asked:
                seen = await answer(client, question)
                answered += seen["is_correct"]
                found += [
                    f"{question.id}: {key} is {seen[key]}, not {recorded[question.id][key]}"
                    for key in COMPARED
                    if seen[key] != recorded[question.id][key]
                ]
            print(f"{split}: {answered} of {len(asked)} questions answered", flush=True)
    return found


def main(command: Sequence[str]) -> int:
    """Check the server that a command starts."""
    if not command:
        print(__doc__, file=sys.stderr)
        return 2
    if found := anyio.run(differences, command):
        print("not the measured server:", *found, sep="\n  ", file=sys.stderr)
        return 1
    print("the installed server is the measured one")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
