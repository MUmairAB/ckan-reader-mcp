"""Read query-string parameters the way the portal reads them, with its messages."""

from collections.abc import Mapping

TRUE_WORDS = frozenset({"true", "yes", "t", "y", "1"})
NOT_AN_INTEGER = "Invalid integer"
NOT_NATURAL = "Must be a natural number"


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
