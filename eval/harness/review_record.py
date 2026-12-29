"""The record of the review: what was last decided about which exact question, and by whom."""

import hashlib
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict

from eval.harness import questions as question_files
from eval.harness.questions import Provenance, Question

RECORD_FILE = "review.json"
# "open" is a decision that was taken back: an earlier acceptance no longer counts.
Verdict = Literal["accept", "change", "remove", "open"]
Reviewer = Literal["person", "model"]


class Reviewed(BaseModel):
    """What is kept of a decision."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    question_sha256: str
    decision: Verdict
    decided_at: AwareDatetime
    by: Reviewer


class ReviewRecord(BaseModel):
    """The public record of the review."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    questions: dict[str, Reviewed] = {}


def content_sha256(question: Question) -> str:
    """Return the hash of what a reviewer judges: all of a question but its status."""
    content = question.model_dump_json(exclude={"provenance", "removed"})
    return hashlib.sha256(content.encode()).hexdigest()


def record_file() -> Path:
    """Return the file that holds the record of the review."""
    return question_files.QUESTIONS_DIRECTORY / RECORD_FILE


def load_record() -> ReviewRecord:
    """Return the record of the review, empty if there has been none."""
    path = record_file()
    return ReviewRecord.model_validate_json(path.read_bytes()) if path.exists() else ReviewRecord()


def was_decided(question: Question, verdict: Verdict, record: Mapping[str, Reviewed]) -> bool:
    """Tell whether this was the last decision about the question as it stands now."""
    reviewed = record.get(question.id)
    return (
        reviewed is not None
        and reviewed.decision == verdict
        and reviewed.question_sha256 == content_sha256(question)
    )


def provenance(question: Question, record: Mapping[str, Reviewed]) -> Provenance:
    """Return a question's status: reviewed only if it was accepted as it stands now."""
    if not was_decided(question, "accept", record):
        return "machine_proposed"
    return "human_reviewed" if record[question.id].by == "person" else "model_reviewed"
