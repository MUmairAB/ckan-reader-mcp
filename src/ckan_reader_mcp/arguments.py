"""Check the arguments of a call before anything is done with them.

They come from a model, which may be acting on text it was shown. The checks
here need no knowledge of a table; `tables.py` checks names and values against
the table's real columns.
"""

import re
from collections.abc import Sequence
from typing import Any

from ckan_reader_mcp.errors import ArgumentError

DATASET_ID = re.compile(r"[a-z0-9_-]{2,100}")
TABLE_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
WHOLE_NUMBER = re.compile(r"[0-9]{1,9}")
TRUTH_VALUES = {"true": True, "false": False}
LONGEST_TEXT = 200
MOST_OFFSET = 10_000_000


def dataset_id(value: Any) -> str:
    """Read a dataset's ID."""
    text = value.strip().lower() if isinstance(value, str) else ""
    if not DATASET_ID.fullmatch(text):
        raise ArgumentError(
            "dataset_id",
            "must be an ID as search_datasets gives it, not a title or an address.",
        )
    return text


def table_id(value: Any) -> str:
    """Read a table's ID."""
    text = value.strip().lower() if isinstance(value, str) else ""
    if not TABLE_ID.fullmatch(text):
        raise ArgumentError(
            "table_id",
            "must be a table's ID as get_dataset gives it, 36 characters long, not a name.",
        )
    return text


def whole_number(name: str, value: Any, least: int, most: int) -> int:
    """Read a whole number within bounds; digits in a text are accepted."""
    if isinstance(value, str) and WHOLE_NUMBER.fullmatch(value.strip()):
        value = int(value)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or not least <= value <= most:
        raise ArgumentError(name, f"must be a whole number from {least} to {most:,}.")
    return value


def offset(value: Any) -> int:
    """Read how many items to pass over."""
    return whole_number("offset", value, 0, MOST_OFFSET)


def yes_or_no(name: str, value: Any) -> bool:
    """Read a truth value; the words true and false in a text are accepted."""
    if isinstance(value, str):
        value = TRUTH_VALUES.get(value.strip().lower())
    if not isinstance(value, bool):
        raise ArgumentError(name, "must be true or false.")
    return value


def one_of(name: str, value: Any, choices: Sequence[str]) -> str:
    """Read one of a few words."""
    if not isinstance(value, str) or value not in choices:
        raise ArgumentError(name, f"must be one of: {', '.join(choices)}.")
    return value


def catalogue_words(name: str, value: Any) -> str:
    """Read words to search the catalogue for, as nothing but letters and digits.

    The catalogue's search has an operator syntax (fields, brackets, quotes,
    signs, AND, OR and NOT). None of it gets through.
    """
    text = _text(name, value).lower().replace("'", "").replace("\u2019", "")
    return " ".join(_letters_and_digits(text).split())


def row_words(name: str, value: Any) -> str:
    """Read words to search a table's rows for.

    The portal takes them as plain words, so punctuation is left in: it is
    part of codes, dates and decimals. Without brackets and quotes the text
    cannot be read as a JSON object, which would be another kind of search.
    """
    text = _text(name, value)
    return " ".join("".join(" " if sign in '{}[]"' else sign for sign in text).split())


def can_be_sent(text: str) -> bool:
    """Return whether a text can stand in a request and in a database query."""
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return "\0" not in text


def _text(name: str, value: Any) -> str:
    """Read a short text with at least one letter or digit in it."""
    if not isinstance(value, str) or len(value) > LONGEST_TEXT:
        raise ArgumentError(name, f"must be text of at most {LONGEST_TEXT} characters.")
    if not _letters_and_digits(value).strip():
        raise ArgumentError(name, "must contain at least one word.")
    return "".join(sign if sign.isprintable() else " " for sign in value)


def _letters_and_digits(text: str) -> str:
    return "".join(sign if sign.isalnum() else " " for sign in text)
