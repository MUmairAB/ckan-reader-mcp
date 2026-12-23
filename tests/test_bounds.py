"""Texts and results are cut to size without losing track of what was cut."""

import pytest
from pydantic import BaseModel

from ckan_reader_mcp.bounds import RESULT_CHARACTERS, cut, largest_that_fits, short_text, size
from ckan_reader_mcp.errors import ResultTooLargeError


class Items(BaseModel):
    """A result with items of a given length."""

    items: list[str]


@pytest.mark.parametrize(
    ("text", "short"),
    [
        ("plain", "plain"),
        ("two\r\n\r\n lines\tand  spaces ", "two lines and spaces"),
        ("in\u200bvis\u202eib\ufefflec\U000e0041h\x00a\x1br", "invisiblechar"),
        ("no\u00a0break", "no break"),
        ("\u00e9t\u00e9 \u65e5\u672c \U0001f600", "\u00e9t\u00e9 \u65e5\u672c \U0001f600"),
        (None, ""),
        ("", ""),
        ("x" * 21, "x" * 19 + "…"),
        ("x" * 20, "x" * 20),
    ],
)
def test_a_text_is_put_on_one_visible_line(text: str | None, short: str) -> None:
    assert short_text(text, 20) == short


def test_a_cut_text_ends_with_the_mark_and_keeps_to_the_length() -> None:
    assert cut("one two three", 9) == "one two…"
    assert cut("one two three", 5) == "one…"


@pytest.mark.parametrize("length", [1, 50, 700, 1300, 1990])
@pytest.mark.parametrize("most", [0, 1, 2, 3, 40, 500])
def test_as_many_items_are_kept_as_fit(length: int, most: int) -> None:
    def build(count: int) -> Items:
        return Items(items=["x" * length] * count)

    result, count = largest_that_fits(build, most)

    assert len(result.items) == count <= most
    assert size(result) <= RESULT_CHARACTERS
    if count < most:
        assert size(build(count + 1)) > RESULT_CHARACTERS


def test_nothing_is_returned_if_even_the_least_is_too_large() -> None:
    with pytest.raises(ResultTooLargeError):
        largest_that_fits(lambda count: Items(items=["x" * 5000] * count), 9, 1)


def test_the_size_is_that_of_the_text_a_client_gets() -> None:
    assert size(Items(items=["é"])) == len('{"items":["é"]}')
