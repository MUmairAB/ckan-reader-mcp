"""Compare two conditions on the same questions.

Both functions take, for each question, whether it was answered under the
first condition and whether it was under the second.
"""

import math
import random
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
    differences = [int(first) - int(second) for first, second in pairs]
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
