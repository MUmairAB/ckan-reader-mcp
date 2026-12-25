"""The interval and the test of a difference between two conditions."""

import math

import pytest

from eval.harness import comparison
from eval.harness.comparison import Pairs, chance_of_difference, interval_of_difference

BOTH, FIRST, SECOND, NEITHER = (True, True), (True, False), (False, True), (False, False)


def binomial_quantile(size: int, share: float, probability: float) -> int:
    """Return the smallest count whose cumulative probability reaches a value."""
    total = 0.0
    for count in range(size + 1):
        total += math.comb(size, count) * share**count * (1 - share) ** (size - count)
        if total >= probability:
            return count
    return size


@pytest.mark.parametrize(
    ("pairs", "chance"),
    [
        ([BOTH] * 5 + [NEITHER] * 3, 1.0),
        ([FIRST], 1.0),
        ([FIRST] * 5, 0.0625),
        ([FIRST] * 6 + [BOTH] * 20, 0.03125),
        ([SECOND] * 6 + [NEITHER] * 20, 0.03125),
        ([FIRST] * 8 + [SECOND], 0.0390625),
        ([FIRST] * 4 + [SECOND] * 4, 1.0),
        ([FIRST] * 10 + [SECOND] * 2, 0.03857421875),
    ],
)
def test_the_paired_test_gives_the_exact_binomial_value(pairs: Pairs, chance: float) -> None:
    assert chance_of_difference(pairs) == pytest.approx(chance)


def test_the_interval_is_a_point_if_every_question_says_the_same() -> None:
    assert interval_of_difference([BOTH] * 9 + [NEITHER] * 9) == (0, 0)
    assert interval_of_difference([FIRST] * 18) == (18, 18)
    assert interval_of_difference([SECOND] * 18) == (-18, -18)


def test_the_interval_has_the_width_theory_gives_it() -> None:
    """With questions won by one side only, a resample's sum is binomial."""
    low, high = interval_of_difference([FIRST] * 9 + [BOTH] * 27)

    assert abs(low - binomial_quantile(36, 0.25, 0.025)) <= 1
    assert abs(high - binomial_quantile(36, 0.25, 0.975)) <= 1


def test_the_interval_turns_round_with_the_conditions_and_does_not_change() -> None:
    pairs = [FIRST] * 9 + [SECOND] * 3 + [BOTH] * 12 + [NEITHER] * 12
    low, high = interval_of_difference(pairs)
    turned_low, turned_high = interval_of_difference([(second, first) for first, second in pairs])

    assert low < 6 < high
    assert abs(turned_low + high) <= 1
    assert abs(turned_high + low) <= 1


def test_the_interval_comes_out_the_same_every_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """With so few resamples another draw would nearly always give another interval."""
    monkeypatch.setattr(comparison, "RESAMPLES", 40)
    pairs = [FIRST] * 9 + [SECOND] * 9 + [BOTH] * 18

    assert len({interval_of_difference(pairs) for _ in range(20)}) == 1
