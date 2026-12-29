"""A tool call writes no file and starts no program."""

import subprocess
from pathlib import Path

import pytest
from mcp import Client

from scripts.tool_reference import EXAMPLES, REFUSED
from tests.support.offline import REPOSITORY_ROOT, child_command
from tests.support.recorded_answers import toronto_server
from tests.support.side_effects import noted_side_effects


@pytest.mark.anyio
async def test_no_tool_writes_a_file_or_starts_a_program() -> None:
    async with Client(toronto_server()) as client:
        listed = {tool.name for tool in (await client.list_tools()).tools}
        with noted_side_effects() as noted:
            answered = [await client.call_tool(name, given) for name, given in EXAMPLES.items()]
            refused = [await client.call_tool(name, given) for name, given in REFUSED]

    assert listed == set(EXAMPLES)
    assert not any(result.is_error for result in answered)
    assert all(result.is_error for result in refused)
    assert noted == []


def test_what_is_written_or_started_is_noticed(tmp_path: Path) -> None:
    file = tmp_path / "file.txt"
    with noted_side_effects() as noted:
        file.write_text("x", encoding="utf-8")
        file.read_text(encoding="utf-8")
        file.unlink()
        subprocess.run(
            child_command("ckan_reader_mcp", "--version"),
            cwd=REPOSITORY_ROOT,
            capture_output=True,
            check=True,
        )
    file.write_text("after the block", encoding="utf-8")

    assert noted[:2] == [f"open {file}", "os.remove"]
    assert "subprocess.Popen" in noted[2:]
    assert not [each for each in noted[2:] if str(file) in each]
