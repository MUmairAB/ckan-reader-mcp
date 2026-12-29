"""Find out what a set of tools can answer at all, with scripts in place of a model.

Usage: python -m eval.harness.scripted --condition CONDITION --snapshot DIRECTORY --out FILE
           [--split development|held_out]

A scripted caller makes the calls a careful person would make for one question
and reads its answer out of the results. It has the same number of calls and
the same room for each result as a model, and gets the same score. It goes
through the loop a model goes through, against the same server.

The number of questions answered this way is a condition's ceiling: it says
what the tools allow, not what a model manages with them.

The development and the held-out questions have callers. Those for the held-out
questions were written after the tools were frozen. The reserve questions have
none.
"""

import argparse
import asyncio
import json
import sys
from collections.abc import Callable, Generator, Mapping, Sequence
from pathlib import Path
from typing import Any

from ckan_reader_mcp.upstream.frozen import FrozenPortal
from ckan_reader_mcp.upstream.portal import Portal
from ckan_reader_mcp.upstream.snapshot import MANIFEST_FILE, Snapshot, sha256_hex
from eval.callers import designed, designed_held_out, passthrough, passthrough_held_out
from eval.harness.agent import (
    CALL_LIMIT,
    RESULT_CHARACTERS,
    Message,
    Reply,
    RequestedCall,
    WatchedPortal,
    attempt_question,
)
from eval.harness.conditions import SERVERS, BuildServer
from eval.harness.questions import Question, Split, load_questions, question_set_sha256
from eval.harness.scoring import Score, score
from eval.harness.transcript import Transcript

type Script = Generator[RequestedCall, str, Any]
type Caller = Callable[[], Script]

# The callers written for each condition, by question.
CALLERS: Mapping[str, Mapping[str, Caller]] = {
    "designed": designed.CALLERS | designed_held_out.CALLERS,
    "passthrough": passthrough.CALLERS | passthrough_held_out.CALLERS,
}
# The splits whose questions have callers.
SPLITS_WITH_CALLERS: tuple[Split, ...] = ("development", "held_out")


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
    caller: Caller, question: Question, build_server: BuildServer, portal: Portal
) -> Transcript:
    """Run one caller through the loop a model goes through."""
    watched = WatchedPortal(portal)
    model = ScriptedModel(caller)
    return await attempt_question(model, question.question, build_server(watched), watched)


async def follow_condition(condition: str, question: Question, portal: Portal) -> Transcript:
    """Run the caller a condition has for a question."""
    return await follow(CALLERS[condition][question.id], question, SERVERS[condition], portal)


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


async def measure_ceiling(condition: str, split: Split, snapshot: Snapshot) -> list[dict[str, Any]]:
    """Run the callers of every question of a split and score them."""
    portal = FrozenPortal(snapshot)
    titles = {dataset["name"]: dataset["title"] for dataset in snapshot.datasets}
    results = []
    for question in load_questions(split):
        if question.removed is not None:
            continue
        transcript = await follow_condition(condition, question, portal)
        result = score(question, transcript, titles[question.dataset])
        results.append(summary(question, transcript, result))
    return results


def result_file(condition: str, split: Split, snapshot_directory: Path) -> bytes:
    """Return the content of the file that records a condition's ceiling on a split."""
    questions = asyncio.run(measure_ceiling(condition, split, Snapshot(snapshot_directory)))
    content = {
        "condition": condition,
        "caller": "scripted",
        "split": split,
        "question_set_sha256": question_set_sha256(split),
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
    parser.add_argument("--condition", choices=CALLERS, required=True)
    parser.add_argument("--split", choices=SPLITS_WITH_CALLERS, default="development")
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    arguments = parser.parse_args()
    content = result_file(arguments.condition, arguments.split, arguments.snapshot)
    arguments.out.write_bytes(content)
    outcome = json.loads(content)
    print(f"{outcome['answered']} of {outcome['questions']} questions answered")
    return 0


if __name__ == "__main__":
    sys.exit(main())
