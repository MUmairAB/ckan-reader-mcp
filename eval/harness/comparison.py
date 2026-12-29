"""Compare two conditions on the same questions.

A question's result is whether it was answered under the first condition and
whether it was under the second. Questions about one dataset can succeed or
fail together, so the same two figures are also worked out with the dataset as
the unit.
"""

import math
import random
from collections import Counter
from collections.abc import Sequence

RESAMPLES = 10_000
SEED = 20_261_225
# Of the resamples, the share left out at each end.
TAIL = 0.025

type Pairs = Sequence[tuple[bool, bool]]


def interval_of_difference(pairs: Pairs) -> tuple[int, int]:
    """Return the 95% paired bootstrap interval of the difference, in questions.

    Whole questions are drawn again, with their results under both conditions
    together. The draw has a fixed seed, so a report can be made again.
    """
    return interval_of_sum([int(first) - int(second) for first, second in pairs])


def interval_of_sum(differences: Sequence[int]) -> tuple[int, int]:
    """Return the same interval for units of any size, given the difference in each."""
    draw = random.Random(SEED)
    resampled = sorted(sum(draw.choices(differences, k=len(differences))) for _ in range(RESAMPLES))
    left_out = int(RESAMPLES * TAIL)
    return resampled[left_out], resampled[-1 - left_out]


def chance_of_difference(pairs: Pairs) -> float:
    """Return the two-sided p-value of the exact paired test (McNemar's).

    Only questions answered under one condition and not under the other say
    anything. If the conditions were equally good, each would be as likely to
    fall on either side.
    """
    only_first = sum(first and not second for first, second in pairs)
    only_second = sum(second and not first for first, second in pairs)
    either = only_first + only_second
    fewer = min(only_first, only_second)
    one_side = sum(math.comb(either, count) for count in range(fewer + 1)) / 2**either
    return min(1.0, 2 * one_side)


def chance_by_dataset(differences: Sequence[int]) -> float:
    """Return the two-sided p-value of the exact sign-flip test over datasets.

    It takes the difference within each dataset. If the conditions were equally
    good, each difference would be as likely to have the other sign. With one
    question per dataset this is the test above.
    """
    sums = Counter({0: 1})
    for difference in differences:
        flipped: Counter[int] = Counter()
        for value, ways in sums.items():
            flipped[value + difference] += ways
            flipped[value - difference] += ways
        sums = flipped
    found = abs(sum(differences))
    as_far = sum(ways for value, ways in sums.items() if abs(value) >= found)
    return as_far / 2 ** len(differences)
