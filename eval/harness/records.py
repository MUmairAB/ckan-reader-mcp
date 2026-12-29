"""The file a model run leaves behind: its settings, then one line per attempt.

One file holds one model under one condition on one split. It says how each
attempt ended and never what the model wrote, so it can be published and does
not influence whoever reviews the questions. A run that was interrupted is
continued in the same file.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from eval.harness.ollama import ModelDescription, ModelSettings
from eval.harness.questions import Category, Split
from eval.harness.scoring import Label, Score


class RecordError(Exception):
    """A record file cannot be read, or does not hold what it must."""


class RunSettings(BaseModel):
    """Everything that could make one run's figures differ from another's.

    `questions` are those asked; those withdrawn from the split are listed with
    the reason and never asked. A pilot asks only some, once.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    split: Split
    condition: str
    is_pilot: bool
    repeats: int = Field(gt=0)
    questions: tuple[str, ...] = Field(min_length=1)
    withdrawn: dict[str, str]
    # By a person. Records from before a model's review do not name the other number.
    questions_reviewed: int
    questions_reviewed_by_model: int = 0
    model: ModelDescription
    model_settings: ModelSettings
    ollama_version: str
    machine: str
    call_limit: int
    characters_per_result: int
    question_set_sha256: str
    snapshot_manifest_sha256: str
    prompt_sha256: str
    tools_sha256: str
    code_commit: str

    @property
    def shared(self) -> dict[str, object]:
        """What two conditions must have in common to be compared, beside the prompt."""
        return self.model_dump(exclude={"condition", "tools_sha256", "prompt_sha256"})

    @property
    def given(self) -> tuple[str, str]:
        """What a condition gives a model to read: its prompt and its tools, by their hashes."""
        return self.prompt_sha256, self.tools_sha256

    @property
    def task(self) -> dict[str, object]:
        """What two models must have in common to stand in one report."""
        return self.model_dump(
            include={
                "split",
                "repeats",
                "questions",
                "withdrawn",
                "call_limit",
                "characters_per_result",
                "question_set_sha256",
                "snapshot_manifest_sha256",
            }
        )


class Attempt(BaseModel):
    """How one attempt to answer one question ended.

    An attempt that fails because of the model's host is started again, and so is
    one that was under way when the run was stopped. Only the finished one is
    described. `tries` counts how often it was started, that one included.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    question: str
    category: Category
    repeat: int = Field(gt=0)
    is_correct: bool
    is_correct_leniently: bool
    label: Label | None
    tool_calls: int = Field(ge=0)
    tool_errors: int = Field(ge=0)
    result_characters: int = Field(ge=0)
    prompt_tokens: int | None
    reply_tokens: int | None
    seconds: float = Field(ge=0)
    tries: int = Field(gt=0)
    finished_at: datetime

    @property
    def key(self) -> tuple[str, int]:
        """What names an attempt within its run."""
        return self.question, self.repeat

    @property
    def score(self) -> Score:
        """The attempt's score, as the scorer gave it."""
        return Score(self.is_correct, self.is_correct_leniently, self.label)


@dataclass(frozen=True)
class Run:
    """The content of one record file."""

    settings: RunSettings
    attempts: tuple[Attempt, ...]

    @classmethod
    def read(cls, path: Path) -> Self:
        """Read a file and refuse attempts that do not belong in it or stand there twice."""
        lines = path.read_text(encoding="utf-8").splitlines()
        try:
            settings = RunSettings.model_validate_json(lines[0] if lines else "")
            attempts = tuple(Attempt.model_validate_json(line) for line in lines[1:])
        except ValidationError as error:
            raise RecordError(f"{path.name} cannot be read: {error}") from None
        run = cls(settings, attempts)
        counted = Counter(attempt.key for attempt in attempts)
        if twice := [key for key, count in counted.items() if count > 1]:
            raise RecordError(f"{path.name} has more than one record of {_named(twice)}")
        if foreign := [key for key in counted if key not in run.expected]:
            raise RecordError(f"{path.name} has records it should not have: {_named(foreign)}")
        return run

    @property
    def expected(self) -> tuple[tuple[str, int], ...]:
        """Every attempt the run has when it is complete, in the order they are made."""
        return tuple(
            (question, repeat)
            for repeat in range(1, self.settings.repeats + 1)
            for question in self.settings.questions
        )

    @property
    def missing(self) -> tuple[tuple[str, int], ...]:
        """The attempts still to be made."""
        made = {attempt.key for attempt in self.attempts}
        return tuple(key for key in self.expected if key not in made)


def _named(keys: Sequence[tuple[str, int]]) -> str:
    return ", ".join(f"{question} repeat {repeat}" for question, repeat in keys)


def open_run(path: Path, settings: RunSettings) -> Run:
    """Start a record file, or continue one that was made with the same settings.

    The same run is not started twice in one directory, so that nobody can
    choose the better of two by accident. A pilot can be: it measures nothing.
    """
    if not path.exists():
        for other in sorted(path.parent.glob(f"*{path.suffix}")):
            if not settings.is_pilot and Run.read(other).settings == settings:
                raise RecordError(f"{other.name} already holds this run")
        path.parent.mkdir(parents=True, exist_ok=True)
        # What an abandoned run of this name counted is not about this one.
        starts_file(path).unlink(missing_ok=True)
        append(path, settings)
        return Run(settings, ())
    run = Run.read(path)
    if run.settings != settings:
        before, now = run.settings.model_dump(), settings.model_dump()
        changed = ", ".join(name for name in now if now[name] != before[name])
        raise RecordError(f"{path.name} was made with other settings ({changed}); use a new file")
    return run


def append(path: Path, line: RunSettings | Attempt) -> None:
    """Add one line to a record file."""
    with path.open("a", encoding="utf-8", newline="\n") as file:
        file.write(line.model_dump_json() + "\n")


def starts_file(path: Path) -> Path:
    """Return the file that keeps count of starts beside a record file under way."""
    return path.with_name(f"{path.name}.starts")


def note_start(path: Path, key: tuple[str, int]) -> int:
    """Note that an attempt is started now, and return how often it has been.

    A run that is stopped cannot record the attempt it was in. The note is
    written before, so that the attempt's record can still say so.
    """
    line = f"{key[0]} {key[1]}"
    file = starts_file(path)
    before = file.read_text(encoding="utf-8") if file.exists() else ""
    # A crash can leave a line without its end; what follows must not be glued to it.
    ended = "" if before.endswith("\n") or not before else "\n"
    with file.open("a", encoding="utf-8", newline="\n") as notes:
        notes.write(f"{ended}{line}\n")
    return before.splitlines().count(line) + 1


def require_complete(run: Run, name: str) -> None:
    """Refuse a run that does not measure its whole split."""
    if run.settings.is_pilot:
        raise RecordError(f"{name} is a pilot and measures nothing")
    if run.missing:
        raise RecordError(f"{name} is incomplete; missing are {_named(run.missing)}")
