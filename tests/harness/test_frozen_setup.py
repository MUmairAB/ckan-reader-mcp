"""What the held-out questions are run with is what the page says was frozen.

A change of a tool, the baseline, a prompt or a setting fails here until the
page is changed too, and then the development questions have to be run again.
The question files are not covered: a person's review may still correct them.
"""

import hashlib
from pathlib import Path

import anyio
import pytest

from ckan_reader_mcp.upstream.snapshot import MANIFEST_FILE, sha256_hex
from eval.harness.agent import CALL_LIMIT, RESULT_CHARACTERS
from eval.harness.conditions import CONDITIONS, prompt_for, tools_sha256
from eval.harness.ollama import ModelSettings
from eval.harness.records import Run
from eval.harness.run import MEASURED_PATHS, NOT_MEASURED
from eval.harness.scoring import REPEATS
from tests.support.recorded_answers import PROJECT_ROOT, SNAPSHOT_DIRECTORY, toronto_portal

PAGE = (PROJECT_ROOT / "docs" / "evaluation.md").read_text(encoding="utf-8")
RECORDS = PROJECT_ROOT / "eval" / "results"
FROZEN_RUN = {
    condition: Run.read(RECORDS / f"qwen3.5-9b-{condition}-development-round-3.jsonl").settings
    for condition in CONDITIONS
}


def measured_code() -> list[Path]:
    """Return the files whose code or text decides what a run measures, without the questions."""
    left_out = {name.removeprefix(":(exclude)") for name in NOT_MEASURED}
    listed = []
    for name in MEASURED_PATHS:
        if name in {"eval/questions", "eval/snapshot"}:
            continue
        path = PROJECT_ROOT / name
        listed += [path] if path.is_file() else [each for each in path.rglob("*") if each.is_file()]
    return sorted(
        path
        for path in listed
        if "__pycache__" not in path.parts
        and path.relative_to(PROJECT_ROOT).as_posix() not in left_out
    )


def code_sha256() -> str:
    """Return one hash of those files, the same whatever line endings a checkout has."""
    lines = [
        f"{hashlib.sha256(path.read_text(encoding='utf-8').encode()).hexdigest()}  "
        f"{path.relative_to(PROJECT_ROOT).as_posix()}\n"
        for path in measured_code()
    ]
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def test_the_code_is_the_frozen_one() -> None:
    assert f"| Code | `{code_sha256()}` |" in PAGE


@pytest.mark.parametrize("condition", CONDITIONS)
def test_what_a_model_is_told_is_what_the_frozen_run_told_it(condition: str) -> None:
    told = FROZEN_RUN[condition]

    assert anyio.run(tools_sha256, condition, toronto_portal()) == told.tools_sha256
    assert sha256_hex(prompt_for(condition).encode()) == told.prompt_sha256
    assert f"`{told.prompt_sha256}`" in PAGE
    assert condition == "no_tools" or f"`{told.tools_sha256}`" in PAGE


@pytest.mark.parametrize("condition", CONDITIONS)
def test_the_settings_are_those_of_the_frozen_run(condition: str) -> None:
    ran_with = FROZEN_RUN[condition]
    settings = ran_with.model_settings
    manifest = sha256_hex((SNAPSHOT_DIRECTORY / MANIFEST_FILE).read_bytes())

    assert (ran_with.call_limit, ran_with.repeats) == (CALL_LIMIT, REPEATS)
    assert ran_with.characters_per_result == RESULT_CHARACTERS
    assert settings == ModelSettings(thinks=False)
    assert ran_with.snapshot_manifest_sha256 == manifest
    for stated in (
        f"| Tool calls allowed | {CALL_LIMIT} |",
        f"| Characters shown of a result | {RESULT_CHARACTERS:,} |",
        f"| Context | {settings.context_tokens:,} tokens |",
        f"| Longest reply | {settings.reply_tokens:,} tokens |",
        f"| Repeats | {REPEATS}, with seeds 1 to {REPEATS} |",
        f"| Model | `{ran_with.model.name}`, digest `{ran_with.model.digest}`, thinking off |",
        f"| Recorded portal | manifest `{manifest}` |",
        f"| Commit | `{ran_with.code_commit}` |",
    ):
        assert stated in PAGE
