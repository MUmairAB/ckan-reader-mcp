"""The reports are what the committed records give, and the pages tell the result as reported."""

import json
import re
from pathlib import Path

import pytest

from eval.harness.conditions import CONDITIONS
from eval.harness.records import Run
from eval.harness.report import report
from tests.support.recorded_answers import PROJECT_ROOT

RESULTS = PROJECT_ROOT / "eval" / "results"
REPORTS = sorted((PROJECT_ROOT / "eval" / "reports").glob("*.md"))
HELD_OUT = (PROJECT_ROOT / "eval" / "reports" / "held-out.md").read_text(encoding="utf-8")
README = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
PAGE = (PROJECT_ROOT / "docs" / "evaluation.md").read_text(encoding="utf-8")


def found(pattern: str) -> str:
    """Return the one place of the held-out report that fits a pattern."""
    (place,) = re.findall(pattern, HELD_OUT, re.MULTILINE)
    return str(place)


HEADLINE = found(r"^With the designed tools, .* answered .*$")


@pytest.mark.parametrize("committed", REPORTS, ids=lambda path: path.stem)
def test_a_report_is_what_its_records_give(committed: Path) -> None:
    names = [f"qwen3.5-9b-{condition}-{committed.stem}.jsonl" for condition in CONDITIONS]
    runs = [(name, Run.read(RESULTS / name)) for name in names if (RESULTS / name).exists()]

    assert report(runs) == committed.read_text(encoding="utf-8")


def test_every_record_is_in_a_report() -> None:
    reported = {f"-{path.stem}.jsonl" for path in REPORTS}

    for path in RESULTS.glob("*.jsonl"):
        assert any(path.name.endswith(f"{each}{end}") for each in CONDITIONS for end in reported)


@pytest.mark.parametrize("page", [README, PAGE], ids=["README", "evaluation page"])
def test_the_headline_is_the_reports(page: str) -> None:
    low, high = re.findall(r"[+-]\d+", found(r"with a 95% interval (from \S+ to \S+)"))
    chance = found(r"the exact paired test gives (p = [\d.]+\d)")

    assert HEADLINE in page
    assert f"95% interval from {int(low)} to {int(high)}" in page
    assert chance in page


@pytest.mark.parametrize(
    ("split", "said"), [("development", "Development"), ("held-out", "Held out")]
)
def test_the_page_says_what_the_tools_allow(split: str, said: str) -> None:
    ceilings = [
        json.loads((RESULTS / f"{condition}-ceiling-{split}.json").read_bytes())
        for condition in ("designed", "passthrough")
    ]

    designed, baseline = (f"{each['answered']} of {each['questions']}" for each in ceilings)
    assert f"| {said} | {designed} | {baseline} |" in PAGE


@pytest.mark.parametrize("name", ["Designed tools", "Passthrough baseline", "No tools"])
def test_the_page_shows_the_outcome_of_each_condition(name: str) -> None:
    outcome = found(rf"^(\| {name} \| \d+ of 36 \|.*)$")

    assert outcome in PAGE
