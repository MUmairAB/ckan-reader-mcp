"""The interval and the test of a difference between two conditions."""

import math
from itertools import product

import pytest

from eval.harness import comparison
from eval.harness.comparison import (
    Pairs,
    chance_by_dataset,
    chance_of_difference,
    interval_of_difference,
    interval_of_sum,
)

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


@pytest.mark.parametrize(
    ("differences", "chance"),
    [
        ([0, 0, 0], 1.0),
        ([3], 1.0),
        ([3, 3, 2, 0], 0.25),
        ([1, 2, 3, 1, 2, 3], 0.03125),
        ([-1, -2, -3, -1, -2, -3], 0.03125),
        ([3, -1, 1, 1], 0.5),
        ([3, 2, 2, 1, -1, 0, 1, 3], None),
    ],
)
def test_the_test_over_datasets_counts_every_choice_of_signs(
    differences: list[int], chance: float | None
) -> None:
    sums = [
        sum(sign * size for sign, size in zip(signs, differences, strict=True))
        for signs in product((1, -1), repeat=len(differences))
    ]
    counted = sum(abs(value) >= abs(sum(differences)) for value in sums) / len(sums)

    assert chance_by_dataset(differences) == counted
    assert chance is None or counted == chance


def test_with_one_question_in_each_dataset_both_tests_agree() -> None:
    pairs = [FIRST] * 8 + [SECOND] * 2 + [BOTH] * 3
    differences = [int(first) - int(second) for first, second in pairs]

    assert chance_by_dataset(differences) == pytest.approx(chance_of_difference(pairs))
    assert interval_of_sum(differences) == interval_of_difference(pairs)


def test_differences_that_come_together_make_the_interval_wider() -> None:
    low, high = interval_of_difference([FIRST] * 9 + [BOTH] * 9)
    low_by_dataset, high_by_dataset = interval_of_sum([3, 3, 3, 0, 0, 0])

    assert low_by_dataset < low < 9 < high < high_by_dataset
