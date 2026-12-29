"""Run the held-out questions with exactly the setup that was frozen, or not at all.

uv run python -m scripts.held_out_run --check
uv run python -m scripts.held_out_run designed

These questions are run once, and a forgotten option would spoil that. So this
command takes no option but the condition. It compares the model, Ollama and
its version, the settings, the prompts, the tools and the recorded portal with
the last development run, and the code with `docs/evaluation.md`, and refuses
to start if anything differs.
"""

import argparse
import asyncio
import hashlib
import sys
from collections.abc import Sequence
from pathlib import Path

from ckan_reader_mcp.upstream.frozen import FrozenPortal
from ckan_reader_mcp.upstream.snapshot import Snapshot
from eval.harness import run
from eval.harness.conditions import CONDITIONS
from eval.harness.ollama import ModelHostError, ModelSettings
from eval.harness.questions import load_questions
from eval.harness.records import Run, RunSettings

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PAGE = PROJECT_ROOT / "docs" / "evaluation.md"
SNAPSHOT = PROJECT_ROOT / "eval" / "snapshot" / "toronto"
RESULTS = PROJECT_ROOT / "eval" / "results"
HELD_OUT_QUESTIONS = 36
# No run loads these, so a change of them leaves its figures as they are: the
# command line, because a run builds the server itself, and the scripts that
# recorded the portals. What they recorded is compared by its own hash.
NOT_LOADED = frozenset(
    {
        "src/ckan_reader_mcp/__main__.py",
        "src/ckan_reader_mcp/cli.py",
        "eval/harness/build_answers.py",
        "eval/harness/build_snapshot.py",
        "eval/harness/draw_datasets.py",
        "eval/harness/polite_client.py",
        "eval/harness/record.py",
        "eval/harness/record_portals.py",
        "eval/harness/screening.py",
    }
)
# What the review and another set of questions change. The commit changes with
# the question files; the code is compared by its hash. The machine is told, not compared.
MAY_DIFFER = frozenset(
    {
        "split",
        "questions",
        "withdrawn",
        "questions_reviewed",
        "questions_reviewed_by_model",
        "question_set_sha256",
        "code_commit",
        "machine",
    }
)


def measured_code() -> list[Path]:
    """Return the files whose code or text decides what a run measures, without the questions."""
    left_out = NOT_LOADED | {name.removeprefix(":(exclude)") for name in run.NOT_MEASURED}
    listed = []
    for name in run.MEASURED_PATHS:
        if name in {"eval/questions", "eval/snapshot"}:
            continue
        path = PROJECT_ROOT / name
        listed += [path] if path.is_file() else [each for each in path.rglob("*") if each.is_file()]
    names = {path.relative_to(PROJECT_ROOT).as_posix(): path for path in listed}
    return [
        path
        for name, path in sorted(names.items())
        if "__pycache__" not in path.parts and path.name[0] != "." and name not in left_out
    ]


def code_sha256() -> str:
    """Return one hash of those files, the same whatever line endings a checkout has."""
    lines = [
        f"{hashlib.sha256(path.read_text(encoding='utf-8').encode()).hexdigest()}  "
        f"{path.relative_to(PROJECT_ROOT).as_posix()}\n"
        for path in measured_code()
    ]
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def frozen_settings(condition: str) -> RunSettings:
    """Return the settings of the development run that was made with the frozen setup."""
    return Run.read(RESULTS / f"qwen3.5-9b-{condition}-development-round-3.jsonl").settings


def run_arguments(condition: str) -> list[str]:
    """Return the arguments of the run command that ask the held-out questions."""
    frozen = frozen_settings(condition)
    thinking = {thinks: name for name, thinks in run.THINKING.items()}
    return [
        *("--model", frozen.model.name, "--condition", condition, "--split", "held_out"),
        *("--thinking", thinking[bool(frozen.model_settings.thinks)]),
        *("--context-tokens", str(frozen.model_settings.context_tokens)),
        *("--reply-tokens", str(frozen.model_settings.reply_tokens)),
        *("--calls", str(frozen.call_limit), "--snapshot", str(SNAPSHOT)),
        *("--out", str(RESULTS / f"qwen3.5-9b-{condition}-held-out.jsonl")),
    ]


async def current_settings(condition: str) -> RunSettings:
    """Return what a run would be made with now, over the development questions."""
    given = run.build_parser().parse_args(run_arguments(condition))
    async with run.build_http_client() as http:
        return await run.run_settings(
            http,
            name=given.model,
            model_settings=ModelSettings(
                context_tokens=given.context_tokens,
                reply_tokens=given.reply_tokens,
                thinks=run.THINKING.get(given.thinking),
            ),
            condition=condition,
            split="development",
            pilot=[],
            snapshot_directory=given.snapshot,
            portal=FrozenPortal(Snapshot(given.snapshot)),
            call_limit=given.calls,
        )


def differences(current: RunSettings, frozen: RunSettings) -> list[str]:
    """Name every setting that is not the frozen one."""
    now, then = (settings.model_dump(exclude=set(MAY_DIFFER)) for settings in (current, frozen))
    return [f"{name}: {now[name]}, not {then[name]}" for name in then if now[name] != then[name]]


def reasons_not_to_run(condition: str) -> list[str]:
    """Return everything that is not as it was frozen."""
    frozen = frozen_settings(condition)
    current = asyncio.run(current_settings(condition))
    reasons = differences(current, frozen)
    if f"| Code that a run loads | `{code_sha256()}` |" not in PAGE.read_text(encoding="utf-8"):
        reasons.append(f"the code is not the one that {PAGE.name} names")
    if (listed := len(load_questions("held_out"))) != HELD_OUT_QUESTIONS:
        reasons.append(f"{listed} held-out questions with withdrawn ones, not {HELD_OUT_QUESTIONS}")
    if current.machine != frozen.machine:
        print(f"note: this is {current.machine}; the development run was on {frozen.machine}")
    return reasons


def main(argv: Sequence[str] | None = None) -> int:
    """Compare the setup with the frozen one, and run a condition if they are the same."""
    parser = argparse.ArgumentParser(description="Run the held-out questions, once.")
    asked = parser.add_mutually_exclusive_group(required=True)
    asked.add_argument("condition", nargs="?", choices=CONDITIONS)
    asked.add_argument("--check", action="store_true", help="only compare, for every condition")
    arguments = parser.parse_args(argv)
    conditions = CONDITIONS if arguments.check else (arguments.condition,)
    try:
        reasons = [
            f"{condition}: {reason}"
            for condition in conditions
            for reason in reasons_not_to_run(condition)
        ]
    except (ModelHostError, run.NotAllowedError) as error:
        reasons = [str(error)]
    if reasons:
        print("not as it was frozen:", *reasons, sep="\n  ", file=sys.stderr)
        return 1
    print("the setup is the frozen one", flush=True)
    return 0 if arguments.check else run.main(run_arguments(arguments.condition))


if __name__ == "__main__":
    sys.exit(main())
