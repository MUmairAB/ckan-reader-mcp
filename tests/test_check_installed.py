"""An installed server is told from one that is not the measured one, and CI installs as told."""

import re
from pathlib import Path

import pytest

from eval.harness.records import Run
from scripts import check_installed
from tests.support.offline import child_command
from tests.support.recorded_answers import PROJECT_ROOT

SERVER = child_command("ckan_reader_mcp")


@pytest.fixture(autouse=True)
def in_the_project(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start servers where the guard's launcher is found."""
    monkeypatch.chdir(PROJECT_ROOT)


def test_this_server_is_the_measured_one(capsys: pytest.CaptureFixture[str]) -> None:
    assert check_installed.main(SERVER) == 0

    said = capsys.readouterr()
    assert said.out.splitlines() == [
        "development: 18 of 18 questions answered",
        "held_out: 35 of 36 questions answered",
        "the installed server is the measured one",
    ]


def test_a_server_with_other_tools_is_noticed(capsys: pytest.CaptureFixture[str]) -> None:
    assert check_installed.main(child_command("tests.support.probe_server")) == 1

    assert "the tools it lists are not the ones that were measured" in capsys.readouterr().err


def test_a_server_whose_results_differ_is_noticed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for split in ("development", "held-out"):
        name = f"designed-ceiling-{split}.json"
        record = (check_installed.RESULTS / name).read_text(encoding="utf-8")
        changed = record.replace('"tool_calls": 4,', '"tool_calls": 5,', 1)
        (tmp_path / name).write_text(changed, encoding="utf-8")
    monkeypatch.setattr(check_installed, "RESULTS", tmp_path)
    frozen = Run.read(PROJECT_ROOT / "eval/results/qwen3.5-9b-designed-development-round-3.jsonl")
    monkeypatch.setattr(check_installed, "frozen_settings", lambda _condition: frozen.settings)

    assert check_installed.main(SERVER) == 1

    told = capsys.readouterr().err
    assert len(re.findall(r": tool_calls is 4, not 5", told)) == 2


def test_no_command_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert check_installed.main([]) == 2

    assert "Usage: python -m scripts.check_installed COMMAND" in capsys.readouterr().err


def test_ci_installs_with_the_command_of_the_readme() -> None:
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    workflow = (PROJECT_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    first = re.search(r"## Quick start\n.*?```\n(.*?)\n```", readme, re.DOTALL)
    assert first
    command = first[1]

    assert command.startswith("uvx --from git+https://")
    assert f"run: {command}\n" in workflow
    assert f"          {command.removesuffix(' --version')}\n" in workflow
