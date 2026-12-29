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
from scripts.held_out_run import code_sha256, frozen_settings, measured_code
from tests.support.offline import child_command
from tests.support.recorded_answers import PROJECT_ROOT, SNAPSHOT_DIRECTORY, toronto_portal

PAGE = (PROJECT_ROOT / "docs" / "evaluation.md").read_text(encoding="utf-8")
FROZEN_RUN = {condition: frozen_settings(condition) for condition in CONDITIONS}


def test_the_code_is_the_frozen_one() -> None:
    assert f"| Code that a run loads | `{code_sha256()}` |" in PAGE


def test_the_hash_covers_what_a_run_loads_and_nothing_else() -> None:
    """So that no change of what was measured is hidden by a file left out."""
    loading = subprocess.run(
        child_command("eval.harness.run", "--help"),
        env=os.environ | {"PYTHONPROFILEIMPORTTIME": "1"},
        capture_output=True,
        encoding="utf-8",
        cwd=PROJECT_ROOT,
        check=True,
    )
    modules = {line.split("|")[-1].strip() for line in loading.stderr.splitlines()}
    loaded = {name for name in modules if name.startswith(("ckan_reader_mcp", "eval."))}

    hashed = {path.relative_to(PROJECT_ROOT).as_posix() for path in measured_code()}
    scripts = {name for name in hashed if name.endswith(".py")}
    # The command itself runs as a script and is not among the imports.
    assert {_module_of(name) for name in scripts} == loaded | {"eval.harness.run"}
    assert hashed - scripts == {
        "uv.lock",
        "eval/harness/system_prompt.md",
        "eval/harness/system_prompt_without_tools.md",
        "src/ckan_reader_mcp/py.typed",
    }


def _module_of(name: str) -> str:
    return name.removeprefix("src/").removesuffix(".py").removesuffix("/__init__").replace("/", ".")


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
