"""Find out what a set of tools can answer at all, with scripts in place of a model.

Usage: python -m eval.harness.scripted --condition CONDITION --snapshot DIRECTORY --out FILE

A scripted caller makes the calls a careful person would make for one question
and reads its answer out of the results. It has the same number of calls and
the same room for each result as a model, and gets the same score. The
baseline's callers go through the loop a model goes through. Those of the
designed tools call the functions behind the tools directly.

The number of questions answered this way is a condition's ceiling: it says
what the tools allow, not what a model manages with them.

Development questions only. Callers for the other splits are written after the
tools are frozen.
"""

import argparse
import asyncio
import json
import sys
from collections.abc import Awaitable, Callable, Generator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp.server import MCPServer
from pydantic import BaseModel

from ckan_reader_mcp.aggregate import aggregate_table
from ckan_reader_mcp.catalog import get_dataset, search_datasets
from ckan_reader_mcp.config import TORONTO
from ckan_reader_mcp.errors import ReaderError
from ckan_reader_mcp.tables import describe_table, query_table
from ckan_reader_mcp.upstream.ckan import CkanClient
from ckan_reader_mcp.upstream.frozen import FrozenPortal
from ckan_reader_mcp.upstream.portal import Portal
from ckan_reader_mcp.upstream.snapshot import MANIFEST_FILE, Snapshot, sha256_hex
from eval.callers import designed, passthrough
from eval.harness.agent import (
    CALL_LIMIT,
    RESULT_CHARACTERS,
    Message,
    Reply,
    RequestedCall,
    WatchedPortal,
    attempt_question,
)
from eval.harness.passthrough import build_passthrough_server
from eval.harness.questions import Question, load_questions, question_set_sha256
from eval.harness.scoring import Score, score
from eval.harness.transcript import ToolCall, Transcript

type Script = Generator[RequestedCall, str, Any]
type Caller = Callable[[], Script]
type Attempt = Callable[[Caller, Question, Portal], Awaitable[Transcript]]

# The functions behind the designed tools, by the name each tool will have.
FUNCTIONS: Mapping[str, Callable[..., Awaitable[BaseModel]]] = {
    "search_datasets": search_datasets,
    "get_dataset": get_dataset,
    "describe_table": describe_table,
    "query_table": query_table,
    "aggregate_table": aggregate_table,
}


class ScriptedModel:
    """Follows a caller: makes the calls it yields, sends back results, says what it returns."""

    def __init__(self, caller: Caller) -> None:
        self._script = caller()

    async def reply(self, messages: Sequence[Message], tools: Sequence[Message]) -> Reply:
        """Return the script's next call, or its answer once it is done."""
        last = messages[-1]
        try:
            if last["role"] == "tool":
                return Reply(calls=(self._script.send(last["content"]),))
            return Reply(calls=(next(self._script),))
        except StopIteration as finished:
            return Reply(content=f"ANSWER: {finished.value}")


async def follow(
    caller: Caller,
    question: Question,
    build_server: Callable[[Portal], MCPServer],
    portal: Portal,
) -> Transcript:
    """Run one caller through the loop a model goes through."""
    watched = WatchedPortal(portal)
    model = ScriptedModel(caller)
    return await attempt_question(model, question.question, build_server(watched), watched)


async def follow_through_functions(
    caller: Caller, _question: Question, portal: Portal
) -> Transcript:
    """Run one caller against the functions behind the designed tools.

    Results and errors are the texts a client would get, and a call past the
    limit is a mistake in the caller.
    """
    watched = WatchedPortal(portal)
    client = CkanClient(TORONTO, watched)
    calls: list[ToolCall] = []
    script = caller()
    try:
        requested = next(script)
        while True:
            if len(calls) == CALL_LIMIT:
                raise RuntimeError("the caller makes more calls than a model may")
            calls.append(await _call_function(client, watched, requested))
            requested = script.send(calls[-1].result)
    except StopIteration as finished:
        answer = f"ANSWER: {finished.value}"
    return Transcript(tools=tuple(FUNCTIONS), calls=tuple(calls), final_message=answer)


async def _call_function(
    client: CkanClient, watched: WatchedPortal, requested: RequestedCall
) -> ToolCall:
    """Make one call and keep what came back."""
    tables_before = len(watched.tables_read)
    try:
        text = (await FUNCTIONS[requested.tool](client, **requested.arguments)).model_dump_json()
        is_error = False
    except ReaderError as error:
        text, is_error = str(error), True
    return ToolCall(
        tool=requested.tool,
        arguments=requested.arguments,
        is_malformed=False,
        result=text[:RESULT_CHARACTERS],
        is_error=is_error,
        tables_read=tuple(watched.tables_read[tables_before:]),
    )


async def follow_through_baseline(caller: Caller, question: Question, portal: Portal) -> Transcript:
    """Run one caller against the baseline's server."""
    return await follow(caller, question, build_passthrough_server, portal)


@dataclass(frozen=True)
class Condition:
    """A set of tools to measure: the callers written for it and how they are run."""

    callers: Mapping[str, Caller]
    attempt: Attempt


CONDITIONS = {
    "passthrough": Condition(passthrough.CALLERS, follow_through_baseline),
    "designed": Condition(designed.CALLERS, follow_through_functions),
}


def summary(question: Question, transcript: Transcript, result: Score) -> dict[str, Any]:
    """Return what the result file says about one question."""
    return {
        "question": question.id,
        "category": question.category,
        "is_correct": result.is_correct,
        "label": result.label,
        "tool_calls": len(transcript.calls),
        "tool_errors": sum(call.is_error for call in transcript.calls),
        "result_characters": sum(len(call.result) for call in transcript.calls),
    }


async def measure_ceiling(condition: Condition, snapshot: Snapshot) -> list[dict[str, Any]]:
    """Run the callers of every development question and score them."""
    portal = FrozenPortal(snapshot)
    titles = {dataset["name"]: dataset["title"] for dataset in snapshot.datasets}
    results = []
    for question in load_questions("development"):
        if question.removed is not None:
            continue
        transcript = await condition.attempt(condition.callers[question.id], question, portal)
        result = score(question, transcript, titles[question.dataset])
        results.append(summary(question, transcript, result))
    return results


def result_file(condition: str, snapshot_directory: Path) -> bytes:
    """Return the content of the file that records a condition's ceiling."""
    questions = asyncio.run(measure_ceiling(CONDITIONS[condition], Snapshot(snapshot_directory)))
    content = {
        "condition": condition,
        "caller": "scripted",
        "split": "development",
        "question_set_sha256": question_set_sha256("development"),
        "snapshot_manifest_sha256": sha256_hex((snapshot_directory / MANIFEST_FILE).read_bytes()),
        "call_limit": CALL_LIMIT,
        "characters_per_result": RESULT_CHARACTERS,
        "questions": len(questions),
        "answered": sum(question["is_correct"] for question in questions),
        "results": questions,
    }
    return json.dumps(content, indent=1).encode() + b"\n"


def main() -> int:
    """Measure a condition's ceiling and write it down."""
    parser = argparse.ArgumentParser(description="Run the scripted callers.")
    parser.add_argument("--condition", choices=CONDITIONS, required=True)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    arguments = parser.parse_args()
    content = result_file(arguments.condition, arguments.snapshot)
    arguments.out.write_bytes(content)
    outcome = json.loads(content)
    print(f"{outcome['answered']} of {outcome['questions']} questions answered")
    return 0


if __name__ == "__main__":
    sys.exit(main())
