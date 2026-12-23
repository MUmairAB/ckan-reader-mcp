"""Order text the way the recorded portal's database orders it.

The portal sorts text by a language-aware collation, not by code point. Its
recorded answers show four levels, each consulted only when the ones before
it tie:

1. letters and digits alone, case and accents ignored, digits before letters;
   spaces and punctuation do not count, so "THE QUEENSWAY*EAS" sorts before
   "THE QUEENSWAY TO HUMBER";
2. accents;
3. case, lower before upper;
4. spaces and punctuation: where each one stands, then which one it is.

The first, third and fourth levels are checked against recorded orders. The
second, and the order among punctuation marks beyond space, hyphen and full
stop, were not observed and follow Unicode.
"""

import unicodedata
from functools import lru_cache

type SortKey = tuple[
    tuple[tuple[int, str], ...],
    tuple[str, ...],
    tuple[int, ...],
    tuple[tuple[int, int], ...],
]

DIGIT_CLASS = 0
LETTER_CLASS = 1


@lru_cache(maxsize=50_000)
def sort_key(text: str) -> SortKey:
    """Return a key that sorts `text` as the portal's database would."""
    base: list[tuple[int, str]] = []
    accents: list[str] = []
    case: list[int] = []
    punctuation: list[tuple[int, int]] = []
    for position, character in enumerate(text):
        decomposed = unicodedata.normalize("NFKD", character)
        letters = [part for part in decomposed if part.isalnum()]
        if not letters:
            punctuation.append((position, ord(character)))
            continue
        for letter in letters:
            folded = letter.casefold()
            base.append((DIGIT_CLASS if folded.isdigit() else LETTER_CLASS, folded))
            case.append(0 if letter == letter.lower() else 1)
        accents.append("".join(part for part in decomposed if unicodedata.combining(part)))
    return tuple(base), tuple(accents), tuple(case), tuple(punctuation)
