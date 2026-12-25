"""The run command, from its command line to its records, with an Ollama in memory."""

import json
import platform
from collections.abc import Iterator
from pathlib import Path

import pytest

from eval.harness import run
from eval.harness.agent import CALL_LIMIT, RESULT_CHARACTERS
from eval.harness.conditions import CONDITIONS
from eval.harness.questions import Question, load_questions
from eval.harness.records import RecordError, Run, open_run, require_complete
from tests.harness.fake_ollama import MODEL, FakeOllama, run_command
from tests.support.recorded_answers import PROJECT_ROOT, SNAPSHOT_DIRECTORY

DEVELOPMENT = load_questions("development")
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
    assert settings.questions_reviewed == 0
    assert all(body["options"]["num_ctx"] == 9_000 for body in ollama.chats)


def test_records_and_transcripts_are_kept_apart(ollama: FakeOllama, tmp_path: Path) -> None:
    """What is published must not show a reviewer what a model answered."""
    ollama.spoils = lambda *_: "I think so.\nANSWER: marker-7f3a91"

    assert run.main(command(tmp_path, "--pilot", "dev-01")) == 0

    assert "marker-7f3a91" not in (tmp_path / "run.jsonl").read_text()
    transcript = json.loads((tmp_path / "transcripts" / "run" / "dev-01-1.json").read_text())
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
    whole = finished_runs["designed"].read_text().splitlines()
    file = tmp_path / "run.jsonl"
    file.write_text("\n".join(whole[:-4]) + "\n")

    assert run.main(command(tmp_path)) == 0

    assert [line.split('"seconds"')[0] for line in file.read_text().splitlines()] == [
        line.split('"seconds"')[0] for line in whole
    ]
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


def test_a_run_stops_if_ollama_goes_on_failing_and_records_nothing(
    ollama: FakeOllama, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ollama.failures = [500] * run.MOST_TRIES

    assert run.main(command(tmp_path, "--pilot", "dev-01", "dev-02")) == 1

    assert "the runner stopped" in capsys.readouterr().err
    assert Run.read(tmp_path / "run.jsonl").attempts == ()


def test_time_spent_on_a_failed_try_is_not_counted() -> None:
    ticks: Iterator[float] = iter([0.0, 100.0, 107.0])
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
            )

    finished = run.asyncio.run(finish())

    assert (finished.seconds, finished.tries) == (7.0, 2)


@pytest.mark.parametrize("split", ["held_out", "reserve"])
def test_questions_nobody_has_reviewed_are_not_run(
    ollama: FakeOllama, tmp_path: Path, capsys: pytest.CaptureFixture[str], split: str
) -> None:
    assert run.main(command(tmp_path, "--split", split)) == 1

    assert "after a person has reviewed them" in capsys.readouterr().err
    assert ollama.chats == []
    assert not (tmp_path / "run.jsonl").exists()


def reviewed(split: str) -> list[Question]:
    changed = {"split": split, "provenance": "human_reviewed"}
    return [question.model_copy(update=changed) for question in DEVELOPMENT]


def test_a_reviewed_split_can_be_run_in_full_but_not_piloted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run, "load_questions", reviewed)

    assert len(run.questions_to_ask("held_out", [])) == 18
    with pytest.raises(run.NotAllowedError, match="in full"):
        run.questions_to_ask("held_out", ["dev-01"])


def test_a_withdrawn_question_is_not_asked_and_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    withdrawn = DEVELOPMENT[0].model_copy(update={"removed": "two rows fit"})
    monkeypatch.setattr(run, "load_questions", lambda _split: [withdrawn, *DEVELOPMENT[1:]])

    asked = [question.id for question in run.questions_to_ask("development", [])]

    assert asked == [question.id for question in DEVELOPMENT[1:]]
    with pytest.raises(run.NotAllowedError, match="no such question: dev-01"):
        run.questions_to_ask("development", [withdrawn.id])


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
        assert {"src", "eval/harness", "eval/questions", "eval/snapshot"} <= set(asked[1])


def test_a_record_file_with_a_repeated_or_foreign_line_is_refused(
    ollama: FakeOllama, tmp_path: Path
) -> None:
    assert run.main(command(tmp_path, "--pilot", "dev-01")) == 0
    file = tmp_path / "run.jsonl"
    settings, attempt = file.read_text().splitlines()

    file.write_text(f"{settings}\n{attempt}\n{attempt}\n")
    with pytest.raises(RecordError, match="more than one record of dev-01 repeat 1"):
        Run.read(file)
    file.write_text(f"{settings}\n{attempt.replace('dev-01', 'dev-02')}\n")
    with pytest.raises(RecordError, match="should not have: dev-02 repeat 1"):
        Run.read(file)
    file.write_text(f"{settings}\n{attempt[:40]}")
    with pytest.raises(RecordError, match="cannot be read"):
        Run.read(file)
    file.write_text("")
    with pytest.raises(RecordError, match="cannot be read"):
        Run.read(file)


def test_a_new_record_file_starts_with_its_settings(ollama: FakeOllama, tmp_path: Path) -> None:
    assert run.main(command(tmp_path, "--pilot", "dev-01")) == 0
    settings = Run.read(tmp_path / "run.jsonl").settings

    started = open_run(tmp_path / "new" / "other.jsonl", settings)

    assert started.missing == (("dev-01", 1),)
    assert Run.read(tmp_path / "new" / "other.jsonl") == started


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
