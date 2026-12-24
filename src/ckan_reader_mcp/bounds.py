"""Keep every result within a fixed size, and say so when something was left out."""

import json
import unicodedata
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from ckan_reader_mcp.errors import ResultTooLargeError

# What a client is sent as the text of one result.
RESULT_CHARACTERS = 4_000
CUT_MARK = "…"
WHITE_SPACE = frozenset("\t\n\v\f\r")


def one_line(text: str | None) -> str:
    """Put a portal's text on one line, without invisible characters."""
    visible = "".join(
        " " if character in WHITE_SPACE else character
        for character in text or ""
        if character in WHITE_SPACE or unicodedata.category(character) not in ("Cc", "Cf", "Cs")
    )
    return " ".join(visible.split())


def short_text(text: str | None, most: int) -> str:
    """Put a portal's text on one line, at most `most` characters long."""
    return cut(one_line(text), most)


def cut(text: str, most: int) -> str:
    """Return a text, or as much of it as fits with a mark that shows the cut."""
    return text if len(text) <= most else text[: most - len(CUT_MARK)].rstrip() + CUT_MARK


def size(result: BaseModel) -> int:
    """Return the length of a result as the text a client is sent."""
    return len(result.model_dump_json())


def checked[Result: BaseModel](result: Result) -> Result:
    """Return a result that is within the size allowed; refuse a larger one."""
    if size(result) > RESULT_CHARACTERS:
        raise ResultTooLargeError
    return result


def largest_that_fits[Result: BaseModel](
    build: Callable[[int], Result], most: int, least: int = 0
) -> tuple[Result, int]:
    """Build a result with as many items as its size allows, from `most` down to `least`.

    `build(n)` makes the result with n items. Returns it and n. If the result
    with `least` items is too large, there is none to return.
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
    return checked(result), fitting


def shown_cell(value: Any, most: int) -> Any:
    """Return a cell as it is shown: exact, except that a long one is cut.

    Nothing else is changed, because a cell's value may be used in a filter.
    """
    if value is None or isinstance(value, bool | int | float):
        return value
    return cut(cell_text(value), most)


def is_cut(whole: Any, shown: Any) -> bool:
    """Return whether `shown` is only a part of the value it stands for."""
    return isinstance(shown, str) and shown != cell_text(whole)


def cell_text(value: Any) -> str:
    """Return a cell as text; one that is no scalar is written as JSON."""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
