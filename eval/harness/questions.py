"""Read the question sets.

The files are evaluator material: they hold the reference answers. Nothing here
is imported by the server or passed to a model except `Question.question`.
"""

import hashlib
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

QUESTIONS_DIRECTORY = Path(__file__).resolve().parents[1] / "questions"

Split = Literal["development", "held_out", "reserve"]
Category = Literal[
    "catalogue_lookup", "row_lookup", "filtered_count", "extreme", "aggregate", "two_step"
]
# Who accepted a question as it stands: nobody yet, a language model, or a person.
Provenance = Literal["machine_proposed", "model_reviewed", "human_reviewed"]
SPLITS: tuple[Split, ...] = ("development", "held_out", "reserve")
CATEGORIES: tuple[Category, ...] = (
    "catalogue_lookup",
    "row_lookup",
    "filtered_count",
    "extreme",
    "aggregate",
    "two_step",
)


class Answer(BaseModel):
    """The reference answer and the other ways of writing it that are accepted."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["integer", "number", "text", "date"]
    value: int | float | str
    forms: tuple[str, ...] = ()
    tolerance: Annotated[float, Field(ge=0)] = 0


class Support(BaseModel):
    """Where the answer can be checked: a table's rows, or a dataset's record if `table` is null.

    `rows` holds `_id` values as ranges, such as "3, 17-22". `same_answer_in`
    names other tables of the dataset that give the same answer.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    table: str | None
    same_answer_in: tuple[str, ...] = ()
    rows: str = ""
    fields: tuple[str, ...]

    @property
    def tables(self) -> tuple[str, ...]:
        """Every table the answer can be read from."""
        return () if self.table is None else (self.table, *self.same_answer_in)


class Question(BaseModel):
    """One question with its reference answer; `rubric.md` explains the fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    split: Split
    category: Category
    dataset: str
    question: str
    answer: Answer
    support: Support
    provenance: Provenance
    removed: str | None = None


_QUESTION_LIST = TypeAdapter(list[Question])


def question_file(split: Split) -> Path:
    """Return the file that holds a split."""
    return QUESTIONS_DIRECTORY / f"{split}.json"


def load_questions(split: Split) -> list[Question]:
    """Return every question of a split, withdrawn ones included."""
    return _QUESTION_LIST.validate_json(question_file(split).read_bytes())


def write_questions(split: Split, questions: list[Question]) -> None:
    """Write a split's file in the one layout it is kept in."""
    content = _QUESTION_LIST.dump_json(questions, indent=1, exclude_defaults=True)
    question_file(split).write_bytes(content + b"\n")


def question_set_sha256(split: Split) -> str:
    """Return the hash of a split's file, which results record to name the exact set."""
    return hashlib.sha256(question_file(split).read_bytes()).hexdigest()


def as_ranges(row_ids: tuple[int, ...]) -> str:
    """Write row numbers as ranges: (3, 17, 18, 19) becomes "3, 17-19"."""
    ranges: list[list[int]] = []
    for row_id in sorted(set(row_ids)):
        if ranges and row_id == ranges[-1][1] + 1:
            ranges[-1][1] = row_id
        else:
            ranges.append([row_id, row_id])
    return ", ".join(str(low) if low == high else f"{low}-{high}" for low, high in ranges)


def from_ranges(ranges: str) -> tuple[int, ...]:
    """Read row numbers back from ranges."""
    row_ids: list[int] = []
    for part in filter(None, ranges.split(", ")):
        low, _, high = part.partition("-")
        row_ids.extend(range(int(low), int(high or low) + 1))
    return tuple(row_ids)
