"""The held-out questions are asked with the frozen setup, or not at all."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from eval.harness import run
from eval.harness.questions import load_questions
from eval.harness.records import Run
from eval.harness.review_record import Reviewed, ReviewRecord, content_sha256
from scripts import held_out_run
from tests.harness.fake_ollama import FakeOllama

FROZEN = held_out_run.frozen_settings("designed")
DEVELOPMENT = load_questions("development")


@pytest.fixture
def ollama(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeOllama:
    """An Ollama with the frozen model, on this code; new records go to a directory of the test."""
    fake = FakeOllama()

    async def model(_http: object, _name: str) -> Any:
        return FROZEN.model

    async def version(_http: object) -> str:
        return FROZEN.ollama_version

    frozen = {name: held_out_run.frozen_settings(name) for name in held_out_run.CONDITIONS}
    monkeypatch.setattr(held_out_run, "frozen_settings", frozen.__getitem__)
    monkeypatch.setattr(held_out_run, "RESULTS", tmp_path)
    monkeypatch.setattr(run, "DEFAULT_TRANSCRIPTS", tmp_path / "transcripts")
    monkeypatch.setattr(run, "build_http_client", fake.client)
    monkeypatch.setattr(run, "describe_model", model)
    monkeypatch.setattr(run, "host_version", version)
    monkeypatch.setattr(run, "measured_commit", lambda: "c0" * 20)
    monkeypatch.setattr(run, "machine", lambda: FROZEN.machine)
    return fake


def held_out_is(monkeypatch: pytest.MonkeyPatch, number: int) -> None:
    """Put reviewed development questions in the place of the held-out ones."""
    reviewed = [
        question.model_copy(update={"provenance": "model_reviewed"}) for question in DEVELOPMENT
    ]
    accepted = {
        question.id: Reviewed(
            question_sha256=content_sha256(question),
            decision="accept",
            decided_at=datetime(2027, 1, 2, tzinfo=UTC),
            by="model",
        )
        for question in reviewed
    }
    monkeypatch.setattr(run, "load_questions", lambda _split: reviewed)
    monkeypatch.setattr(run, "load_record", lambda: ReviewRecord(questions=accepted))
    monkeypatch.setattr(held_out_run, "HELD_OUT_QUESTIONS", number)
    monkeypatch.setattr(held_out_run, "load_questions", lambda _split: reviewed)


@pytest.mark.usefixtures("ollama")
def test_the_setup_as_it_is_passes_the_check(capsys: pytest.CaptureFixture[str]) -> None:
    assert held_out_run.main(["--check"]) == 0

    assert capsys.readouterr().out == "the setup is the frozen one\n"


def test_the_check_looks_at_every_condition(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(held_out_run, "reasons_not_to_run", lambda condition: [f"{condition}?"])

    assert held_out_run.main(["--check"]) == 1

    told = capsys.readouterr().err
    assert all(f"{condition}: {condition}?" in told for condition in held_out_run.CONDITIONS)


@pytest.mark.parametrize("condition", held_out_run.CONDITIONS)
def test_a_run_is_recorded_with_the_frozen_settings(
    ollama: FakeOllama, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, condition: str
) -> None:
    held_out_is(monkeypatch, 18)

    assert held_out_run.main([condition]) == 0

    made = Run.read(tmp_path / f"qwen3.5-9b-{condition}-held-out.jsonl")
    assert (made.settings.split, made.settings.is_pilot, len(made.attempts)) == (
        "held_out",
        False,
        54,
    )
    assert held_out_run.differences(made.settings, held_out_run.frozen_settings(condition)) == []
    assert (made.settings.questions_reviewed, made.settings.questions_reviewed_by_model) == (0, 18)
    asked = [body for body in ollama.chats if body["messages"]]
    assert {body["think"] for body in asked} == {False}
    assert {body["options"]["num_ctx"] for body in asked} == {16_384}


@pytest.mark.parametrize(
    ("changed", "told"),
    [
        ({"ollama_version": "0.41.0"}, "ollama_version: 0.40.26, not 0.41.0"),
        ({"call_limit": 12}, "call_limit: 8, not 12"),
        ({"tools_sha256": "00"}, "tools_sha256: "),
        ({"prompt_sha256": "00"}, "prompt_sha256: "),
        ({"snapshot_manifest_sha256": "00"}, "snapshot_manifest_sha256: "),
        ({"characters_per_result": 5_000}, "characters_per_result: 4000, not 5000"),
        ({"repeats": 5}, "repeats: 3, not 5"),
    ],
)
def test_a_setting_that_is_not_the_frozen_one_is_named(changed: dict[str, Any], told: str) -> None:
    [reason] = held_out_run.differences(FROZEN, FROZEN.model_copy(update=changed))

    assert reason.startswith(told)


def test_other_questions_or_another_commit_are_no_difference() -> None:
    changed = {"split": "held_out", "questions": ("held-01",), "code_commit": "00", "machine": "?"}

    assert held_out_run.differences(FROZEN.model_copy(update=changed), FROZEN) == []


def test_nothing_is_asked_with_another_model(
    ollama: FakeOllama, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def another(_http: object, _name: str) -> Any:
        return FROZEN.model.model_copy(update={"digest": "00"})

    monkeypatch.setattr(run, "describe_model", another)
    held_out_is(monkeypatch, 18)

    assert held_out_run.main(["designed"]) == 1

    assert "not as it was frozen:\n  designed: model: " in capsys.readouterr().err
    assert ollama.chats == []


def test_nothing_is_asked_with_other_code_or_a_missing_question(
    ollama: FakeOllama, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(held_out_run, "code_sha256", lambda: "00")
    held_out_is(monkeypatch, 19)

    assert held_out_run.main(["designed"]) == 1

    told = capsys.readouterr().err
    assert "the code is not the one that evaluation.md names" in told
    assert "18 held-out questions with withdrawn ones, not 19" in told
    assert ollama.chats == []


def test_questions_nobody_has_reviewed_are_not_asked(
    ollama: FakeOllama, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(run, "load_record", ReviewRecord)

    assert held_out_run.main(["designed"]) == 1

    assert "run once, in full, after a review" in capsys.readouterr().err
    assert ollama.chats == []


@pytest.mark.parametrize("arguments", [[], ["designed", "--check"], ["designed", "--calls", "20"]])
def test_no_other_option_is_taken(arguments: list[str]) -> None:
    with pytest.raises(SystemExit):
        held_out_run.main(arguments)
