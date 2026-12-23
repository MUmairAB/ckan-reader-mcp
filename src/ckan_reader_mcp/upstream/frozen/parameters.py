"""Read query-string parameters the way the portal reads them, with its messages."""

import json
import math
from collections.abc import Mapping
from typing import Any, NoReturn

from ckan_reader_mcp.upstream.frozen.replies import RequestRefusedError

TRUE_WORDS = frozenset({"true", "yes", "t", "y", "1"})
NOT_AN_INTEGER = "Invalid integer"
NOT_NATURAL = "Must be a natural number"
# The time some searches take grows with the square of a text's length. The
# longest parameter among the recorded requests has 210 characters.
MOST_CHARACTERS = 2_000
TOO_LONG = f"The frozen portal reads at most {MOST_CHARACTERS:,} characters of a parameter"
NOT_TEXT = "Not text that can be sent in a request"


def check_texts(params: Mapping[str, str]) -> None:
    """Refuse a parameter that is very long, or that no request could carry."""
    errors: dict[str, list[str]] = {}
    for name, value in params.items():
        if max(len(name), len(value)) > MOST_CHARACTERS:
            errors[name[:MOST_CHARACTERS]] = [TOO_LONG]
            continue
        try:
            f"{name}{value}".encode()
        except UnicodeEncodeError:
            errors[name] = [NOT_TEXT]
    if errors:
        raise RequestRefusedError(errors)


def read_json(text: str) -> Any:
    """Read a parameter written as JSON; raise `ValueError` if it is not.

    `NaN`, `Infinity` and a number too large for a float are not JSON values.
    Python reads them all the same, and would write them back into the answer.
    """

    def refuse(constant: str) -> NoReturn:
        raise ValueError(f"{constant} is not JSON")

    def read_float(digits: str) -> float:
        number = float(digits)
        return number if math.isfinite(number) else refuse(digits)

    return json.loads(text, parse_constant=refuse, parse_float=read_float)


def is_true(text: str) -> bool:
    """Return whether the portal takes a text for a yes."""
    return text.lower() in TRUE_WORDS


def read_integer(params: Mapping[str, str], name: str, errors: dict[str, list[str]]) -> int | None:
    """Read an optional integer; note the portal's message in `errors` if it is not one."""
    text = params.get(name)
    if text is None or not text.strip():
        return None
    try:
        return int(text)
    except ValueError:
        errors[name] = [NOT_AN_INTEGER]
        return None


def read_natural(params: Mapping[str, str], name: str, errors: dict[str, list[str]]) -> int | None:
    """Read an optional integer that may not be negative."""
    number = read_integer(params, name, errors)
    if number is not None and number < 0:
        errors[name] = [NOT_NATURAL]
    return number


def read_row_count(
    params: Mapping[str, str], name: str, errors: dict[str, list[str]]
) -> int | None:
    """Read how many rows are wanted; the portal words this refusal more fully."""
    number = read_natural(params, name, errors)
    if errors.get(name) == [NOT_AN_INTEGER]:
        errors[name] = [NOT_AN_INTEGER, "Please enter an integer value"]
    return number
