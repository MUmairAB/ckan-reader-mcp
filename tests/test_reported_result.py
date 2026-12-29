"""The reports are what the committed records give, and the pages tell the result as reported."""

import json
import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest

from eval.harness.comparison import (
    chance_by_dataset,
    chance_of_difference,
    interval_of_difference,
    interval_of_sum,
)
from eval.harness.conditions import CONDITIONS
from eval.harness.records import Attempt, Run
from eval.harness.report import differences_by_dataset, report
from eval.harness.scoring import FEWEST_CORRECT_REPEATS
from tests.support.recorded_answers import PROJECT_ROOT

RESULTS = PROJECT_ROOT / "eval" / "results"
DESIGNED = RESULTS / "qwen3.5-9b-designed-held-out.jsonl"
REPORTS = sorted((PROJECT_ROOT / "eval" / "reports").glob("*.md"))
HELD_OUT = (PROJECT_ROOT / "eval" / "reports" / "held-out.md").read_text(encoding="utf-8")
README = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
PAGE = (PROJECT_ROOT / "docs" / "evaluation.md").read_text(encoding="utf-8")


def found(pattern: str) -> str:
    """Return the one place of the held-out report that fits a pattern."""
    (place,) = re.findall(pattern, HELD_OUT, re.MULTILINE)
    return str(place)


HEADLINE = found(r"^With the designed tools, .* answered .*$")
# Attempts of the baseline that lost calls to a fault the refusal does not name.
FAULT_NOT_NAMED = {
    ("held-03", 2),
    ("held-05", 2),
    ("held-07", 3),
    ("held-17", 3),
    ("held-18", 3),
    ("held-21", 1),
    ("held-30", 1),
}


def numbers(row: str) -> list[int]:
    """Return the numbers of a row of the held-out report, without those after "of"."""
    return [int(each) for each in re.findall(r"(?<!of )\b\d+\b", found(rf"^\| {row} \|(.*)$"))]


def answered(
    condition: str, credited: Callable[[Attempt], bool] = lambda _: False
) -> dict[str, bool]:
    """Say which held-out questions were answered, with some attempts counted as correct."""
    run = Run.read(RESULTS / f"qwen3.5-9b-{condition}-held-out.jsonl")
    correct = Counter(each.question for each in run.attempts if each.is_correct or credited(each))
    return {name: correct[name] >= FEWEST_CORRECT_REPEATS for name in run.settings.questions}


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

    difference = found(r"^The difference is \+(\d+) questions")

    assert HEADLINE in page
    assert f"The difference is {difference} questions, with" in page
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


def test_the_readme_tells_the_other_figures_as_reported() -> None:
    for name in ("Designed tools", "Passthrough baseline", "No tools"):
        answered_by = found(rf"^\| {name} \| (\d+ of 36) \|")
        assert f"| {name} | {answered_by} |" in README
    designed, baseline, _ = numbers("`two_step`")[1:]
    assert (
        f"with questions that take two steps both did badly: {designed} of 6 answered, " in README
    )
    assert f"against {baseline}." in README


def test_the_page_says_where_the_difference_comes_from() -> None:
    low, high = re.findall(r"the interval is from \+(\d+) to \+(\d+)", HELD_OUT)[0]
    by_kind = {
        kind: numbers(f"`{kind}`")[1:3]
        for kind in ("row_lookup", "filtered_count", "aggregate", "catalogue_lookup", "extreme")
    }
    gained = [by_kind[kind] for kind in ("row_lookup", "filtered_count", "aggregate")]
    designed, baseline = (sum(each) for each in zip(*gained, strict=True))
    at_limit, failed = numbers("`step_limit`"), numbers("All failed attempts")

    assert (
        f"units it is from {low} to {high} ({found(r'sign-flip test gives (p = [0-9.]+[0-9])')})"
        in PAGE
    )
    assert f"answered all {designed} of these questions and the baseline {baseline}" in PAGE
    assert "{} and {} in looking up a dataset".format(*by_kind["catalogue_lookup"]) in PAGE
    assert "{} and {} in finding the highest".format(*by_kind["extreme"]) in PAGE
    assert f"{at_limit[1]} of {failed[1]}, against {at_limit[0]} of {failed[0]} with" in PAGE


def test_the_page_says_what_faults_of_form_can_have_cost() -> None:
    designed = answered("designed")
    baseline = answered(
        "passthrough",
        lambda each: (
            each.label == "malformed_tool_call"
            or each.tries > 1
            or (each.question, each.repeat) in FAULT_NOT_NAMED
        ),
    )
    pairs = [(designed[name], baseline[name]) for name in designed]
    by_dataset = differences_by_dataset(designed, baseline)
    chance, dataset_chance = chance_of_difference(pairs), chance_by_dataset(by_dataset)

    assert interval_of_difference(pairs) == interval_of_sum(by_dataset) == (3, 17)
    assert f"would have answered {sum(baseline.values())} questions" in PAGE
    assert f"the difference would be {sum(designed.values()) - sum(baseline.values())}." in PAGE
    assert f"from 3 to 17, but with the datasets as the units only just (p = {chance:.2f}" in PAGE
    assert f", and {dataset_chance:.3f} by dataset)" in PAGE


def test_the_page_says_what_is_left_without_calculations() -> None:
    kinds = {each.question: each.category for each in Run.read(DESIGNED).attempts}
    designed, baseline = (
        {name: won for name, won in answered(condition).items() if kinds[name] != "aggregate"}
        for condition in ("designed", "passthrough")
    )
    pairs = [(designed[name], baseline[name]) for name in designed]
    low, high = interval_of_difference(pairs)
    by_dataset = chance_by_dataset(differences_by_dataset(designed, baseline))

    assert (
        f"the count is {sum(designed.values())} of {len(designed)} against "
        f"{sum(baseline.values())}, with an interval from {low} to {high} "
        f"(p = {chance_of_difference(pairs):.2f}, and {by_dataset:.2f} with the datasets"
    ) in PAGE


@pytest.mark.parametrize("name", ["Designed tools", "Passthrough baseline", "No tools"])
def test_the_page_shows_the_outcome_of_each_condition(name: str) -> None:
    outcome = found(rf"^(\| {name} \| \d+ of 36 \|.*)$")

    assert outcome in PAGE
