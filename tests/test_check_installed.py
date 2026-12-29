"""An installed server is told from one that is not the measured one, and CI installs as told."""

import re
from dataclasses import replace

import pytest

from ckan_reader_mcp.config import TORONTO
from ckan_reader_mcp.server import build_server
from ckan_reader_mcp.upstream.ckan import CkanClient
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
        "the installed server answers as the one in this repository",
    ]


def test_a_server_with_other_tools_is_noticed(capsys: pytest.CaptureFixture[str]) -> None:
    assert check_installed.main(child_command("tests.support.probe_server")) == 1

    assert "it lists other tools than the ones that were measured" in capsys.readouterr().err


def test_a_server_that_words_one_sentence_differently_is_noticed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    changed = replace(
        TORONTO,
        licences={
            key: replace(licence, attribution=licence.attribution[::-1])
            for key, licence in TORONTO.licences.items()
        },
    )
    monkeypatch.setattr(
        check_installed,
        "build_designed_server",
        lambda portal: build_server({TORONTO.key: CkanClient(changed, portal)}),
    )

    assert check_installed.main(SERVER) == 1

    assert "get_dataset gives another result" in capsys.readouterr().err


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
