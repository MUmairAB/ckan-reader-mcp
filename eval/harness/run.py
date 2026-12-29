"""Run a local model over a split and record how each attempt ended.

Usage: python -m eval.harness.run --model NAME --condition CONDITION --snapshot DIRECTORY
           --out FILE [--split SPLIT] [--pilot QUESTION ...] [--thinking on|off] [options]

The model runs in Ollama on this machine and must be installed already. Each
question is asked three times, with seeds 1 to 3. The file can be continued
after an interruption by giving the same command again. What the model wrote
goes to a directory of its own, `data/transcripts` by default, which is not
published.

--pilot asks only the questions named, once each, to see whether a model can
do this at all. The report does not take a pilot.

Only development questions can be run until every question of a split has been
reviewed. The code, the questions and the snapshot must be
committed, so that a record names exactly what it measured.
"""

import argparse
import asyncio
import json
import os
import platform
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import httpx2

from ckan_reader_mcp.upstream.frozen import FrozenPortal
from ckan_reader_mcp.upstream.portal import Portal
from ckan_reader_mcp.upstream.snapshot import MANIFEST_FILE, Snapshot, sha256_hex
from eval.harness.agent import CALL_LIMIT, RESULT_CHARACTERS, Message, Model, Reply
from eval.harness.conditions import CONDITIONS, attempt, prompt_for, tools_sha256
from eval.harness.ollama import (
    ModelHostError,
    ModelSettings,
    OllamaModel,
    build_http_client,
    describe_model,
    host_version,
    loaded_models,
)
from eval.harness.questions import SPLITS, Question, Split, load_questions, question_set_sha256
from eval.harness.records import (
    Attempt,
    RecordError,
    Run,
    RunSettings,
    append,
    note_start,
    open_run,
    starts_file,
)
from eval.harness.review_record import load_record, provenance, was_decided
from eval.harness.scoring import REPEATS, score
from eval.harness.transcript import Transcript

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TRANSCRIPTS = PROJECT_ROOT / "data" / "transcripts"
# What a figure depends on. A change here makes a run another run.
MEASURED_PATHS = ("src", "eval/harness", "eval/questions", "eval/snapshot", "uv.lock")
# Not used by a run, so a change leaves its figures as they are.
NOT_MEASURED = tuple(
    f":(exclude)eval/harness/{name}"
    for name in ("report.py", "comparison.py", "scripted.py", "review.py", "review_packet.html")
)
# An attempt that fails because of the model's host is not a result. It is
# started again, but not for ever.
MOST_TRIES = 3
THINKING = {"on": True, "off": False}

type BuildModel = Callable[[int], Model]


class NotAllowedError(Exception):
    """The run asked for would break a rule of the evaluation."""


class RememberingModel:
    """Passes a conversation on to a model and keeps the replies, for the transcript."""

    def __init__(self, model: Model) -> None:
        self._model = model
        self.replies: list[Reply] = []

    async def reply(self, messages: Sequence[Message], tools: Sequence[Message]) -> Reply:
        """Return the model's reply."""
        self.replies.append(await self._model.reply(messages, tools))
        return self.replies[-1]


def questions_to_ask(split: Split, pilot: Sequence[str]) -> list[Question]:
    """Return the questions of a run, or refuse it."""
    everything = load_questions(split)
    questions = [question for question in everything if question.removed is None]
    if split != "development":
        # The mark in the question file is not enough: the record says what was decided about
        # which exact question and by whom, and a question is left out only if that was decided too.
        record = load_record().questions
        waiting = sum(
            question.provenance == "machine_proposed"
            or question.provenance != provenance(question, record)
            for question in questions
        ) + sum(
            not was_decided(question, "remove", record)
            for question in everything
            if question.removed is not None
        )
        if waiting or pilot:
            raise NotAllowedError(
                f"the {split} questions are run once, in full, after a review; "
                f"{waiting} of {len(everything)} wait for that"
            )
    if unknown := set(pilot) - {question.id for question in questions}:
        raise NotAllowedError(f"no such question: {', '.join(sorted(unknown))}")
    return [question for question in questions if question.id in pilot or not pilot]


def _output_of(*command: str) -> str:
    done = subprocess.run(command, cwd=PROJECT_ROOT, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def measured_commit() -> str:
    """Return the last commit that changed something a figure depends on."""
    paths = (*MEASURED_PATHS, *NOT_MEASURED)
    if _output_of("git", "status", "--porcelain", "--", *paths):
        raise NotAllowedError(f"commit the changes in {', '.join(MEASURED_PATHS)} first")
    return _output_of("git", "log", "-1", "--format=%H", "--", *paths)


def machine() -> str:
    """Describe the hardware and the system, without the machine's name."""
    processor = platform.machine()
    if sys.platform == "darwin":
        processor = _output_of("sysctl", "-n", "machdep.cpu.brand_string")
        system = f"macOS {platform.mac_ver()[0]}"
    else:
        system = f"{platform.system()} {platform.release()}"
    if sys.platform == "win32":
        return f"{processor}, {system}"
    memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    return f"{processor}, {memory:.0f} GiB memory, {system}"


async def run_settings(
    http: httpx2.AsyncClient,
    *,
    name: str,
    model_settings: ModelSettings,
    condition: str,
    split: Split,
    pilot: Sequence[str],
    snapshot_directory: Path,
    portal: Portal,
    call_limit: int = CALL_LIMIT,
) -> RunSettings:
    """Collect what a run's figures depend on."""
    asked = questions_to_ask(split, pilot)
    commit = measured_commit()
    model = await describe_model(http, name)
    if model_settings.thinks and not model.can_think:
        raise NotAllowedError(f"{name} has no thinking to turn on")
    return RunSettings(
        split=split,
        condition=condition,
        is_pilot=bool(pilot),
        repeats=1 if pilot else REPEATS,
        questions=tuple(question.id for question in asked),
        withdrawn={
            question.id: question.removed for question in load_questions(split) if question.removed
        },
        questions_reviewed=sum(question.provenance == "human_reviewed" for question in asked),
        questions_reviewed_by_model=sum(
            question.provenance == "model_reviewed" for question in asked
        ),
        model=model,
        model_settings=model_settings,
        ollama_version=await host_version(http),
        machine=machine(),
        call_limit=call_limit,
        characters_per_result=RESULT_CHARACTERS,
        question_set_sha256=question_set_sha256(split),
        snapshot_manifest_sha256=sha256_hex((snapshot_directory / MANIFEST_FILE).read_bytes()),
        prompt_sha256=sha256_hex(prompt_for(condition, call_limit).encode()),
        tools_sha256=await tools_sha256(condition, portal),
        code_commit=commit,
    )


@dataclass(frozen=True)
class Finished:
    """An attempt that came to its end, how long it took, and at which start of it."""

    transcript: Transcript
    replies: Sequence[Reply]
    seconds: float
    tries: int


async def finish_attempt(
    build_model: BuildModel,
    condition: str,
    question: Question,
    repeat: int,
    portal: Portal,
    clock: Callable[[], float],
    start: Callable[[], int],
    call_limit: int = CALL_LIMIT,
) -> Finished:
    """Attempt a question, again if the model's host fails; the seed is the repeat's number.

    `start` is told of every start and returns how many there have been, with
    those of earlier commands.
    """
    for tries_left in reversed(range(MOST_TRIES)):
        tries = start()
        model = RememberingModel(build_model(repeat))
        started = clock()
        try:
            transcript = await attempt(condition, model, question.question, portal, call_limit)
        except ModelHostError as error:
            if not tries_left:
                raise
            print(f"{question.id} repeat {repeat} is started again: {error}", file=sys.stderr)
            continue
        return Finished(transcript, model.replies, round(clock() - started, 1), tries)
    raise AssertionError("not reached")


async def make_attempts(
    run: Run,
    build_model: BuildModel,
    snapshot: Snapshot,
    portal: Portal,
    out: Path,
    transcripts: Path,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Make every attempt a run still misses, and record each as soon as it is finished."""
    questions = {question.id: question for question in load_questions(run.settings.split)}
    titles = {dataset["name"]: dataset["title"] for dataset in snapshot.datasets}
    transcripts.mkdir(parents=True, exist_ok=True)
    for name, repeat in run.missing:
        question = questions[name]
        finished = await finish_attempt(
            build_model,
            run.settings.condition,
            question,
            repeat,
            portal,
            clock,
            partial(note_start, out, (name, repeat)),
            run.settings.call_limit,
        )
        transcript = finished.transcript
        result = score(question, transcript, titles[question.dataset])
        kept = {
            "replies": [asdict(reply) for reply in finished.replies],
            "transcript": asdict(transcript),
        }
        (transcripts / f"{name}-{repeat}.json").write_text(
            json.dumps(kept, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        append(
            out,
            Attempt(
                question=name,
                category=question.category,
                repeat=repeat,
                is_correct=result.is_correct,
                is_correct_leniently=result.is_correct_leniently,
                label=result.label,
                tool_calls=len(transcript.calls),
                tool_errors=sum(call.is_error for call in transcript.calls),
                result_characters=sum(len(call.result) for call in transcript.calls),
                prompt_tokens=transcript.prompt_tokens,
                reply_tokens=transcript.reply_tokens,
                seconds=finished.seconds,
                tries=finished.tries,
                finished_at=datetime.now(UTC).replace(microsecond=0),
            ),
        )
        print(
            f"{name} repeat {repeat}: {result.label or 'correct'}, {finished.seconds} s", flush=True
        )


async def run_model(arguments: argparse.Namespace) -> None:
    """Prepare a run or continue one, and make its attempts."""
    snapshot = Snapshot(arguments.snapshot)
    portal = FrozenPortal(snapshot)
    model_settings = ModelSettings(
        context_tokens=arguments.context_tokens,
        reply_tokens=arguments.reply_tokens,
        thinks=THINKING.get(arguments.thinking),
    )
    async with build_http_client() as http:
        settings = await run_settings(
            http,
            name=arguments.model,
            model_settings=model_settings,
            condition=arguments.condition,
            split=arguments.split,
            pilot=arguments.pilot,
            snapshot_directory=arguments.snapshot,
            portal=portal,
            call_limit=arguments.calls,
        )
        # Two models share the memory, and whatever uses the other one goes on using it.
        if others := set(await loaded_models(http)) - {arguments.model}:
            raise NotAllowedError(f"Ollama is in use with {', '.join(sorted(others))}; wait for it")
        run = open_run(arguments.out, settings)

        def build_model(seed: int) -> OllamaModel:
            return OllamaModel(http, arguments.model, model_settings, seed)

        if run.missing:
            await build_model(1).load()
        transcripts = arguments.transcripts / arguments.out.stem
        if not run.attempts and transcripts.is_dir() and any(transcripts.iterdir()):
            raise NotAllowedError(f"{transcripts} holds the transcripts of another run")
        await make_attempts(run, build_model, snapshot, portal, arguments.out, transcripts)
        starts_file(arguments.out).unlink(missing_ok=True)
    finished = Run.read(arguments.out)
    correct = sum(each.is_correct for each in finished.attempts)
    print(f"{correct} of {len(finished.attempts)} attempts correct")


def at_least_one(text: str) -> int:
    """Read a number of calls from the command line."""
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError(f"{text} is not at least 1")
    return number


def build_parser() -> argparse.ArgumentParser:
    """Describe the command line."""
    defaults = ModelSettings()
    parser = argparse.ArgumentParser(description="Run a local model over a split.")
    parser.add_argument("--model", required=True, help="the full name of an installed model")
    parser.add_argument("--condition", choices=CONDITIONS, required=True)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--split", choices=SPLITS, default="development")
    parser.add_argument("--pilot", nargs="+", default=[], metavar="QUESTION")
    parser.add_argument("--thinking", choices=THINKING, help="as the model is shipped if not given")
    parser.add_argument("--context-tokens", type=int, default=defaults.context_tokens)
    parser.add_argument("--reply-tokens", type=int, default=defaults.reply_tokens)
    parser.add_argument("--calls", type=at_least_one, default=CALL_LIMIT, help="tool calls allowed")
    parser.add_argument("--transcripts", type=Path, default=DEFAULT_TRANSCRIPTS)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command."""
    arguments = build_parser().parse_args(argv)
    try:
        asyncio.run(run_model(arguments))
    except (ModelHostError, NotAllowedError, RecordError) as error:
        print(f"stopped: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("stopped; the same command continues the run", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
