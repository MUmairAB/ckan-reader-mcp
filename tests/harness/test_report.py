"""The report says what the records hold, and refuses records that would mislead."""

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import pytest

from eval.harness.records import Attempt, RecordError, Run, RunSettings
from eval.harness.report import main, report
from tests.harness.fake_ollama import MODEL

type Runs = dict[str, Run]


@pytest.fixture
def runs(finished_runs: dict[str, Path]) -> Runs:
    return {condition: Run.read(path) for condition, path in finished_runs.items()}


def with_settings(run: Run, **changes: Any) -> Run:
    settings = RunSettings.model_validate(run.settings.model_dump() | changes)
    return Run(settings, run.attempts)


def with_attempts(run: Run, change: Callable[[Attempt], dict[str, Any]]) -> Run:
    changed = (attempt.model_copy(update=change(attempt)) for attempt in run.attempts)
    return Run(run.settings, tuple(changed))


def page(runs: Iterable[Run]) -> str:
    return report((f"run {number}", run) for number, run in enumerate(runs, 1))


def row(text: str, begins: str) -> list[str]:
    """Return the cells of the one table row that begins with a text."""
    (line,) = [line for line in text.splitlines() if line.startswith(f"| {begins} |")]
    return [cell.strip() for cell in line.strip("|").split("|")][1:]


def test_the_report_is_written_from_the_record_files(
    finished_runs: dict[str, Path], tmp_path: Path
) -> None:
    files = [str(path) for path in finished_runs.values()]

    assert main([*files, "--out", str(tmp_path / "a" / "report.md")]) == 0
    assert main([*reversed(files), "--out", str(tmp_path / "b.md")]) == 0

    written = (tmp_path / "a" / "report.md").read_bytes()
    assert written == (tmp_path / "b.md").read_bytes()
    assert b"\r" not in written


def test_the_figures_are_those_of_the_runs(runs: Runs) -> None:
    """The baseline fails on dev-02 twice, on dev-03 once and on dev-04 always."""
    text = page(runs.values())

    assert "| Designed tools | 18 of 18 | 18, 18, 18 | 18 |" in text
    assert "| Passthrough baseline | 16 of 18 | 15, 16, 17 | 16 |" in text
    assert "| No tools | 0 of 18 | 0, 0, 0 | 0 |" in text
    assert (
        f"With the designed tools, {MODEL} answered 18 of 18 questions; "
        "with the passthrough baseline, 16 of 18."
    ) in text
    assert "The difference is +2 questions, with a 95% interval from 0 to +5" in text
    assert "2 questions were answered only with the designed tools and 0 only with" in text
    assert "the exact paired test gives p = 0.500" in text
    assert "the interval includes no difference at all" in text
    assert row(text, "`wrong_answer`") == ["0", "2", "0"]
    assert row(text, "`gave_up`") == ["0", "4", "54"]
    assert row(text, "All failed attempts") == ["0 of 54", "6 of 54", "54 of 54"]
    assert row(text, "dev-02")[1:] == ["3 of 3", "1 of 3", "0 of 3"]
    assert row(text, "dev-04")[1:] == ["3 of 3", "0 of 3", "0 of 3"]
    assert row(text, "`extreme`") == ["3", "3", "2", "0"]


def test_every_category_and_every_question_has_a_row(runs: Runs) -> None:
    text = page(runs.values())

    categories = ("catalogue_lookup", "row_lookup", "filtered_count", "extreme", "aggregate")
    assert [row(text, f"`{name}`")[0] for name in (*categories, "two_step")] == ["3"] * 6
    for question in runs["designed"].settings.questions:
        assert len(row(text, question)) == 4


def test_the_settings_are_stated(runs: Runs) -> None:
    text = page(runs.values())

    settings = runs["designed"].settings
    for value in (
        settings.model.digest,
        settings.ollama_version,
        settings.machine,
        settings.code_commit,
        settings.question_set_sha256,
        settings.prompt_sha256,
        settings.tools_sha256,
        runs["passthrough"].settings.tools_sha256,
        "16,384 tokens",
        "4,096 tokens",
        "top_k 20",
        "Q4_K_M",
    ):
        assert value in text
    assert "0 of the 18 questions and their reference answers had been reviewed" in text


def test_the_runs_without_tools_can_be_left_out(runs: Runs) -> None:
    del runs["no_tools"]

    assert "No tools" not in page(runs.values())


def test_a_defeat_is_said_as_plainly_as_a_win(runs: Runs) -> None:
    designed, baseline = runs["designed"], runs["passthrough"]
    swapped = [Run(designed.settings, baseline.attempts), Run(baseline.settings, designed.attempts)]

    text = page(swapped)

    assert "answered 16 of 18 questions; with the passthrough baseline, 18 of 18." in text
    assert "**The designed tools did not do better.**" in text
    assert "The difference is -2 questions, with a 95% interval from -5 to 0" in text


def test_a_draw_is_no_win(runs: Runs) -> None:
    designed, baseline = runs["designed"], runs["passthrough"]

    text = page([designed, Run(baseline.settings, designed.attempts)])

    assert "**The designed tools did not do better.**" in text
    assert "The difference is 0 questions, with a 95% interval from 0 to 0" in text


def test_a_clear_difference_is_said_without_reserve(runs: Runs) -> None:
    lost = with_attempts(runs["passthrough"], lambda _: {"is_correct": False, "label": "gave_up"})

    text = page([runs["designed"], lost])

    assert "The designed tools did better.\n" in text
    assert "gives p < 0.001" in text


def test_the_lenient_score_is_counted_by_the_same_rule(runs: Runs) -> None:
    lenient = with_attempts(
        runs["passthrough"],
        lambda attempt: {
            "is_correct_leniently": attempt.is_correct
            or (attempt.question == "dev-04" and attempt.repeat < 3)
        },
    )

    assert "| Passthrough baseline | 16 of 18 | 15, 16, 17 | 17 |" in page(
        [runs["designed"], lenient]
    )


def test_unknown_token_counts_are_not_guessed(runs: Runs) -> None:
    silent = with_attempts(
        runs["designed"],
        lambda attempt: {"prompt_tokens": None} if attempt.question == "dev-01" else {},
    )

    assert "not reported" in page([silent, runs["passthrough"]])


def test_what_was_started_again_is_stated(runs: Runs) -> None:
    again = with_attempts(
        runs["designed"], lambda attempt: {"tries": 3 if attempt.question == "dev-01" else 1}
    )

    text = page([again, runs["passthrough"]])

    assert row(text, "Attempts started again because Ollama failed") == ["6"]


def test_two_models_each_have_a_part(runs: Runs) -> None:
    model = runs["designed"].settings.model.model_dump() | {"name": "other:2b"}
    others = [with_settings(run, model=model) for run in runs.values()]

    text = page([*runs.values(), *others])

    assert f"\n## {MODEL}\n" in text
    assert "\n## other:2b\n" in text


def refused(runs: Iterable[Run]) -> str:
    with pytest.raises(RecordError) as problem:
        page(runs)
    return str(problem.value)


def test_an_incomplete_run_is_refused(runs: Runs) -> None:
    designed = runs["designed"]
    cut = Run(designed.settings, designed.attempts[:-2])

    assert "run 1 is incomplete; missing are dev-17 repeat 3, dev-18 repeat 3" in refused(
        [cut, runs["passthrough"]]
    )


def test_a_pilot_is_refused(runs: Runs) -> None:
    pilot = with_settings(runs["designed"], is_pilot=True)

    assert "run 1 is a pilot" in refused([pilot, runs["passthrough"]])


def test_a_second_run_of_the_same_condition_is_refused(runs: Runs) -> None:
    assert "run 4 is a second run" in refused([*runs.values(), runs["designed"]])


@pytest.mark.parametrize("missing", ["designed", "passthrough"])
def test_one_set_of_tools_alone_is_refused(runs: Runs, missing: str) -> None:
    del runs[missing]

    assert f"has no run with: {missing}" in refused(runs.values())


def test_no_runs_are_no_report() -> None:
    assert "no runs" in refused([])


@pytest.mark.parametrize(
    "changes",
    [
        {"code_commit": "another"},
        {"ollama_version": "0.41.0"},
        {"machine": "another"},
        {"model_settings": {"context_tokens": 8_192}},
        {"snapshot_manifest_sha256": "another"},
        {"prompt_sha256": "another"},
        {"question_set_sha256": "another"},
        {"call_limit": 9},
    ],
    ids=lambda changes: next(iter(changes)),
)
def test_conditions_run_with_other_settings_are_refused(
    runs: Runs, changes: dict[str, Any]
) -> None:
    other = with_settings(runs["passthrough"], **changes)

    assert f"they differ in {next(iter(changes))}" in refused([runs["designed"], other])


@pytest.mark.parametrize("changed", ["prompt_sha256", "question_set_sha256", "tools_sha256"])
def test_models_given_another_task_are_refused(runs: Runs, changed: str) -> None:
    model = runs["designed"].settings.model.model_dump() | {"name": "other:2b"}
    others = [with_settings(run, model=model, **{changed: "another"}) for run in runs.values()]

    assert "other:2b was not given the same task" in refused([*runs.values(), *others])


def test_the_command_names_the_file_it_refuses(
    finished_runs: dict[str, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = finished_runs["designed"].read_text().splitlines()
    cut = tmp_path / "cut.jsonl"
    cut.write_text("\n".join(lines[:-1]) + "\n")

    out = tmp_path / "report.md"
    assert main([str(cut), str(finished_runs["passthrough"]), "--out", str(out)]) == 1

    assert "cut.jsonl is incomplete" in capsys.readouterr().err
    assert not out.exists()
