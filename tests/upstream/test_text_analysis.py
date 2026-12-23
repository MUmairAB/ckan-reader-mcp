"""Splitting, stemming, ordering and ranking text as the portal's database does.

Expected values come from two places: the examples in PostgreSQL's
documentation of its text search, and answers recorded from the portal.
"""

import pytest

from ckan_reader_mcp.upstream.frozen import text_parser
from ckan_reader_mcp.upstream.frozen.collation import sort_key
from ckan_reader_mcp.upstream.frozen.stemmer import STOP_WORDS, stem
from ckan_reader_mcp.upstream.frozen.text_search import (
    ENGLISH,
    SIMPLE,
    And,
    Not,
    Or,
    Phrase,
    QuerySyntaxError,
    Term,
    expression_query,
    matches,
    plain_query,
    rank,
    rank_text,
    vector,
)


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        # The words behind the recorded searches that find nothing: the stem is not the word.
        ("committee", "committe"),
        ("city", "citi"),
        ("community", "communiti"),
        ("complete", "complet"),
        ("etobicoke", "etobicok"),
        ("pumping", "pump"),
        # ... and behind those that do.
        ("audit", "audit"),
        ("council", "council"),
        ("queensway", "queensway"),
        # One word for each step of the algorithm.
        ("caresses", "caress"),
        ("ponies", "poni"),
        ("cats", "cat"),
        ("agreed", "agre"),
        ("hopping", "hop"),
        ("happy", "happi"),
        ("relational", "relat"),
        ("electrical", "electr"),
        ("adjustment", "adjust"),
        ("rate", "rate"),
        ("controlling", "control"),
        # Exceptions, and words too short to have an ending.
        ("skies", "sky"),
        ("news", "news"),
        ("generously", "generous"),
        ("by", "by"),
        ("king's", "king"),
    ],
)
def test_stem(word: str, expected: str) -> None:
    assert stem(word) == expected


def test_stop_words_are_the_databases_list() -> None:
    assert len(STOP_WORDS) == 127
    assert {"the", "and", "of", "not"} <= STOP_WORDS
    assert "committee" not in STOP_WORDS


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "123 - a number",
            [
                (text_parser.UINT, "123"),
                (text_parser.ASCIIWORD, "a"),
                (text_parser.ASCIIWORD, "number"),
            ],
        ),
        (
            "foo-bar-beta1",
            [
                (text_parser.NUMHWORD, "foo-bar-beta1"),
                (text_parser.HWORD_ASCIIPART, "foo"),
                (text_parser.HWORD_ASCIIPART, "bar"),
                (text_parser.HWORD_NUMPART, "beta1"),
            ],
        ),
        (
            "http://example.com/stuff/index.html",
            [
                (text_parser.PROTOCOL, "http://"),
                (text_parser.URL, "example.com/stuff/index.html"),
                (text_parser.HOST, "example.com"),
                (text_parser.URL_PATH, "/stuff/index.html"),
            ],
        ),
        # Seen in the portal's search totals: a range of years is a number and a negative one.
        ("2010-2014", [(text_parser.UINT, "2010"), (text_parser.INT, "-2014")]),
        ("87.60000000000001", [(text_parser.FLOAT, "87.60000000000001")]),
    ],
)
def test_tokens(text: str, expected: list[tuple[int, str]]) -> None:
    found = [
        (token.type, token.text)
        for token in text_parser.tokens(text)
        if token.type != text_parser.BLANK
    ]

    assert found == expected


def test_tokens_cover_the_whole_text() -> None:
    text = "Café n° 5, <b>open</b> daily: 9-5 & 7.5e3 a@example.org"

    joined = "".join(
        token.text
        for token in text_parser.tokens(text)
        if token.type
        not in {text_parser.HWORD_PART, text_parser.HWORD_ASCIIPART, text_parser.HWORD_NUMPART}
    )

    assert joined == text


def test_a_vector_keeps_the_positions_of_dropped_words() -> None:
    text = "a fat  cat sat on a mat - it ate a fat rats"

    assert vector(text, ENGLISH) == {
        "ate": (9,),
        "cat": (3,),
        "fat": (2, 11),
        "mat": (7,),
        "rat": (12,),
        "sat": (4,),
    }
    assert vector("The Fat Rats", SIMPLE) == {"the": (1,), "fat": (2,), "rats": (3,)}


def test_a_plain_query_asks_for_every_word_that_is_left() -> None:
    assert plain_query("The Fat Rats", ENGLISH) == And(Term("fat"), Term("rat"))
    assert plain_query("The Fat & Rats:C", ENGLISH) == And(And(Term("fat"), Term("rat")), Term("c"))
    assert plain_query("the of and", ENGLISH) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("The & Fat & Rats", And(Term("fat"), Term("rat"))),
        ("Fat | Rats:AB", Or(Term("fat"), Term("rat", weights="AB"))),
        ("supern:*", Term("supern", prefix=True)),
        ("!audit", Not(Term("audit"))),
        ("fatal <-> error", Phrase(Term("fatal"), Term("error"), 1)),
        ("fat <2> cat", Phrase(Term("fat"), Term("cat"), 2)),
        # A stop word inside a phrase leaves a gap.
        ("cat <-> the <-> rat", Phrase(Term("cat"), Term("rat"), 2)),
    ],
)
def test_an_expression_query(text: str, expected: object) -> None:
    assert expression_query(text, ENGLISH) == expected


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("audit &", 'no operand in tsquery: "audit &"'),
        ("audit committee", 'syntax error in tsquery: "audit committee"'),
        ("(audit", 'syntax error in tsquery: "(audit"'),
    ],
)
def test_a_malformed_expression_is_refused_in_the_databases_words(text: str, message: str) -> None:
    with pytest.raises(QuerySyntaxError) as raised:
        expression_query(text, ENGLISH)

    assert str(raised.value) == message


@pytest.mark.parametrize(
    ("query", "text", "expected"),
    [
        ("fatal <-> error", "fatal error", True),
        ("fatal <-> error", "error is not fatal", False),
        ("cat & !dog", "a cat", True),
        ("cat & !dog", "a cat and a dog", False),
        ("coun:*", "city council", True),
    ],
)
def test_matches(query: str, text: str, expected: bool) -> None:
    assert matches(vector(text, SIMPLE), expression_query(query, SIMPLE)) is expected


def test_an_empty_query_and_an_empty_text_match_nothing() -> None:
    assert not matches(vector("audit", SIMPLE), None)
    assert not matches({}, expression_query("!audit", SIMPLE))


@pytest.mark.parametrize(
    ("query", "text", "expected"),
    [
        ("audit", "Audit Committee 2010-2014", "0.057308756"),
        ("audit", "audit the audit", "0.0706241"),
        ("north york", "North York Community Council", "0.09016734"),
        ("toronto east york", "Toronto and East York", "0.21067968"),
    ],
)
def test_rank_is_the_recorded_value(query: str, text: str, expected: str) -> None:
    value = rank(vector(text, SIMPLE), plain_query(query, ENGLISH))

    assert rank_text(value) == expected


def test_rank_of_either_word_and_of_a_negation() -> None:
    stored = vector("Audit Committee", SIMPLE)

    assert rank_text(rank(stored, expression_query("audit | council", ENGLISH))) == "0.029499672"
    assert rank_text(rank(stored, expression_query("!council", ENGLISH))) == "0"


def test_text_is_ordered_by_letters_first_and_punctuation_last() -> None:
    # Orders seen in answers the portal sorted itself.
    recorded = [
        "26 Ashbridges Bay Park Rd",
        "520 LAKE SHORE BLVD E",
        " 62 Villiers St",
        "THE QUEENSWAY",
        "THE QUEENSWAY*EAS",
        "THE QUEENSWAY TO HUMBER TREATMENT PLANT",
    ]

    mixed = [recorded[place] for place in (3, 0, 5, 1, 4, 2)]

    assert sorted(mixed, key=sort_key) == recorded
    assert sort_key("audit") < sort_key("Audit") < sort_key("audits")
    assert sort_key("cafe") < sort_key("café") < sort_key("cafes")
