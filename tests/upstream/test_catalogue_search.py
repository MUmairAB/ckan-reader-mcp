"""Reading catalogue queries and finding datasets in a small made-up catalogue."""

from datetime import UTC, datetime
from typing import Any

import pytest

from ckan_reader_mcp.upstream.frozen.catalogue_index import (
    CatalogueIndex,
    first_term,
    looked_up_terms,
)
from ckan_reader_mcp.upstream.frozen.catalogue_query import (
    AnyField,
    Between,
    Boosted,
    CatalogueSyntaxError,
    Everything,
    FieldText,
    Group,
    Occur,
    Wildcard,
    filter_query,
    language_query,
    words_query,
)
from tests.support.snapshots import dataset

MUST, SHOULD, MUST_NOT = Occur.MUST, Occur.SHOULD, Occur.MUST_NOT


def described(name: str, modified: str, tags: list[str], **fields: Any) -> dict[str, Any]:
    return dataset(
        name,
        resources=[{"id": f"{name}-csv", "name": f"{name} file", "format": "CSV"}],
        metadata_modified=modified,
        tags=[{"name": tag} for tag in tags],
        **fields,
    )


@pytest.fixture(scope="module")
def index() -> CatalogueIndex:
    datasets = [
        described("bicycle-shops", "2026-12-19T10:00:00.5", ["cycling"], topics=["Business"]),
        described("bicycle-parking", "2026-11-02T10:00:00.5", ["cycling", "bike lanes"]),
        described("parks", "2025-12-30T10:00:00.5", [], notes="Where to leave a bicycle."),
        described("noise-permits", "2026-02-28T10:00:00.5", ["on-street"]),
    ]
    return CatalogueIndex(datasets, now=datetime(2026, 12, 20, 15, tzinfo=UTC))


def found(index: CatalogueIndex, text: str) -> set[str]:
    query = language_query(text) if ":" in text else words_query(text)
    return {index.datasets[place]["name"] for place in index.search(query)}


def test_plain_words_have_to_be_found_up_to_a_share() -> None:
    def least(count: int) -> int:
        query = words_query(" ".join(["word"] * count))
        assert isinstance(query, Group)
        return query.least_optional

    assert [least(count) for count in range(1, 12)] == [1, 2, 2, 3, 4, 4, 5, 6, 7, 8, 8]


def test_only_quotes_signs_and_capital_operators_mean_something_in_plain_text() -> None:
    assert words_query('+bike -"car park" title(s)* - or') == Group(
        (
            (MUST, AnyField("bike")),
            (MUST_NOT, AnyField("car park", is_phrase=True)),
            (SHOULD, AnyField("title(s)*")),
            (SHOULD, AnyField("-")),
            (SHOULD, AnyField("or")),
        ),
        least_optional=2,
    )
    assert words_query('"bike lanes') == words_query("bike lanes")


@pytest.mark.parametrize("text", ["bike lanes -", "bike lanes + ", "bike lanes  - +-"])
def test_signs_after_the_last_word_do_not_count_as_words(text: str) -> None:
    assert words_query(text) == words_query("bike lanes")


def test_or_makes_its_neighbours_optional_in_the_query_language() -> None:
    a, b, c = (FieldText("tags", name) for name in "abc")

    assert language_query("tags:a tags:b") == Group(((MUST, a), (MUST, b)))
    assert language_query("tags:a OR tags:b") == Group(((SHOULD, a), (SHOULD, b)))
    assert language_query("tags:a OR tags:b tags:c") == Group(((SHOULD, a), (SHOULD, b), (MUST, c)))
    assert language_query("tags:(a OR b)") == Group(((SHOULD, a), (SHOULD, b)))


def test_the_query_languages_operands() -> None:
    assert language_query("*:*") == Everything()
    assert language_query('title:"bike lanes"^2') == Boosted(
        FieldText("title", "bike lanes", is_phrase=True), 2.0
    )
    assert language_query("name:bi?ycle*") == Wildcard("name", "bi?ycle*")
    assert language_query(r"name:a\:b") == FieldText("name", "a:b")
    assert language_query("d:[2026 TO *}") == Between("d", "2026", None, True, False)


@pytest.mark.parametrize(
    "text",
    ["title:(", "title:a)", 'title:"a', "tags:a AND", "OR tags:a", "tags:a OR AND b", "t:[a b]"],
)
def test_a_malformed_query_is_refused(text: str) -> None:
    with pytest.raises(CatalogueSyntaxError, match="Cannot parse"):
        language_query(text)


@pytest.mark.parametrize("text", ["title:bike~", "title:/bi.*/"])
def test_an_unsupported_query_is_refused_by_name(text: str) -> None:
    with pytest.raises(CatalogueSyntaxError, match="does not support"):
        language_query(text)


@pytest.mark.parametrize("text", ["bicycle AND", "OR", "AND bicycle", "NOT"])
def test_a_plain_text_with_a_lone_operator_is_refused(text: str) -> None:
    with pytest.raises(CatalogueSyntaxError):
        words_query(text)


def test_words_are_split_and_stemmed() -> None:
    assert looked_up_terms("CaféTO's On-Street parking2016") == [
        "cafe",
        "to",
        "on",
        "street",
        "park",
        "2016",
    ]
    assert first_term("StrollTO") == "stroll"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("bicycles", {"bicycle-shops", "bicycle-parking", "parks"}),
        ("bicycle parking", {"bicycle-parking", "parks"}),
        ("bicycle -parking", {"bicycle-shops"}),
        ("bicy", set()),
        ("title:bicycle", {"bicycle-shops", "bicycle-parking"}),
        ("title:bicycle NOT title:parking", {"bicycle-shops"}),
        ("NOT title:bicycle", {"parks", "noise-permits"}),
        ('tags:"bike lanes"', {"bicycle-parking"}),
        ("tags:Cycling", set()),
        ("name:bicycle*", {"bicycle-shops", "bicycle-parking"}),
        # The engine compares the pattern with stems, which have lost the e.
        ("title:bicycle*", set()),
        ("topics:*Business*", {"bicycle-shops"}),
        ("res_format:CSV", {"bicycle-shops", "bicycle-parking", "parks", "noise-permits"}),
        ("nonsense:bicycle", set()),
        ("metadata_modified:[2026-11-02T10:00:00.5Z TO *]", {"bicycle-shops", "bicycle-parking"}),
        ("metadata_modified:{2026-11-02T10:00:00.5Z TO *]", {"bicycle-shops"}),
        ("metadata_modified:[NOW-2DAYS TO NOW]", {"bicycle-shops"}),
        ("metadata_modified:[NOW/YEAR TO NOW-1MONTH]", {"bicycle-parking", "noise-permits"}),
    ],
)
def test_search(index: CatalogueIndex, text: str, expected: set[str]) -> None:
    if text == "NOT title:bicycle":
        query = language_query(text)
        assert {index.datasets[place]["name"] for place in index.search(query)} == expected
    else:
        assert found(index, text) == expected


def test_a_filter_that_only_holds_optional_clauses_filters_nothing(index: CatalogueIndex) -> None:
    assert len(index.search(filter_query("tags:cycling OR tags:nothing"))) == 4
    assert len(index.search(filter_query("tags:(cycling OR nothing)"))) == 2


def test_a_month_back_from_a_day_that_month_lacks_is_its_last_day() -> None:
    index = CatalogueIndex(
        [
            described("last-day", "2026-04-30T10:00:00.5", []),
            described("day-before", "2026-04-29T10:00:00.5", []),
        ],
        now=datetime(2026, 5, 31, 10, tzinfo=UTC),
    )

    assert found(index, "metadata_modified:[NOW-1MONTH TO *]") == {"last-day"}


@pytest.mark.parametrize("end", ["yesterday", "2026-12-01", "NOW-2WEEKS"])
def test_a_date_the_engine_cannot_read_is_refused(index: CatalogueIndex, end: str) -> None:
    with pytest.raises(CatalogueSyntaxError, match="Invalid Date"):
        index.search(language_query(f"metadata_modified:[{end} TO *]"))


def test_a_match_in_the_title_counts_more_than_one_in_the_text(index: CatalogueIndex) -> None:
    scores = index.search(words_query("bicycle"))
    by_name = {index.datasets[place]["name"]: score for place, score in scores.items()}

    assert by_name["bicycle-shops"] > by_name["parks"] > 0
