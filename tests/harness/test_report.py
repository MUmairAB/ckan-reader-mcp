"""The report says what the records hold, and refuses records that would mislead."""

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import pytest

from eval.harness.records import Attempt, RecordError, Run, RunSettings
from eval.harness.report import main, report, verdict
from tests.harness.fake_ollama import DIGEST, MODEL

type Runs = dict[str, Run]

# The same name can stand for other weights after an update.
OTHER_WEIGHTS = {
    "name": MODEL,
    "digest": DIGEST[::-1],
    "size_bytes": 900,
    "format": "gguf",
    "engine": "ggml",
    "parameter_size": "1.0B",
    "quantization": "Q4_K_M",
    "sampling": {"top_k": "20"},
    "can_think": False,
}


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
        f"With the designed tools, {MODEL} answered 18 of 18 development questions; "
        "with the passthrough baseline, 16 of 18."
    ) in text
    assert "The difference is +2 questions, with a 95% interval from 0 to +5" in text
    assert "2 questions were answered only with the designed tools and 0 only with" in text
    assert "the exact paired test gives p = 0.500" in text
    # dev-01 to dev-03 are about one dataset and dev-04 is about another.
    assert "With the 6 datasets as the units, the interval is from 0 to +4" in text
    assert "an exact sign-flip test gives p = 0.500" in text
    assert row(text, "`wrong_answer`") == ["0", "2", "0"]
    assert row(text, "`gave_up`") == ["0", "4", "54"]
    assert row(text, "All failed attempts") == ["0 of 54", "6 of 54", "54 of 54"]
    assert row(text, "dev-02")[1:] == ["3 of 3", "1 of 3", "0 of 3"]
    assert row(text, "dev-04")[1:] == ["3 of 3", "0 of 3", "0 of 3"]
    assert row(text, "`extreme`") == ["3", "3", "2", "0"]


def test_the_effort_is_that_of_the_attempts(runs: Runs) -> None:
    """Every figure differs from the others, so that none can stand in another's place."""
    effort = with_attempts(
        runs["designed"],
        lambda attempt: {
            "tool_calls": 2 * attempt.repeat,
            "tool_errors": attempt.repeat - 1,
            "result_characters": 1_000 * attempt.repeat,
            "prompt_tokens": 5_000 * attempt.repeat,
            "reply_tokens": 100 * attempt.repeat,
            "seconds": {1: 1.0, 2: 7.0, 3: 90.0}[attempt.repeat],
        },
    )

    text = page([effort, runs["passthrough"]])

    assert "| Designed tools | 4.0 | 1.0 | 2,000 | 10,000 | 200 | 7 |" in text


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
    reviewed = f"A person had reviewed {settings.questions_reviewed} of the 18 when they were run"
    assert reviewed in text


@pytest.mark.parametrize("number", [0, 17])
def test_a_models_review_is_told_apart_from_a_persons(runs: Runs, number: int) -> None:
    review = {"questions_reviewed": 0, "questions_reviewed_by_model": number}

    text = page(with_settings(run, **review) for run in runs.values())

    assert "A person had reviewed 0 of the 18 when they were run." in text
    said = "A language model that took no part in the tuning had reviewed 17;"
    assert (said in text) is (number == 17)


@pytest.mark.parametrize(
    ("can_think", "thinks", "stated"),
    [
        (True, None, "as shipped"),
        (True, True, "on"),
        (True, False, "off"),
        (False, None, "the model has none"),
    ],
)
def test_the_choice_about_thinking_is_stated(
    runs: Runs, can_think: bool, thinks: bool | None, stated: str
) -> None:
    model = runs["designed"].settings.model.model_dump() | {"can_think": can_think}
    chosen = [
        with_settings(run, model=model, model_settings={"thinks": thinks}) for run in runs.values()
    ]

    assert row(page(chosen), "Thinking") == [stated]


def test_withdrawn_questions_are_listed(runs: Runs) -> None:
    changed = [with_settings(run, withdrawn={"dev-99": "two rows fit"}) for run in runs.values()]

    assert "## Withdrawn questions\n\n- dev-99: two rows fit\n" in page(changed)
    assert "## Withdrawn questions\n\nNone.\n" in page(runs.values())


@pytest.mark.parametrize(
    ("split", "stated"),
    [
        ("development", "It is not a result."),
        ("held_out", "The tools, the baseline and the prompt were not adjusted on these"),
        ("reserve", "These questions were kept back"),
    ],
)
def test_the_standing_of_the_split_is_stated(runs: Runs, split: str, stated: str) -> None:
    text = page([with_settings(run, split=split) for run in runs.values()])

    assert text.startswith(f"# Evaluation on the {split.replace('_', '-')} questions\n")
    assert stated in text


@pytest.mark.parametrize(
    ("won", "lost", "said"),
    [
        (18, 0, "The designed tools did better."),
        (7, 0, "The designed tools did better."),
        # The intervals are above zero, but both tests give p = 0.125.
        (4, 0, "The designed tools did better, but this can be chance."),
        (2, 1, "The designed tools did better, but this can be chance."),
        # Two won and one lost in every dataset: each dataset speaks for the designed tools, but
        # over the questions p = 0.24.
        (12, 6, "The designed tools did better, but this can be chance."),
        (3, 3, "**The designed tools did not do better.**"),
        (0, 0, "**The designed tools did not do better.**"),
        (1, 3, "**The baseline did better, but this can be chance.**"),
        (0, 4, "**The baseline did better, but this can be chance.**"),
        (0, 9, "**The baseline did better.**"),
    ],
)
def test_the_verdict_claims_no_more_than_the_figures(
    runs: Runs, won: int, lost: int, said: str
) -> None:
    # One question of each dataset in turn, so that the wins are spread over the datasets.
    in_order = runs["designed"].settings.questions
    questions = [question for start in range(3) for question in in_order[start::3]]
    lost_by = {"designed": questions[:lost], "passthrough": questions[lost : lost + won]}
    played = [
        with_attempts(
            runs["designed"],
            lambda attempt, failed=failed: {"is_correct": attempt.question not in failed},
        )
        for failed in lost_by.values()
    ]

    text = page([played[0], Run(runs["passthrough"].settings, played[1].attempts)])

    assert f" {said}\n\nThe difference is {won - lost:+d}".replace("+0", "0") in text


CLEAR = ((1, 9), 0.01)


@pytest.mark.parametrize(
    ("over_questions", "over_datasets", "is_sure"),
    [
        (CLEAR, CLEAR, True),
        (((1, 9), 0.05), CLEAR, False),
        (((0, 9), 0.01), CLEAR, False),
        (CLEAR, ((1, 9), 0.05), False),
        (CLEAR, ((0, 9), 0.01), False),
    ],
)
def test_every_figure_has_to_speak_for_a_win(
    over_questions: tuple[tuple[int, int], float],
    over_datasets: tuple[tuple[int, int], float],
    is_sure: bool,
) -> None:
    said = verdict(5, over_questions, over_datasets)

    assert said == f"The designed tools did better{'' if is_sure else ', but this can be chance'}."


def test_wins_on_few_datasets_can_be_chance(runs: Runs) -> None:
    """Nine questions are won, but they are about three datasets."""
    won = runs["designed"].settings.questions[:9]
    baseline = with_attempts(
        runs["passthrough"], lambda attempt: {"is_correct": attempt.question not in won}
    )

    text = page([runs["designed"], baseline])

    assert "The designed tools did better, but this can be chance." in text
    assert "the exact paired test gives p = 0.004." in text
    assert "an exact sign-flip test gives p = 0.250." in text


def test_the_runs_without_tools_can_be_left_out(runs: Runs) -> None:
    assert "No tools" in (whole := page(runs.values()))
    assert "also asked without any tools" in whole
    del runs["no_tools"]

    text = page(runs.values())

    assert "No tools" not in text
    assert "without any tools" not in text


def test_the_prompt_without_tools_is_another_one_and_is_named(runs: Runs) -> None:
    prompts = {name: run.settings.prompt_sha256 for name, run in runs.items()}

    text = page(runs.values())

    assert prompts["designed"] == prompts["passthrough"] != prompts["no_tools"]
    assert row(text, "System prompt with either set of tools") == [f"`{prompts['designed']}`"]
    assert row(text, "System prompt without tools") == [f"`{prompts['no_tools']}`"]


def test_a_second_model_can_be_the_only_one_asked_without_tools(runs: Runs) -> None:
    model = runs["designed"].settings.model.model_dump() | {"name": "other:2b"}
    others = [with_settings(run, model=model) for run in runs.values()]

    text = page([runs["designed"], runs["passthrough"], *others])

    assert "also asked without any tools" in text
    assert len(row(text, "System prompt without tools")) == 1


def test_a_defeat_is_said_as_plainly_as_a_win(runs: Runs) -> None:
    designed, baseline = runs["designed"], runs["passthrough"]
    swapped = [Run(designed.settings, baseline.attempts), Run(baseline.settings, designed.attempts)]

    text = page(swapped)

    assert "answered 16 of 18 development questions; with the passthrough" in text
    assert "with the passthrough baseline, 18 of 18." in text
    assert "**The baseline did better, but this can be chance.**" in text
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

    assert "(of 51 attempts)" in page([silent, runs["passthrough"]])
    mute = with_attempts(runs["designed"], lambda _: {"prompt_tokens": None})
    assert "| not reported |" in page([mute, runs["passthrough"]])


def test_what_was_started_again_is_stated(runs: Runs) -> None:
    again = with_attempts(
        runs["designed"], lambda attempt: {"tries": 3 if attempt.question == "dev-01" else 1}
    )

    text = page([again, runs["passthrough"]])

    (told,) = row(text, "Attempts started more than once, as far as recorded")
    assert told == "Designed tools 3, of which 3 correct; Passthrough baseline 0"


def test_what_was_started_again_and_failed_is_not_called_correct(runs: Runs) -> None:
    """The baseline fails on dev-04 always and on dev-02 twice."""
    again = with_attempts(
        runs["passthrough"],
        lambda attempt: {"tries": 2 if attempt.question in ("dev-02", "dev-04") else 1},
    )

    (told,) = row(
        page([runs["designed"], again]), "Attempts started more than once, as far as recorded"
    )

    assert told == "Designed tools 0; Passthrough baseline 6, of which 1 correct"


def test_the_limits_of_the_run_are_stated(runs: Runs) -> None:
    limits = {"call_limit": 12, "characters_per_result": 5_000, "repeats": 3}

    text = page([with_settings(run, **limits) for run in runs.values()])

    assert row(text, "Tool calls allowed") == ["12"]
    assert row(text, "Characters shown of a result") == ["5,000"]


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
        {"model": OTHER_WEIGHTS},
    ],
    ids=lambda changes: next(iter(changes)),
)
def test_conditions_run_with_other_settings_are_refused(
    runs: Runs, changes: dict[str, Any]
) -> None:
    other = with_settings(runs["passthrough"], **changes)

    assert f"they differ in {next(iter(changes))}" in refused([runs["designed"], other])


@pytest.mark.parametrize(
    "changes",
    [
        {"code_commit": "another"},
        {"ollama_version": "0.41.0"},
        {"question_set_sha256": "another"},
    ],
    ids=lambda changes: next(iter(changes)),
)
def test_a_run_without_tools_must_share_the_rest_of_the_settings(
    runs: Runs, changes: dict[str, Any]
) -> None:
    runs["no_tools"] = with_settings(runs["no_tools"], **changes)

    assert f"they differ in {next(iter(changes))}" in refused(runs.values())


@pytest.mark.parametrize("condition", ["designed", "no_tools"])
def test_two_models_must_get_the_same_prompt_in_each_condition(runs: Runs, condition: str) -> None:
    model = runs["designed"].settings.model.model_dump() | {"name": "other:2b"}
    others = {name: with_settings(run, model=model) for name, run in runs.items()}
    # Both sets of tools have one prompt, so a change of one of them is a change of both.
    for name in {"designed": ("designed", "passthrough")}.get(condition, (condition,)):
        others[name] = with_settings(others[name], prompt_sha256="another")

    assert "other:2b was not given the same task" in refused([*runs.values(), *others.values()])


@pytest.mark.parametrize(
    "changes",
    [
        {"question_set_sha256": "another"},
        {"snapshot_manifest_sha256": "another"},
        {"tools_sha256": "another"},
        {"call_limit": 9},
        {"characters_per_result": 8_000},
    ],
    ids=lambda changes: next(iter(changes)),
)
def test_models_given_another_task_are_refused(runs: Runs, changes: dict[str, Any]) -> None:
    model = runs["designed"].settings.model.model_dump() | {"name": "other:2b"}
    others = [with_settings(run, model=model, **changes) for run in runs.values()]

    assert "other:2b was not given the same task" in refused([*runs.values(), *others])


def test_the_command_names_the_file_it_refuses(
    finished_runs: dict[str, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = finished_runs["designed"].read_text(encoding="utf-8").splitlines()
    cut = tmp_path / "cut.jsonl"
    cut.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")

    out = tmp_path / "report.md"
    assert main([str(cut), str(finished_runs["passthrough"]), "--out", str(out)]) == 1

    assert "cut.jsonl is incomplete" in capsys.readouterr().err
    assert not out.exists()
