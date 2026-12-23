"""Stem English words with the Snowball English algorithm (Porter2).

The portal's database stems search words with this algorithm, so the frozen
portal has to as well: which rows a search finds depends on the exact stem.
This is an independent implementation written from the algorithm's published
description at https://snowballstem.org/algorithms/english/stemmer.html, and
the stop-word list is the one Snowball publishes for English.

Snowball is Copyright (c) 2001, Dr Martin Porter, and Copyright (c) 2004,2005,
Richard Boulton, and is distributed under the 3-clause BSD licence.
"""

from functools import lru_cache

VOWELS = frozenset("aeiouy")
DOUBLES = ("bb", "dd", "ff", "gg", "mm", "nn", "pp", "rr", "tt")
VALID_LI_ENDINGS = frozenset("cdeghkmnrt")
# Words whose first region starts after this prefix, whatever their vowels.
REGION_PREFIXES = ("gener", "commun", "arsen")
SPECIAL_STEMS = {
    "skis": "ski",
    "skies": "sky",
    "dying": "die",
    "lying": "lie",
    "tying": "tie",
    "idly": "idl",
    "gently": "gentl",
    "ugly": "ugli",
    "early": "earli",
    "only": "onli",
    "singly": "singl",
}
UNCHANGED_WORDS = frozenset({"sky", "news", "howe", "atlas", "cosmos", "bias", "andes"})
UNCHANGED_AFTER_PLURALS = frozenset(
    {"inning", "outing", "canning", "herring", "earring", "proceed", "exceed", "succeed"}
)
STEP_2_SUFFIXES = (
    ("ization", "ize"),
    ("ational", "ate"),
    ("fulness", "ful"),
    ("ousness", "ous"),
    ("iveness", "ive"),
    ("tional", "tion"),
    ("biliti", "ble"),
    ("lessli", "less"),
    ("entli", "ent"),
    ("ation", "ate"),
    ("alism", "al"),
    ("aliti", "al"),
    ("ousli", "ous"),
    ("iviti", "ive"),
    ("fulli", "ful"),
    ("enci", "ence"),
    ("anci", "ance"),
    ("abli", "able"),
    ("izer", "ize"),
    ("ator", "ate"),
    ("alli", "al"),
    ("bli", "ble"),
    ("ogi", "og"),
    ("li", ""),
)
STEP_3_SUFFIXES = (
    ("ational", "ate"),
    ("tional", "tion"),
    ("alize", "al"),
    ("icate", "ic"),
    ("iciti", "ic"),
    ("ative", ""),
    ("ical", "ic"),
    ("ness", ""),
    ("ful", ""),
)
STEP_4_SUFFIXES = (
    "ement",
    "ance",
    "ence",
    "able",
    "ible",
    "ment",
    "ant",
    "ent",
    "ism",
    "ate",
    "iti",
    "ous",
    "ive",
    "ize",
    "ion",
    "al",
    "er",
    "ic",
)
STOP_WORDS = frozenset(
    {
        "i",
        "me",
        "my",
        "myself",
        "we",
        "our",
        "ours",
        "ourselves",
        "you",
        "your",
        "yours",
        "yourself",
        "yourselves",
        "he",
        "him",
        "his",
        "himself",
        "she",
        "her",
        "hers",
        "herself",
        "it",
        "its",
        "itself",
        "they",
        "them",
        "their",
        "theirs",
        "themselves",
        "what",
        "which",
        "who",
        "whom",
        "this",
        "that",
        "these",
        "those",
        "am",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "have",
        "has",
        "had",
        "having",
        "do",
        "does",
        "did",
        "doing",
        "a",
        "an",
        "the",
        "and",
        "but",
        "if",
        "or",
        "because",
        "as",
        "until",
        "while",
        "of",
        "at",
        "by",
        "for",
        "with",
        "about",
        "against",
        "between",
        "into",
        "through",
        "during",
        "before",
        "after",
        "above",
        "below",
        "to",
        "from",
        "up",
        "down",
        "in",
        "out",
        "on",
        "off",
        "over",
        "under",
        "again",
        "further",
        "then",
        "once",
        "here",
        "there",
        "when",
        "where",
        "why",
        "how",
        "all",
        "any",
        "both",
        "each",
        "few",
        "more",
        "most",
        "other",
        "some",
        "such",
        "no",
        "nor",
        "not",
        "only",
        "own",
        "same",
        "so",
        "than",
        "too",
        "very",
        "s",
        "t",
        "can",
        "will",
        "just",
        "don",
        "should",
        "now",
    }
)


def _mark_consonant_ys(word: str) -> str:
    """Write as Y each y that acts as a consonant: the first letter, or one after a vowel."""
    letters = list(word)
    for index, letter in enumerate(letters):
        if letter == "y" and (index == 0 or letters[index - 1] in VOWELS):
            letters[index] = "Y"
    return "".join(letters)


def _region_after_first_consonant(word: str, start: int) -> int:
    """Return where the region begins: after the first non-vowel that follows a vowel."""
    for index in range(start + 1, len(word)):
        if word[index] not in VOWELS and word[index - 1] in VOWELS:
            return index + 1
    return len(word)


def _first_region(word: str) -> int:
    for prefix in REGION_PREFIXES:
        if word.startswith(prefix):
            return len(prefix)
    return _region_after_first_consonant(word, 0)


def _has_vowel(text: str) -> bool:
    return any(letter in VOWELS for letter in text)


def _ends_in_short_syllable(word: str) -> bool:
    if len(word) == 2:
        return word[0] in VOWELS and word[1] not in VOWELS
    if len(word) < 3:
        return False
    before, vowel, after = word[-3], word[-2], word[-1]
    return before not in VOWELS and vowel in VOWELS and after not in VOWELS and after not in "wxY"


def _strip_possessive(word: str) -> str:
    for suffix in ("'s'", "'s", "'"):
        if word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def _strip_plural(word: str) -> str:
    """Apply step 1a: plural endings."""
    if word.endswith("sses"):
        return word[:-2]
    if word.endswith(("ied", "ies")):
        return word[:-2] if len(word) > 4 else word[:-1]
    if word.endswith(("us", "ss")):
        return word
    if word.endswith("s") and _has_vowel(word[:-2]):
        return word[:-1]
    return word


def _strip_past_and_progressive(word: str, region_1: int) -> str:
    """Apply step 1b: -eed, -ed and -ing endings."""
    for suffix in ("eedly", "eed"):
        if word.endswith(suffix):
            if len(word) - len(suffix) >= region_1:
                return word[: -len(suffix)] + "ee"
            return word
    for suffix in ("ingly", "edly", "ing", "ed"):
        if word.endswith(suffix):
            stem = word[: -len(suffix)]
            if not _has_vowel(stem):
                return word
            if stem.endswith(("at", "bl", "iz")):
                return stem + "e"
            if stem.endswith(DOUBLES):
                return stem[:-1]
            if len(stem) == region_1 and _ends_in_short_syllable(stem):
                return stem + "e"
            return stem
    return word


def _replace_in_region(
    word: str, suffixes: tuple[tuple[str, str], ...], region_1: int, region_2: int
) -> str:
    """Replace the longest listed suffix, if the word ends in one and it lies in region 1."""
    for suffix, replacement in suffixes:
        if not word.endswith(suffix):
            continue
        start = len(word) - len(suffix)
        if start < region_1:
            return word
        if suffix == "ogi" and not word[:start].endswith("l"):
            return word
        if suffix == "li" and word[start - 1 : start] not in VALID_LI_ENDINGS:
            return word
        if suffix == "ative" and start < region_2:
            return word
        return word[:start] + replacement
    return word


def _strip_residual_suffix(word: str, region_2: int) -> str:
    """Apply step 4: delete a residual suffix that lies in region 2."""
    for suffix in STEP_4_SUFFIXES:
        if not word.endswith(suffix):
            continue
        start = len(word) - len(suffix)
        if start < region_2:
            return word
        if suffix == "ion" and word[start - 1 : start] not in ("s", "t"):
            return word
        return word[:start]
    return word


def _strip_final_e_or_l(word: str, region_1: int, region_2: int) -> str:
    """Apply step 5."""
    last = len(word) - 1
    if word.endswith("e"):
        if last >= region_2 or (last >= region_1 and not _ends_in_short_syllable(word[:-1])):
            return word[:-1]
    elif word.endswith("ll") and last >= region_2:
        return word[:-1]
    return word


@lru_cache(maxsize=100_000)
def stem(word: str) -> str:
    """Return the English stem of a lower-case word."""
    if len(word) <= 2:
        return word
    if word in SPECIAL_STEMS:
        return SPECIAL_STEMS[word]
    if word in UNCHANGED_WORDS:
        return word
    word = _mark_consonant_ys(word.removeprefix("'"))
    # The regions are fixed here; the steps below only shorten the word's end.
    region_1 = _first_region(word)
    region_2 = _region_after_first_consonant(word, region_1)
    word = _strip_plural(_strip_possessive(word))
    if word in UNCHANGED_AFTER_PLURALS:
        return word
    word = _strip_past_and_progressive(word, region_1)
    if len(word) > 2 and word[-1] in "yY" and word[-2] not in VOWELS:
        word = word[:-1] + "i"
    word = _replace_in_region(word, STEP_2_SUFFIXES, region_1, region_2)
    word = _replace_in_region(word, STEP_3_SUFFIXES, region_1, region_2)
    word = _strip_residual_suffix(word, region_2)
    word = _strip_final_e_or_l(word, region_1, region_2)
    return word.replace("Y", "y")
