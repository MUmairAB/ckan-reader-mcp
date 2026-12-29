"""Write the report of a split from the records of its runs.

Usage: python -m eval.harness.report --out FILE RECORDS [RECORDS ...]

It needs no model and always writes the same page for the same records. From
the question files it takes only which questions share a dataset. For
each model it needs the designed tools and the baseline, run with the same
settings on the same code; the runs without tools are optional. It refuses
pilots, runs that are not complete, and two runs of one model under one
condition. It cannot know of a run that it is not given.
"""

import argparse
import statistics
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from eval.harness.comparison import (
    RESAMPLES,
    chance_by_dataset,
    chance_of_difference,
    interval_of_difference,
    interval_of_sum,
)
from eval.harness.conditions import CONDITIONS, NO_TOOLS
from eval.harness.questions import CATEGORIES, SPLITS, load_questions
from eval.harness.records import Attempt, RecordError, Run, RunSettings, require_complete
from eval.harness.scoring import FEWEST_CORRECT_REPEATS, LABELS, is_answered

DESIGNED, BASELINE = "designed", "passthrough"
CONDITION_NAMES = {
    DESIGNED: "Designed tools",
    BASELINE: "Passthrough baseline",
    NO_TOOLS: "No tools",
}
STANDING = {
    "development": "The tools, the baseline and the prompt are adjusted on these questions, so "
    "this page shows how that work stands. It is not a result.",
    "held_out": "The tools, the baseline and the prompt were not adjusted on these questions. "
    "The questions and the tools have the same author.",
    "reserve": "These questions were kept back for a run after a change to the tools.",
}
NOT_KNOWN = "not reported"
# Below this, chance alone is called an unlikely reason for a difference.
UNLIKELY = 0.05

# The runs of one model, by condition.
type Runs = Mapping[str, Run]


def attempts_by_question(run: Run) -> dict[str, list[Attempt]]:
    """Return each question's attempts, in the order the questions stand in the split."""
    grouped: dict[str, list[Attempt]] = {question: [] for question in run.settings.questions}
    for attempt in sorted(run.attempts, key=lambda attempt: attempt.repeat):
        grouped[attempt.question].append(attempt)
    return grouped


def answered(run: Run) -> dict[str, bool]:
    """Say of each question whether it counts as answered."""
    return {
        question: is_answered([attempt.score for attempt in attempts])
        for question, attempts in attempts_by_question(run).items()
    }


def answered_leniently(run: Run) -> int:
    """Return how many questions count as answered if the value may stand anywhere."""
    return sum(
        sum(attempt.is_correct_leniently for attempt in attempts) >= FEWEST_CORRECT_REPEATS
        for attempts in attempts_by_question(run).values()
    )


def grouped_runs(runs: Iterable[tuple[str, Run]]) -> dict[str, Runs]:
    """Sort runs by model and condition, and refuse what cannot be compared."""
    models: dict[str, dict[str, Run]] = defaultdict(dict)
    for name, run in runs:
        require_complete(run, name)
        conditions = models[run.settings.model.name]
        if run.settings.condition in conditions:
            raise RecordError(f"{name} is a second run of the same model and condition")
        conditions[run.settings.condition] = run
    if not models:
        raise RecordError("there are no runs to report")
    first = next(iter(next(iter(models.values())).values())).settings
    first_given: dict[str, tuple[str, str]] = {}
    for model, conditions in models.items():
        if lacking := {DESIGNED, BASELINE} - conditions.keys():
            raise RecordError(f"{model} has no run with: {', '.join(sorted(lacking))}")
        shared = conditions[DESIGNED].settings.shared
        prompt = conditions[DESIGNED].settings.prompt_sha256
        for condition, run in conditions.items():
            now = run.settings.shared
            changed = [name for name in now if now[name] != shared[name]]
            # Without tools there is a prompt of its own.
            if condition != NO_TOOLS and run.settings.prompt_sha256 != prompt:
                changed.append("prompt_sha256")
            if changed:
                raise RecordError(
                    f"the runs of {model} cannot be compared; they differ in {', '.join(changed)}"
                )
            given = first_given.setdefault(condition, run.settings.given)
            if run.settings.task != first.task or run.settings.given != given:
                raise RecordError(f"{model} was not given the same task as the model before it")
    return {model: _in_order(conditions) for model, conditions in models.items()}


def _in_order(conditions: Mapping[str, Run]) -> dict[str, Run]:
    return {name: conditions[name] for name in CONDITIONS if name in conditions}


def table(header: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    """Write a Markdown table whose first column holds text and the others figures."""
    lines = [header, ["---", *["---:"] * (len(header) - 1)], *rows]
    return "\n".join(f"| {' | '.join(map(str, line))} |" for line in lines)


def _mean(values: Sequence[int]) -> str:
    return f"{statistics.fmean(values):,.1f}"


def _mean_if_known(values: Sequence[int | None]) -> str:
    known = [value for value in values if value is not None]
    if not known:
        return NOT_KNOWN
    mean = f"{statistics.fmean(known):,.0f}"
    return mean if len(known) == len(values) else f"{mean} (of {len(known)} attempts)"


def _per_repeat(run: Run) -> str:
    repeats = range(1, run.settings.repeats + 1)
    correct = Counter(attempt.repeat for attempt in run.attempts if attempt.is_correct)
    return ", ".join(str(correct[repeat]) for repeat in repeats)


def outcome_table(runs: Runs) -> str:
    """Show how many questions were answered."""
    return table(
        ["Condition", "Answered", "Correct in repeat 1, 2, 3", "Answered, lenient score"],
        [
            [
                CONDITION_NAMES[condition],
                f"{sum(answered(run).values())} of {len(run.settings.questions)}",
                _per_repeat(run),
                answered_leniently(run),
            ]
            for condition, run in runs.items()
        ],
    )


def signed(number: int) -> str:
    """Write a difference with its sign, and none without one."""
    return f"{number:+d}" if number else "0"


def stated_chance(chance: float) -> str:
    """Write a p-value."""
    return f"= {chance:.3f}" if chance >= 0.001 else "< 0.001"


def verdict(difference: int, *evidence: tuple[tuple[int, int], float]) -> str:
    """Say who did better, and whether that could be chance.

    Every interval has to leave out 0 and every p-value has to be small: those
    over questions and those over datasets.
    """
    if difference == 0:
        return "**The designed tools did not do better.**"
    is_sure = all(chance < UNLIKELY and not low <= 0 <= high for (low, high), chance in evidence)
    better = "The designed tools" if difference > 0 else "The baseline"
    said = f"{better} did better." if is_sure else f"{better} did better, but this can be chance."
    return said if difference > 0 else f"**{said}**"


def differences_by_dataset(first: Mapping[str, bool], second: Mapping[str, bool]) -> list[int]:
    """Return for each dataset how many more of its questions the first condition answered."""
    dataset_of = {
        question.id: question.dataset for split in SPLITS for question in load_questions(split)
    }
    within: Counter[str] = Counter()
    for question in first:
        within[dataset_of[question]] += first[question] - second[question]
    return list(within.values())


def split_name(split: str) -> str:
    """Return the name of a split as a reader sees it."""
    return split.replace("_", "-")


def difference_text(model: str, runs: Runs) -> str:
    """Say what the difference between the two sets of tools is, and how sure it is."""
    designed, baseline = answered(runs[DESIGNED]), answered(runs[BASELINE])
    pairs = [(designed[question], baseline[question]) for question in designed]
    difference = sum(designed.values()) - sum(baseline.values())
    low, high = interval_of_difference(pairs)
    chance = chance_of_difference(pairs)
    by_dataset = differences_by_dataset(designed, baseline)
    dataset_low, dataset_high = interval_of_sum(by_dataset)
    dataset_chance = chance_by_dataset(by_dataset)
    said = verdict(difference, ((low, high), chance), ((dataset_low, dataset_high), dataset_chance))
    only_designed = sum(first and not second for first, second in pairs)
    only_baseline = sum(second and not first for first, second in pairs)
    return (
        f"With the designed tools, {model} answered {sum(designed.values())} of {len(pairs)} "
        f"{split_name(runs[DESIGNED].settings.split)} questions; with the passthrough baseline, "
        f"{sum(baseline.values())} of {len(pairs)}. "
        f"{said}\n\n"
        f"The difference is {signed(difference)} questions, with a 95% interval from "
        f"{signed(low)} to {signed(high)} (paired bootstrap over questions, {RESAMPLES:,} "
        f"resamples). {only_designed} questions were answered only with the designed tools and "
        f"{only_baseline} only with the baseline; the exact paired test gives p "
        f"{stated_chance(chance)}.\n\n"
        "That counts every question by itself, but questions about one dataset can succeed or fail "
        f"together. With the {len(by_dataset)} datasets as the units, the interval is from "
        f"{signed(dataset_low)} to {signed(dataset_high)}, and an exact sign-flip test gives p "
        f"{stated_chance(dataset_chance)}. Only if both p-values are below {UNLIKELY} and both "
        "intervals leave out 0 is a difference reported here without the remark that it can be "
        "chance."
    )


def effort_table(runs: Runs) -> str:
    """Show what an attempt took."""
    return table(
        [
            "Mean per attempt",
            "Tool calls",
            "Failed calls",
            "Characters returned by tools",
            "Prompt tokens",
            "Reply tokens",
            "Seconds (median)",
        ],
        [
            [
                CONDITION_NAMES[condition],
                _mean([attempt.tool_calls for attempt in run.attempts]),
                _mean([attempt.tool_errors for attempt in run.attempts]),
                f"{statistics.fmean(attempt.result_characters for attempt in run.attempts):,.0f}",
                _mean_if_known([attempt.prompt_tokens for attempt in run.attempts]),
                _mean_if_known([attempt.reply_tokens for attempt in run.attempts]),
                f"{statistics.median(attempt.seconds for attempt in run.attempts):,.0f}",
            ]
            for condition, run in runs.items()
        ],
    )


def category_table(runs: Runs) -> str:
    """Show the questions answered in each category."""
    first = next(iter(runs.values()))
    category = {attempt.question: attempt.category for attempt in first.attempts}
    sizes = Counter(category.values())
    counts = {
        condition: Counter(
            category[question] for question, is_yes in answered(run).items() if is_yes
        )
        for condition, run in runs.items()
    }
    return table(
        ["Category", "Questions", *(CONDITION_NAMES[condition] for condition in runs)],
        [
            [f"`{name}`", sizes[name], *(counts[condition][name] for condition in runs)]
            for name in CATEGORIES
            if sizes[name]
        ],
    )


def label_table(runs: Runs) -> str:
    """Show why attempts failed."""
    counts = {
        condition: Counter(attempt.label for attempt in run.attempts)
        for condition, run in runs.items()
    }
    return table(
        ["Why an attempt failed", *(CONDITION_NAMES[condition] for condition in runs)],
        [
            *([f"`{label}`", *(counts[name][label] for name in runs)] for label in LABELS),
            [
                "All failed attempts",
                *(
                    f"{len(run.attempts) - counts[name][None]} of {len(run.attempts)}"
                    for name, run in runs.items()
                ),
            ],
        ],
    )


def question_table(runs: Runs) -> str:
    """Show for each question how many of its repeats were correct."""
    grouped = {condition: attempts_by_question(run) for condition, run in runs.items()}
    first = next(iter(grouped.values()))
    return table(
        ["Question", "Category", *(CONDITION_NAMES[condition] for condition in runs)],
        [
            [
                question,
                f"`{attempts[0].category}`",
                *(
                    f"{sum(attempt.is_correct for attempt in by_question[question])} of "
                    f"{len(by_question[question])}"
                    for by_question in grouped.values()
                ),
            ]
            for question, attempts in first.items()
        ],
    )


def started_again(runs: Runs) -> str:
    """Say how many attempts were started more than once, and how many of them were correct."""
    told = []
    for condition, run in runs.items():
        again = [attempt for attempt in run.attempts if attempt.tries > 1]
        correct = sum(attempt.is_correct for attempt in again)
        told.append(f"{CONDITION_NAMES[condition]} {len(again)}")
        if again:
            told[-1] += f", of which {correct} correct"
    return "; ".join(told)


def settings_table(runs: Runs) -> str:
    """Show what the runs of one model were made with."""
    settings = runs[DESIGNED].settings
    model = settings.model
    thinks = {None: "as shipped", True: "on", False: "off"}[settings.model_settings.thinks]
    finished = [attempt.finished_at for run in runs.values() for attempt in run.attempts]
    sampling = ", ".join(f"{name} {value}" for name, value in model.sampling.items())
    return table(
        ["Setting", "Value"],
        [
            ["Model", f"`{model.name}`, {model.parameter_size}, {model.quantization}"],
            ["Digest", f"`{model.digest}`"],
            ["Format and engine", f"{model.format}, {model.engine}"],
            ["Ollama", settings.ollama_version],
            ["Sampling, as the model is shipped", sampling or "Ollama's defaults"],
            ["Thinking", thinks if model.can_think else "the model has none"],
            ["Context", f"{settings.model_settings.context_tokens:,} tokens"],
            ["Longest reply", f"{settings.model_settings.reply_tokens:,} tokens"],
            ["Tool calls allowed", settings.call_limit],
            ["Characters shown of a result", f"{settings.characters_per_result:,}"],
            ["Seeds", f"1 to {settings.repeats}"],
            ["Machine", settings.machine],
            ["Finished", f"{min(finished):%Y-%m-%d} to {max(finished):%Y-%m-%d}"],
            ["Attempts started more than once, as far as recorded", started_again(runs)],
            ["Code", f"`{settings.code_commit}`"],
        ],
    ).replace("---:", "---")


def model_section(model: str, runs: Runs) -> str:
    """Write everything about one model."""
    return "\n\n".join(
        [
            f"## {model}",
            outcome_table(runs),
            difference_text(model, runs),
            category_table(runs),
            label_table(runs),
            effort_table(runs),
            "Prompt tokens are added up over all replies of an attempt. The model reads the whole "
            "conversation again for each reply, so a longer attempt counts its beginning several "
            "times. Ollama does not say how many tokens the tools' results alone have.",
            "### Each question",
            question_table(runs),
            "### Settings",
            settings_table(runs),
        ]
    )


def reviewed_by_a_model(settings: RunSettings) -> str:
    """Say it if a language model did the review, and what that is worth."""
    if not settings.questions_reviewed_by_model:
        return ""
    return (
        " A language model that took no part in the tuning had reviewed "
        f"{settings.questions_reviewed_by_model}; it can have the same blind spots as the one that "
        "proposed them."
    )


def report(runs: Iterable[tuple[str, Run]]) -> str:
    """Return the whole page as Markdown."""
    models = grouped_runs(runs)
    settings = next(iter(models.values()))[DESIGNED].settings
    asked = len(settings.questions)
    split = split_name(settings.split)
    withdrawn = [f"- {name}: {reason}" for name, reason in settings.withdrawn.items()]
    # One run of each condition; in what it was given, every model's is the same.
    conditions = _in_order(
        {name: run for runs_of_one in models.values() for name, run in runs_of_one.items()}
    )
    from_memory = (
        "It is also asked without any tools, to answer from memory. That shows whether the "
        "questions need the data. "
        if NO_TOOLS in conditions
        else ""
    )
    sections = [
        f"# Evaluation on the {split} questions",
        f"Written by `eval/harness/report.py` from the run records. {STANDING[settings.split]}",
        f"A local model tries to answer {asked} questions from a recorded copy of the City of "
        "Toronto Open Data portal: with this project's five tools, and with a baseline that offers "
        f"the portal's API as one tool. Everything else is the same. {from_memory}"
        f"Each question is asked {settings.repeats} times and counts as answered if at least "
        f"{FEWEST_CORRECT_REPEATS} answers are correct. [The rubric](../questions/rubric.md) says "
        "which answers are, and what the reasons for a failure mean. The lenient score also "
        "accepts the right value anywhere in the final message.",
        *(model_section(model, runs_of_one) for model, runs_of_one in models.items()),
        "## What to keep in mind",
        "\n".join(
            [
                "- A language model proposed the questions and their reference answers, and a "
                "script recomputes every answer from the recorded data. A person had reviewed "
                f"{settings.questions_reviewed} of the {asked} when they were run."
                + reviewed_by_a_model(settings),
                "- Aggregate questions favour the designed tools by construction. They are one "
                "category in six.",
                "- The recorded portal ranks search results by simple rules of its own, so their "
                "order can differ from the live portal's. That holds for both sets of tools.",
                "- The datasets are a second random draw. The rubric says why the first was "
                "discarded.",
                "- Times depend on the machine and on what else it was doing.",
            ]
        ),
        "## Withdrawn questions",
        "\n".join(withdrawn) or "None.",
        "## What was run",
        table(
            ["File", "SHA-256"],
            [
                ["Questions", f"`{settings.question_set_sha256}`"],
                ["Snapshot manifest", f"`{settings.snapshot_manifest_sha256}`"],
                ["System prompt with either set of tools", f"`{settings.prompt_sha256}`"],
                *(
                    ["System prompt without tools", f"`{run.settings.prompt_sha256}`"]
                    for name, run in conditions.items()
                    if name == NO_TOOLS
                ),
                *(
                    [f"Tool listing, {CONDITION_NAMES[name]}", f"`{run.settings.tools_sha256}`"]
                    for name, run in conditions.items()
                    if name in (DESIGNED, BASELINE)
                ),
            ],
        ).replace("---:", "---"),
    ]
    return "\n\n".join(sections) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """Write the report."""
    parser = argparse.ArgumentParser(description="Write the report of a split.")
    parser.add_argument("records", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    arguments = parser.parse_args(argv)
    try:
        page = report((path.name, Run.read(path)) for path in arguments.records)
    except RecordError as error:
        print(f"stopped: {error}", file=sys.stderr)
        return 1
    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    arguments.out.write_text(page, encoding="utf-8", newline="\n")
    print(f"written to {arguments.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
