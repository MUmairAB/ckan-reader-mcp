"""The pages that describe the tools say what the server says."""

import re

import anyio

from scripts.tool_reference import PAGE, PROJECT_ROOT, reference

README = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")


def test_the_reference_is_what_the_server_lists_and_answers() -> None:
    assert PAGE.read_text(encoding="utf-8") == anyio.run(reference)


def test_the_example_in_the_readme_is_the_one_in_the_reference() -> None:
    ((matching, rows),) = re.findall(r"rows with that value: (\d+) of (\d+) in the copy", README)

    page = PAGE.read_text(encoding="utf-8")
    assert "0 = closed * 1 = open * 2 = service alert" in page
    assert f'"rows": {rows},\n  "columns"' in page
    assert f'"total": {matching},\n  "rows"' in page
