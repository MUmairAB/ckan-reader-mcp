"""The run command, from its command line to its records, with an Ollama in memory."""

import ast
import json
import platform
from collections.abc import Iterator
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from eval.harness import run
from eval.harness.agent import CALL_LIMIT, RESULT_CHARACTERS, system_prompt
from eval.harness.conditions import CONDITIONS
from eval.harness.questions import Question, load_questions
from eval.harness.records import (
    RecordError,
    Run,
    note_start,
    open_run,
    require_complete,
    starts_file,
)
from eval.harness.review_record import Reviewed, Reviewer, ReviewRecord, content_sha256
from tests.harness.fake_ollama import MODEL, FakeOllama, run_command
from tests.support.recorded_answers import PROJECT_ROOT, SNAPSHOT_DIRECTORY

DEVELOPMENT = load_questions("development")
FIRST, SECOND = DEVELOPMENT[0], DEVELOPMENT[1]
COMMIT = "c0" * 20


@pytest.fixture
def ollama(monkeypatch: pytest.MonkeyPatch) -> FakeOllama:
    fake = FakeOllama()
    monkeypatch.setattr(run, "build_http_client", fake.client)
    monkeypatch.setattr(run, "measured_commit", lambda: COMMIT)
    monkeypatch.setattr(run, "machine", lambda: "A test machine")
    return fake


def command(tmp_path: Path, *more: str) -> list[str]:
    return run_command(tmp_path / "run.jsonl", "designed", *more)


@pytest.mark.parametrize("condition", CONDITIONS)
def test_a_run_asks_every_question_three_times(
    finished_runs: dict[str, Path], condition: str
) -> None:
    finished = Run.read(finished_runs[condition])

    require_complete(finished, "run")
    assert finished.settings.condition == condition
    assert [attempt.key for attempt in finished.attempts] == [
        (question.id, repeat) for repeat in (1, 2, 3) for question in DEVELOPMENT
    ]
    correct = sum(attempt.is_correct for attempt in finished.attempts)
    assert correct == {"designed": 54, "passthrough": 48, "no_tools": 0}[condition]
    assert {attempt.tries for attempt in finished.attempts} == {1}
    for attempt in finished.attempts:
        assert (attempt.tool_calls == 0) is (condition == "no_tools")
        assert attempt.prompt_tokens == 1_000 * (attempt.tool_calls + 1)


def test_the_seed_is_the_number_of_the_repeat(finished_runs: dict[str, Path]) -> None:
    """The baseline of these runs fails on dev-02 with seeds 1 and 2 only."""
    attempts = Run.read(finished_runs["passthrough"]).attempts

    correct = {
        attempt.repeat: attempt.is_correct for attempt in attempts if attempt.question == "dev-02"
    }

    assert correct == {1: False, 2: False, 3: True}


def test_the_settings_name_what_was_measured(ollama: FakeOllama, tmp_path: Path) -> None:
    assert run.main(command(tmp_path, "--context-tokens", "9000", "--pilot", "dev-01")) == 0

    settings = Run.read(tmp_path / "run.jsonl").settings
    assert settings.model.name == MODEL
    assert settings.model.sampling == {"top_k": "20"}
    assert settings.model_settings.context_tokens == 9_000
    assert settings.model_settings.thinks is None
    assert (settings.code_commit, settings.machine) == (COMMIT, "A test machine")
    assert (settings.call_limit, settings.characters_per_result) == (8, 4_000)
    assert settings.questions_reviewed == (FIRST.provenance == "human_reviewed")
    assert settings.questions_reviewed_by_model == (FIRST.provenance == "model_reviewed")
    assert settings.questions == ("dev-01",)
    assert all(body["options"]["num_ctx"] == 9_000 for body in ollama.chats)


def test_the_hashes_are_those_of_what_was_used(
    ollama: FakeOllama, finished_runs: dict[str, Path], tmp_path: Path
) -> None:
    recorded = {name: Run.read(path).settings for name, path in finished_runs.items()}
    assert run.main(command(tmp_path, "--pilot", "dev-01")) == 0

    asked = ollama.chats[1]
    system_message, listing = asked["messages"][0]["content"], asked["tools"]
    designed = recorded["designed"]
    assert designed.prompt_sha256 == sha256(system_message.encode()).hexdigest()
    assert designed.tools_sha256 == sha256(json.dumps(listing, sort_keys=True).encode()).hexdigest()
    assert len({settings.tools_sha256 for settings in recorded.values()}) == 3
    questions = PROJECT_ROOT / "eval" / "questions" / "development.json"
    manifest = SNAPSHOT_DIRECTORY / "manifest.json"
    for settings in recorded.values():
        assert settings.question_set_sha256 == sha256(questions.read_bytes()).hexdigest()
        assert settings.snapshot_manifest_sha256 == sha256(manifest.read_bytes()).hexdigest()


def test_a_record_holds_what_happened(ollama: FakeOllama, tmp_path: Path) -> None:
    """The model makes one call that fails and one that works, and says too much at the end."""
    replies: list[Any] = [
        {"tool_calls": [{"function": {"name": "query_table", "arguments": {}}}]},
        {"tool_calls": [{"function": {"name": "search_datasets", "arguments": {"query": "x"}}}]},
        {"content": f"It is {DEVELOPMENT[0].answer.value}.\nANSWER: marker-7f3a91"},
    ]
    ollama.says = list(replies)

    assert run.main(command(tmp_path, "--pilot", "dev-01")) == 0

    transcript = json.loads((tmp_path / "transcripts" / "run" / "dev-01-1.json").read_bytes())
    results = [call["result"] for call in transcript["transcript"]["calls"]]
    assert [len(reply["calls"]) for reply in transcript["replies"]] == [1, 1, 0]
    (attempt,) = Run.read(tmp_path / "run.jsonl").attempts
    assert attempt.model_dump(exclude={"seconds", "finished_at"}) == {
        "question": "dev-01",
        "category": "row_lookup",
        "repeat": 1,
        "is_correct": False,
        "is_correct_leniently": True,
        "label": "wrong_source",
        "tool_calls": 2,
        "tool_errors": 1,
        "result_characters": len("".join(results)),
        "prompt_tokens": 3_000,
        "reply_tokens": 30,
        "tries": 1,
    }


def test_the_model_is_loaded_before_the_first_question(ollama: FakeOllama, tmp_path: Path) -> None:
    assert run.main(command(tmp_path, "--pilot", "dev-01")) == 0

    first, second = ollama.chats[:2]
    assert first["messages"] == []
    assert second["messages"] != []
    assert first["options"] == second["options"]


def test_the_choice_about_thinking_reaches_the_model(ollama: FakeOllama, tmp_path: Path) -> None:
    assert run.main(command(tmp_path, "--pilot", "dev-01", "--thinking", "off")) == 0

    assert {body["think"] for body in ollama.chats} == {False}
    assert Run.read(tmp_path / "run.jsonl").settings.model_settings.thinks is False


def test_the_same_run_is_not_started_twice(
    ollama: FakeOllama,
    finished_runs: dict[str, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "first.jsonl").write_bytes(finished_runs["designed"].read_bytes())

    assert run.main(command(tmp_path)) == 1

    assert "first.jsonl already holds this run" in capsys.readouterr().err
    assert not (tmp_path / "run.jsonl").exists()


def test_transcripts_of_another_run_are_not_overwritten(
    ollama: FakeOllama, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    kept = tmp_path / "transcripts" / "run" / "dev-01-1.json"
    kept.parent.mkdir(parents=True)
    kept.write_text("kept", encoding="utf-8")

    assert run.main(command(tmp_path, "--pilot", "dev-01")) == 1

    assert "holds the transcripts of another run" in capsys.readouterr().err
    assert kept.read_text(encoding="utf-8") == "kept"


def test_records_and_transcripts_are_kept_apart(ollama: FakeOllama, tmp_path: Path) -> None:
    """What is published must not show a reviewer what a model answered."""
    ollama.spoils = lambda *_: "I think so.\nANSWER: marker-7f3a91"

    assert run.main(command(tmp_path, "--pilot", "dev-01")) == 0

    assert "marker-7f3a91" not in (tmp_path / "run.jsonl").read_text(encoding="utf-8")
    transcript = json.loads((tmp_path / "transcripts" / "run" / "dev-01-1.json").read_bytes())
    assert transcript["replies"][-1]["content"].endswith("marker-7f3a91")
    assert transcript["transcript"]["calls"][0]["tool"] == "search_datasets"
    (attempt,) = Run.read(tmp_path / "run.jsonl").attempts
    assert (attempt.is_correct, attempt.label) == (False, "wrong_answer")


def test_an_interrupted_run_is_continued_where_it_stopped(
    ollama: FakeOllama,
    finished_runs: dict[str, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    whole = finished_runs["designed"].read_text(encoding="utf-8").splitlines()
    file = tmp_path / "run.jsonl"
    file.write_text("\n".join(whole[:-4]) + "\n", encoding="utf-8")

    assert run.main(command(tmp_path)) == 0

    assert [
        line.split('"seconds"')[0] for line in file.read_text(encoding="utf-8").splitlines()
    ] == [line.split('"seconds"')[0] for line in whole]
    asked = {body["messages"][1]["content"] for body in ollama.chats[1:]}
    assert asked == {question.question for question in DEVELOPMENT[-4:]}
    assert {body["options"]["seed"] for body in ollama.chats[1:]} == {3}
    assert "54 of 54 attempts correct" in capsys.readouterr().out


def test_a_finished_run_asks_nothing(ollama: FakeOllama, tmp_path: Path) -> None:
    assert run.main(command(tmp_path, "--pilot", "dev-01")) == 0
    ollama.chats.clear()

    assert run.main(command(tmp_path, "--pilot", "dev-01")) == 0

    assert ollama.chats == []


def test_a_run_is_not_continued_with_other_settings(
    ollama: FakeOllama, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run.main(command(tmp_path, "--pilot", "dev-01")) == 0
    before = (tmp_path / "run.jsonl").read_bytes()

    assert run.main(command(tmp_path, "--pilot", "dev-01", "--reply-tokens", "100")) == 1

    assert "other settings (model_settings)" in capsys.readouterr().err
    assert (tmp_path / "run.jsonl").read_bytes() == before


def test_an_attempt_is_started_again_if_ollama_fails(ollama: FakeOllama, tmp_path: Path) -> None:
    ollama.failures = [500, 503]

    assert run.main(command(tmp_path, "--pilot", "dev-01")) == 0

    (attempt,) = Run.read(tmp_path / "run.jsonl").attempts
    assert (attempt.is_correct, attempt.tries) == (True, 3)


def test_attempts_lost_when_the_run_was_stopped_are_counted(
    ollama: FakeOllama, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Long attempts are stopped more often, and a new start is a second chance."""
    first, second = (question.question for question in DEVELOPMENT[:2])
    stops_at = [first, first, second]
    attempt = run.attempt

    async def stopped(condition: str, model: Any, text: str, *more: Any) -> Any:
        if stops_at and stops_at[0] == text:
            stops_at.pop(0)
            raise KeyboardInterrupt
        return await attempt(condition, model, text, *more)

    monkeypatch.setattr(run, "attempt", stopped)
    pilot = command(tmp_path, "--pilot", "dev-01", "dev-02", "dev-03")
    assert [run.main(pilot) for _ in range(3)] == [1, 1, 1]
    ollama.failures = [500]
    assert run.main(pilot) == 0

    attempts = Run.read(tmp_path / "run.jsonl").attempts
    assert [(each.question, each.tries) for each in attempts] == [
        ("dev-01", 3),
        ("dev-02", 3),
        ("dev-03", 1),
    ]
    # What kept count is gone once the run is complete.
    assert {path.name for path in tmp_path.iterdir()} == {"run.jsonl", "transcripts"}


def test_a_run_stops_if_ollama_goes_on_failing_and_records_nothing(
    ollama: FakeOllama, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ollama.failures = [500] * run.MOST_TRIES

    assert run.main(command(tmp_path, "--pilot", "dev-01", "dev-02")) == 1

    assert "the runner stopped" in capsys.readouterr().err
    assert Run.read(tmp_path / "run.jsonl").attempts == ()


@pytest.mark.parametrize(
    ("condition", "ended"),
    [
        # The scripted callers of this question need more than two calls.
        ("designed", (2, "step_limit")),
        ("passthrough", (2, "step_limit")),
        # The stand-in for the model has no answer without tools.
        ("no_tools", (0, "gave_up")),
    ],
)
def test_the_number_of_calls_can_be_set(
    ollama: FakeOllama, tmp_path: Path, condition: str, ended: tuple[int, str]
) -> None:
    file, pilot = tmp_path / "run.jsonl", ("--pilot", "dev-03")

    assert run.main(run_command(file, condition, *pilot, "--calls", "2")) == 0

    finished = Run.read(file)
    assert finished.settings.call_limit == 2
    assert [(each.tool_calls, each.label) for each in finished.attempts] == [ended]
    # The first request only loads the model.
    prompt = ollama.chats[1]["messages"][0]["content"]
    assert ("at most 2 tool calls" in prompt) is (condition != "no_tools")
    assert finished.settings.prompt_sha256 == run.sha256_hex(prompt.encode())
    assert prompt != system_prompt()
    # A run is not continued with another limit.
    assert run.main(run_command(file, condition, *pilot)) == 1


@pytest.mark.parametrize("number", ["0", "-1", "many"])
def test_a_run_needs_at_least_one_call(tmp_path: Path, number: str) -> None:
    with pytest.raises(SystemExit):
        run.main(command(tmp_path, "--calls", number))


def test_time_spent_on_a_failed_try_is_not_counted() -> None:
    ticks: Iterator[float] = iter([0.0, 100.0, 107.0])
    starts = iter([4, 5])
    fake = FakeOllama()
    fake.failures = [500]

    async def finish() -> run.Finished:
        async with fake.client() as http:
            return await run.finish_attempt(
                lambda seed: run.OllamaModel(http, MODEL, run.ModelSettings(), seed),
                "no_tools",
                DEVELOPMENT[0],
                1,
                run.FrozenPortal(run.Snapshot(SNAPSHOT_DIRECTORY)),
                lambda: next(ticks),
                lambda: next(starts),
            )

    finished = run.asyncio.run(finish())

    assert (finished.seconds, finished.tries) == (7.0, 5)


@pytest.mark.parametrize("split", ["held_out", "reserve"])
def test_questions_nobody_has_reviewed_are_not_run(
    ollama: FakeOllama,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    split: str,
) -> None:
    # Whatever a person has decided by now, the record of it is empty here.
    monkeypatch.setattr(run, "load_record", ReviewRecord)

    assert run.main(command(tmp_path, "--split", split)) == 1

    assert "run once, in full, after a review" in capsys.readouterr().err
    assert ollama.chats == []
    assert not (tmp_path / "run.jsonl").exists()


def as_reviewed(
    monkeypatch: pytest.MonkeyPatch, changed: dict[str, Question], by: Reviewer = "person"
) -> None:
    """Let every question but the second be accepted as it was, and the second be removed."""
    decided_at = datetime(2027, 1, 2, tzinfo=UTC)
    record = {
        question.id: Reviewed(
            question_sha256=content_sha256(question.model_copy(update={"split": "held_out"})),
            decision="remove" if question == SECOND else "accept",
            decided_at=decided_at,
            by=by,
        )
        for question in DEVELOPMENT
    }
    now = [
        changed.get(
            question.id,
            question.model_copy(
                update={"provenance": "human_reviewed" if by == "person" else "model_reviewed"}
                if question != SECOND
                else {"removed": "two rows fit"}
            ),
        ).model_copy(update={"split": "held_out"})
        for question in DEVELOPMENT
    ]
    monkeypatch.setattr(run, "load_questions", lambda _split: now)
    monkeypatch.setattr(run, "load_record", lambda: ReviewRecord(questions=record))


@pytest.mark.parametrize("by", ["person", "model"])
def test_a_reviewed_split_can_be_run_in_full_but_not_piloted(
    monkeypatch: pytest.MonkeyPatch, by: Reviewer
) -> None:
    as_reviewed(monkeypatch, {}, by)

    asked = [question.id for question in run.questions_to_ask("held_out", [])]

    assert asked == [question.id for question in DEVELOPMENT if question != SECOND]
    with pytest.raises(run.NotAllowedError, match=r"in full.* 0 of 18 wait"):
        run.questions_to_ask("held_out", ["dev-01"])


@pytest.mark.parametrize(
    "by_hand",
    [
        FIRST.model_copy(update={"provenance": "machine_proposed"}),
        FIRST.model_copy(update={"provenance": "model_reviewed"}),
        FIRST.model_copy(update={"provenance": "human_reviewed", "question": "Reworded?"}),
        FIRST.model_copy(update={"provenance": "human_reviewed", "removed": "too hard"}),
        SECOND.model_copy(update={"provenance": "human_reviewed"}),
        SECOND.model_copy(update={"question": "Reworded?", "removed": "two rows fit"}),
    ],
    ids=[
        "mark taken away",
        "other reviewer",
        "reworded",
        "left out",
        "put back",
        "reworded and left out",
    ],
)
def test_a_question_changed_by_hand_after_the_review_stops_the_run(
    monkeypatch: pytest.MonkeyPatch, by_hand: Question
) -> None:
    as_reviewed(monkeypatch, {by_hand.id: by_hand})

    with pytest.raises(run.NotAllowedError, match="1 of 18 wait"):
        run.questions_to_ask("held_out", [])


def test_a_withdrawn_question_is_not_asked_and_is_named(
    monkeypatch: pytest.MonkeyPatch, ollama: FakeOllama, tmp_path: Path
) -> None:
    withdrawn = DEVELOPMENT[0].model_copy(update={"removed": "two rows fit"})
    monkeypatch.setattr(run, "load_questions", lambda _split: [withdrawn, *DEVELOPMENT[1:]])

    asked = [question.id for question in run.questions_to_ask("development", [])]

    assert asked == [question.id for question in DEVELOPMENT[1:]]
    with pytest.raises(run.NotAllowedError, match="no such question: dev-01"):
        run.questions_to_ask("development", [withdrawn.id])
    assert run.main(command(tmp_path, "--pilot", "dev-02")) == 0
    assert Run.read(tmp_path / "run.jsonl").settings.withdrawn == {"dev-01": "two rows fit"}


def test_a_run_waits_while_ollama_serves_someone_else(
    ollama: FakeOllama, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ollama.loaded = ["other:12b"]

    assert run.main(command(tmp_path, "--pilot", "dev-01")) == 1

    assert "Ollama is in use with other:12b" in capsys.readouterr().err
    assert ollama.chats == []


def test_thinking_cannot_be_turned_on_in_a_model_without_it(
    ollama: FakeOllama, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run.main(command(tmp_path, "--thinking", "on")) == 1
    assert "no thinking to turn on" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("status", "commit", "refused"), [("", "abc", False), (" M src/x.py", "abc", True)]
)
def test_only_committed_code_is_measured(
    monkeypatch: pytest.MonkeyPatch, status: str, commit: str, refused: bool
) -> None:
    asked: list[tuple[str, ...]] = []

    def git(*command: str) -> str:
        asked.append(command)
        return status if command[1] == "status" else commit

    monkeypatch.setattr(run, "_output_of", git)
    if refused:
        with pytest.raises(run.NotAllowedError, match="commit the changes"):
            run.measured_commit()
    else:
        assert run.measured_commit() == commit
        measured = (
            *("--", "src", "eval/harness", "eval/questions", "eval/snapshot", "uv.lock"),
            ":(exclude)eval/harness/report.py",
            ":(exclude)eval/harness/comparison.py",
            ":(exclude)eval/harness/scripted.py",
            ":(exclude)eval/harness/review.py",
            ":(exclude)eval/harness/review_packet.html",
        )
        assert asked == [
            ("git", "status", "--porcelain", *measured),
            ("git", "log", "-1", "--format=%H", *measured),
        ]


def modules_used_by(module: str) -> set[str]:
    """Return the modules of the evaluation that a module imports, directly or through others."""
    used, waiting = set(), [module]
    while waiting:
        name = waiting.pop()
        path = PROJECT_ROOT / f"{name.replace('.', '/')}.py"
        if name in used or not path.is_file():
            continue
        used.add(name)
        for node in ast.walk(ast.parse(path.read_bytes())):
            if isinstance(node, ast.Import):
                waiting.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                waiting.extend(
                    [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
                )
    return {name for name in used if name.startswith("eval.")}


def test_a_run_does_not_use_what_is_left_out_of_its_commit() -> None:
    left_out = [path.removeprefix(":(exclude)") for path in run.NOT_MEASURED]

    used = modules_used_by("eval.harness.run")

    assert all((PROJECT_ROOT / path).is_file() for path in left_out)
    assert {"eval.harness.agent", "eval.harness.passthrough", "eval.harness.scoring"} < used
    assert not {path.removesuffix(".py").replace("/", ".") for path in left_out} & used


def test_a_record_file_with_a_repeated_or_foreign_line_is_refused(
    ollama: FakeOllama, tmp_path: Path
) -> None:
    assert run.main(command(tmp_path, "--pilot", "dev-01")) == 0
    file = tmp_path / "run.jsonl"
    settings, attempt = file.read_text(encoding="utf-8").splitlines()

    file.write_text(f"{settings}\n{attempt}\n{attempt}\n", encoding="utf-8")
    with pytest.raises(RecordError, match="more than one record of dev-01 repeat 1"):
        Run.read(file)
    file.write_text(f"{settings}\n{attempt.replace('dev-01', 'dev-02')}\n", encoding="utf-8")
    with pytest.raises(RecordError, match="should not have: dev-02 repeat 1"):
        Run.read(file)
    file.write_text(f"{settings}\n{attempt[:40]}", encoding="utf-8")
    with pytest.raises(RecordError, match="cannot be read"):
        Run.read(file)
    file.write_text("", encoding="utf-8")
    with pytest.raises(RecordError, match="cannot be read"):
        Run.read(file)


def test_a_new_record_file_starts_with_its_settings(ollama: FakeOllama, tmp_path: Path) -> None:
    assert run.main(command(tmp_path, "--pilot", "dev-01")) == 0
    settings = Run.read(tmp_path / "run.jsonl").settings

    left_over = tmp_path / "new" / "other.jsonl.starts"
    left_over.parent.mkdir()
    left_over.write_text("dev-01 1\n", encoding="utf-8")

    started = open_run(tmp_path / "new" / "other.jsonl", settings)

    assert started.missing == (("dev-01", 1),)
    assert Run.read(tmp_path / "new" / "other.jsonl") == started
    assert not left_over.exists()


@pytest.mark.parametrize(
    ("before", "count"),
    [("", 1), ("dev-01 1\n", 2), ("dev-01 1", 2), ("dev-01 1\ndev-0", 2), ("dev-01 11\n", 1)],
)
def test_a_start_is_counted_also_after_a_line_that_a_crash_cut_off(
    tmp_path: Path, before: str, count: int
) -> None:
    records = tmp_path / "run.jsonl"
    if before:
        starts_file(records).write_text(before, encoding="utf-8")

    assert note_start(records, ("dev-01", 1)) == count
    assert note_start(records, ("dev-01", 1)) == count + 1
    assert note_start(records, ("dev-02", 1)) == 1


def test_the_machine_is_described_without_its_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "_output_of", lambda *_: "A processor")

    described = run.machine()

    assert described.count(", ") >= 1
    assert platform.node() not in described


def test_the_documented_figures_are_those_of_the_harness() -> None:
    page = (PROJECT_ROOT / "docs" / "evaluation.md").read_text(encoding="utf-8")

    sizes = [len(load_questions(split)) for split in ("development", "held_out", "reserve")]
    assert sizes == [18, 36, 18]
    assert "72 questions about 24 datasets" in page
    assert "18 to develop the tools with, 36 held out" in page
    assert f"at most {CALL_LIMIT} tool calls" in page
    assert f"at most {RESULT_CHARACTERS:,} characters shown" in page
    for condition in CONDITIONS:
        assert f"| `{condition}` |" in page
