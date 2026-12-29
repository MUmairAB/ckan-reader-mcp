"""What the held-out questions were run with is what the page says, and still is.

A change of a tool, the baseline, a prompt or a setting fails here, because the
published result would no longer describe the server. It needs a new measurement
first. The question files are not covered: the review could still correct them.
"""

import os
import subprocess

import anyio
import pytest

from ckan_reader_mcp.upstream.snapshot import MANIFEST_FILE, sha256_hex
from eval.harness.agent import CALL_LIMIT, RESULT_CHARACTERS
from eval.harness.conditions import CONDITIONS, prompt_for, tools_sha256
from eval.harness.ollama import ModelSettings
from eval.harness.scoring import REPEATS
from scripts.held_out_run import COMMAND_LINE, code_sha256, frozen_settings, measured_code
from tests.support.offline import child_command
from tests.support.recorded_answers import PROJECT_ROOT, SNAPSHOT_DIRECTORY, toronto_portal

PAGE = (PROJECT_ROOT / "docs" / "evaluation.md").read_text(encoding="utf-8")
FROZEN_RUN = {condition: frozen_settings(condition) for condition in CONDITIONS}


def test_the_code_is_the_frozen_one() -> None:
    assert f"| Code without the command line | `{code_sha256()}` |" in PAGE


def test_the_code_is_what_a_run_uses_and_nothing_else() -> None:
    names = {path.relative_to(PROJECT_ROOT).as_posix() for path in measured_code()}

    assert {
        "uv.lock",
        "src/ckan_reader_mcp/tables.py",
        "eval/harness/passthrough.py",
        "eval/harness/system_prompt.md",
    } <= names
    assert not names & {"eval/harness/report.py", "eval/harness/review_packet.html"}
    assert not names & COMMAND_LINE
    assert not [name for name in names if name.startswith(("eval/questions", "eval/snapshot"))]


def test_a_run_loads_nothing_of_the_command_line() -> None:
    """So that leaving these files out of the hash hides no change of what was measured."""
    loading = subprocess.run(
        child_command("eval.harness.run", "--help"),
        env=os.environ | {"PYTHONPROFILEIMPORTTIME": "1"},
        capture_output=True,
        encoding="utf-8",
        cwd=PROJECT_ROOT,
        check=True,
    )
    loaded = {line.split("|")[-1].strip() for line in loading.stderr.splitlines()}

    assert {"ckan_reader_mcp.server", "ckan_reader_mcp.tables"} <= loaded
    for name in COMMAND_LINE:
        assert (PROJECT_ROOT / name).is_file()
        assert name.removeprefix("src/").removesuffix(".py").replace("/", ".") not in loaded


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
        f"| Ollama | {ran_with.ollama_version} |",
        f"| Commit | `{ran_with.code_commit}` |",
    ):
        assert stated in PAGE
