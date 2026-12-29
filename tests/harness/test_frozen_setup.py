"""What the held-out questions are run with is what the page says was frozen.

A change of a tool, the baseline, a prompt or a setting fails here until the
page is changed too, and then the development questions have to be run again.
The question files are not covered: a person's review may still correct them.
"""

import anyio
import pytest

from ckan_reader_mcp.upstream.snapshot import MANIFEST_FILE, sha256_hex
from eval.harness.agent import CALL_LIMIT, RESULT_CHARACTERS
from eval.harness.conditions import CONDITIONS, prompt_for, tools_sha256
from eval.harness.ollama import ModelSettings
from eval.harness.scoring import REPEATS
from scripts.held_out_run import code_sha256, frozen_settings, measured_code
from tests.support.recorded_answers import PROJECT_ROOT, SNAPSHOT_DIRECTORY, toronto_portal

PAGE = (PROJECT_ROOT / "docs" / "evaluation.md").read_text(encoding="utf-8")
FROZEN_RUN = {condition: frozen_settings(condition) for condition in CONDITIONS}


def test_the_code_is_the_frozen_one() -> None:
    assert f"| Code | `{code_sha256()}` |" in PAGE


def test_the_code_is_what_a_run_uses_and_nothing_else() -> None:
    names = {path.relative_to(PROJECT_ROOT).as_posix() for path in measured_code()}

    assert {
        "uv.lock",
        "src/ckan_reader_mcp/tables.py",
        "eval/harness/passthrough.py",
        "eval/harness/system_prompt.md",
    } <= names
    assert not names & {"eval/harness/report.py", "eval/harness/review_packet.html"}
    assert not [name for name in names if name.startswith(("eval/questions", "eval/snapshot"))]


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
