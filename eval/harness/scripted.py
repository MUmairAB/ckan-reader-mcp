"""Find out what a set of tools can answer at all, with scripts in place of a model.

Usage: python -m eval.harness.scripted --snapshot DIRECTORY --out FILE

A scripted caller makes the calls a careful person would make for one question
and reads its answer out of the results. It goes through the same loop as a
model, with the same number of calls and the same room for each result, and
gets the same score. The number of questions answered this way is a condition's
ceiling: it says what the tools allow, not what a model manages with them.

Development questions only. Callers for the other splits are written after the
tools are frozen.
"""

import argparse
import asyncio
import json
import sys
from collections.abc import Callable, Generator, Mapping, Sequence
from pathlib import Path
from typing import Any

from mcp.server import MCPServer

from ckan_reader_mcp.upstream.frozen import FrozenPortal
from ckan_reader_mcp.upstream.portal import Portal
from ckan_reader_mcp.upstream.snapshot import MANIFEST_FILE, Snapshot, sha256_hex
from eval.callers import passthrough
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
from eval.harness.transcript import Transcript

type Script = Generator[RequestedCall, str, Any]
type Caller = Callable[[], Script]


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


async def measure_ceiling(
    callers: Mapping[str, Caller],
    build_server: Callable[[Portal], MCPServer],
    snapshot: Snapshot,
) -> list[dict[str, Any]]:
    """Run the callers of every development question and score them."""
    portal = FrozenPortal(snapshot)
    titles = {dataset["name"]: dataset["title"] for dataset in snapshot.datasets}
    results = []
    for question in load_questions("development"):
        if question.removed is not None:
            continue
        transcript = await follow(callers[question.id], question, build_server, portal)
        result = score(question, transcript, titles[question.dataset])
        results.append(summary(question, transcript, result))
    return results


def result_file(snapshot_directory: Path) -> bytes:
    """Return the content of the file that records the baseline's ceiling."""
    questions = asyncio.run(
        measure_ceiling(passthrough.CALLERS, build_passthrough_server, Snapshot(snapshot_directory))
    )
    content = {
        "condition": "passthrough",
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
    """Measure the baseline's ceiling and write it down."""
    parser = argparse.ArgumentParser(description="Run the scripted callers.")
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    arguments = parser.parse_args()
    content = result_file(arguments.snapshot)
    arguments.out.write_bytes(content)
    outcome = json.loads(content)
    print(f"{outcome['answered']} of {outcome['questions']} questions answered")
    return 0


if __name__ == "__main__":
    sys.exit(main())
