"""Keep every result within a fixed size, and say so when something was left out."""

import json
import unicodedata
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

# What a client is sent as the text of one result.
RESULT_CHARACTERS = 4_000
CUT_MARK = "…"
WHITE_SPACE = frozenset("\t\n\v\f\r")


def short_text(text: str | None, most: int) -> str:
    """Put a portal's text on one line without invisible characters, at most `most` long."""
    visible = "".join(
        " " if character in WHITE_SPACE else character
        for character in text or ""
        if character in WHITE_SPACE or unicodedata.category(character) not in ("Cc", "Cf", "Cs")
    )
    return cut(" ".join(visible.split()), most)


def cut(text: str, most: int) -> str:
    """Return a text, or as much of it as fits with a mark that shows the cut."""
    return text if len(text) <= most else text[: most - len(CUT_MARK)].rstrip() + CUT_MARK


def size(result: BaseModel) -> int:
    """Return the length of a result as the text a client is sent."""
    return len(result.model_dump_json())


def largest_that_fits[Result: BaseModel](
    build: Callable[[int], Result], most: int, least: int = 0
) -> tuple[Result, int]:
    """Build a result with as many items as its size allows, from `most` down to `least`.

    `build(n)` makes the result with n items. Returns it and n. The result
    with `least` items is returned even if it is too large.
    """
    fitting, too_many = least, most + 1
    result = build(least)
    while too_many - fitting > 1:
        count = too_many - 1 if too_many == most + 1 else (fitting + too_many) // 2
        candidate = build(count)
        if size(candidate) <= RESULT_CHARACTERS:
            result, fitting = candidate, count
        else:
            too_many = count
    return result, fitting


def shown_cell(value: Any, most: int) -> Any:
    """Return a cell as it is shown: exact, except that a long one is cut.

    Nothing else is changed, because a cell's value may be used in a filter.
    """
    if value is None or isinstance(value, bool | int | float):
        return value
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return cut(text, most)
