"""The pages that describe the tools say what the server says."""

import re

import anyio

from scripts.tool_reference import PAGE, PROJECT_ROOT, reference

README = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")


def test_the_reference_is_what_the_server_lists_and_answers() -> None:
    assert PAGE.read_text(encoding="utf-8") == anyio.run(reference)


def test_the_example_in_the_readme_is_the_one_in_the_reference() -> None:
    (figure, centre) = re.findall(r"says ([\d,]+) for the centre `(\w+)`", README)[0]

    first = PAGE.read_text(encoding="utf-8").partition('"groups": [')[2].partition("}")[0]
    assert f'"group": "{centre}"' in first
    assert f'"value": {figure.replace(",", "")},' in first
