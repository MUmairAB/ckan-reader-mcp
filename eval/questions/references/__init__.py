"""Recompute the reference answers from the snapshot, one function per question."""

from collections.abc import Callable

from eval.questions.references import development, held_out, reserve
from eval.questions.references.reading import Reference, Source

REFERENCES: dict[str, Callable[[Source], Reference]] = {
    **development.REFERENCES,
    **held_out.REFERENCES,
    **reserve.REFERENCES,
}

__all__ = ["REFERENCES", "Reference", "Source"]
