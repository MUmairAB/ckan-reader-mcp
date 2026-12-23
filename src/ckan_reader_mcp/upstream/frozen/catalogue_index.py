"""Index the recorded datasets and score them against a query.

This stands in for the portal's search engine. How it splits text, which
fields a plain search covers and how it scores were worked out from recorded
result lists. The snapshot holds fewer datasets than the portal, so scores
computed from it differ, and with them now and then the order.

Text is split at spaces, punctuation, changes from lower to upper case and
between letters and digits; each part is lower-cased, stemmed and stripped of
accents. Parts split from one word are also indexed joined together. A score
is BM25 with the engine's defaults, on field lengths rounded the way the
engine stores them.
"""

import calendar
import json
import math
import re
import struct
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import MAXYEAR, MINYEAR, datetime, timedelta
from functools import cached_property, lru_cache
from typing import Any

from ckan_reader_mcp.upstream.frozen.catalogue_query import (
    AnyField,
    Between,
    Boosted,
    CatalogueSyntaxError,
    Everything,
    FieldText,
    Group,
    Occur,
    Query,
    Wildcard,
)
from ckan_reader_mcp.upstream.frozen.stemmer import stem

SATURATION = 1.2
LENGTH_WEIGHT = 0.75
# What the fields other than the best one add to the score of a plain word.
TIE_SHARE = 0.1
VALUE_GAP = 100
MOST_TERMS_KEPT = 100_000
# Scores are written in single precision, which ends a little above this.
HIGHEST_SCORE = 1e38

# Dataset fields of CKAN itself; every other field is one the portal added.
CORE_FIELDS = frozenset(
    {
        "groups",
        "id",
        "isopen",
        "license_id",
        "license_title",
        "metadata_created",
        "metadata_modified",
        "name",
        "notes",
        "num_resources",
        "num_tags",
        "organization",
        "owner_org",
        "private",
        "relationships_as_object",
        "relationships_as_subject",
        "resources",
        "state",
        "tags",
        "title",
        "type",
        "url",
        "version",
    }
)
DATE_FIELDS = ("metadata_created", "metadata_modified")

type Scores = dict[int, float]
type TextTest = Callable[[str], bool]


@lru_cache(maxsize=MOST_TERMS_KEPT)
def _term(part: str) -> str:
    """Return the form in which a part of a word is indexed and looked up."""
    decomposed = unicodedata.normalize("NFD", stem(part.lower()))
    return "".join(letter for letter in decomposed if not unicodedata.combining(letter))


def _parts(word: str) -> list[str]:
    """Split a word at punctuation, before a capital and between letters and digits."""
    word = re.sub(r"'[sS](?=[\W_]|$)", "", word)
    parts: list[str] = []
    for run in re.findall(r"[^\W_]+", word):
        start = 0
        for place in range(1, len(run)):
            before, after = run[place - 1], run[place]
            if (before.islower() and after.isupper()) or before.isdigit() != after.isdigit():
                parts.append(run[start:place])
                start = place
        parts.append(run[start:])
    return parts


def looked_up_terms(text: str) -> list[str]:
    """Return the terms a search text stands for."""
    return [_term(part) for word in text.split() for part in _parts(word)]


def _indexed_terms(text: str) -> Iterator[tuple[int, str, bool]]:
    """Yield each term of a text with its position and whether it is a joined one."""
    position = 0
    for word in text.split():
        parts = _parts(word)
        start = 0
        for place, part in enumerate(parts):
            position += 1
            yield position, _term(part), False
            is_last = place + 1 == len(parts)
            if is_last or parts[place + 1][0].isdigit() != part[0].isdigit():
                if place > start:
                    yield position, _term("".join(parts[start : place + 1])), True
                start = place + 1


def first_term(text: str) -> str:
    """Return the term of a text that comes first in the alphabet.

    Sorting by `title` on the portal compares these, up or down, not the titles.
    """
    return min((term for _, term, _ in _indexed_terms(text)), default="")


def _stored_length(terms: int) -> float:
    """Return a field length as the engine remembers it, in one byte: 3 and 4 are the same."""
    bits = struct.unpack(">i", struct.pack(">f", 1 / math.sqrt(terms)))[0]
    kept = (bits >> 21) << 21
    return 1 / struct.unpack(">f", struct.pack(">i", kept))[0] ** 2


def _rarity(datasets: int, holding: int) -> float:
    """Return the weight of a term that `holding` of `datasets` datasets hold."""
    return math.log(1 + (datasets - holding + 0.5) / (holding + 0.5))


class _TextField:
    """A field whose text is split into terms."""

    def __init__(self, values: Iterable[list[str]]) -> None:
        self.places: defaultdict[str, dict[int, list[int]]] = defaultdict(dict)
        self.lengths: dict[int, float] = {}
        self.term_total = 0
        for dataset, texts in enumerate(values):
            offset = own_terms = 0
            for text in texts:
                last = 0
                for position, term, is_joined in _indexed_terms(text):
                    self.places[term].setdefault(dataset, []).append(offset + position)
                    self.term_total += 1
                    own_terms += not is_joined
                    last = position
                offset += last + VALUE_GAP
            if own_terms:
                self.lengths[dataset] = _stored_length(own_terms)

    def _score(self, found: Mapping[int, int], weight: float) -> Scores:
        average = self.term_total / max(1, len(self.lengths))
        return {
            dataset: weight
            * count
            * (SATURATION + 1)
            / (
                count
                + SATURATION * (1 - LENGTH_WEIGHT + LENGTH_WEIGHT * self.lengths[dataset] / average)
            )
            for dataset, count in found.items()
        }

    def _weight(self, term: str) -> float:
        return _rarity(len(self.lengths), len(self.places.get(term, ())))

    def find(self, term: str) -> Scores:
        places = self.places.get(term, {})
        return self._score({key: len(value) for key, value in places.items()}, self._weight(term))

    def find_phrase(self, terms: list[str]) -> Scores:
        """Find the terms standing next to each other in this order."""
        columns = [self.places.get(term, {}) for term in terms]
        found: dict[int, int] = {}
        for dataset in set(columns[0]).intersection(*columns[1:]):
            others = [set(column[dataset]) for column in columns]
            count = sum(
                all(start + step in places for step, places in enumerate(others))
                for start in others[0]
            )
            if count:
                found[dataset] = count
        return self._score(found, sum(self._weight(term) for term in terms))

    def find_all(self, is_wanted: TextTest) -> set[int]:
        return {
            dataset for term, places in self.places.items() if is_wanted(term) for dataset in places
        }


class _ExactField:
    """A field whose values are compared whole, case included."""

    def __init__(self, values: Iterable[list[str]]) -> None:
        self.holders: defaultdict[str, set[int]] = defaultdict(set)
        filled = 0
        for dataset, texts in enumerate(values):
            filled += bool(texts)
            for text in texts:
                self.holders[text].add(dataset)
        self.filled = filled

    def find(self, value: str) -> Scores:
        holders = self.holders.get(value, set())
        return dict.fromkeys(holders, _rarity(self.filled, len(holders))) if holders else {}

    def find_all(self, is_wanted: TextTest) -> set[int]:
        return {
            dataset
            for value, holders in self.holders.items()
            if is_wanted(value)
            for dataset in holders
        }


def _as_text(value: Any) -> str:
    """Write the value of a portal field the way the portal hands it to the engine."""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _names(items: Iterable[Mapping[str, Any]] | None) -> list[str]:
    return [item["name"] for item in items or ()]


@dataclass(frozen=True)
class _Moment:
    """The times `NOW` can stand for in a date range."""

    now: datetime

    def read(self, text: str) -> str:
        """Read an end of a date range; return it in the form dates are recorded in."""
        if not text.startswith("NOW"):
            moment = re.fullmatch(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?)Z", text)
            if moment is None:
                raise CatalogueSyntaxError(f"Invalid Date String:'{text}'")
            return moment.group(1)
        steps = re.findall(r"/(?:DAY|HOUR|MONTH|YEAR)|[+-]\d+(?:DAY|HOUR|MONTH|YEAR)S?", text)
        if "NOW" + "".join(steps) != text:
            raise CatalogueSyntaxError(f"Invalid Date Math String:'{text}'")
        moment = self.now
        for step in steps:
            try:
                moment = _round_down(moment, step[1:]) if step[0] == "/" else _moved(moment, step)
            except OverflowError:
                raise CatalogueSyntaxError(f"Date out of range:'{text}'") from None
        return moment.isoformat(timespec="microseconds")


def _round_down(moment: datetime, unit: str) -> datetime:
    moment = moment.replace(minute=0, second=0, microsecond=0)
    if unit != "HOUR":
        moment = moment.replace(hour=0)
    if unit in ("MONTH", "YEAR"):
        moment = moment.replace(day=1)
    return moment.replace(month=1) if unit == "YEAR" else moment


def _moved(moment: datetime, step: str) -> datetime:
    """Move a time by a step such as `-3MONTHS`; raise `OverflowError` if no year is that far."""
    count = int(re.sub(r"[A-Z]+", "", step))
    if "DAY" in step:
        return moment + timedelta(days=count)
    if "HOUR" in step:
        return moment + timedelta(hours=count)
    months = moment.year * 12 + moment.month - 1 + count * (12 if "YEAR" in step else 1)
    year, month = divmod(months, 12)
    if not MINYEAR <= year <= MAXYEAR:
        raise OverflowError
    # In a shorter month its last day is meant.
    last_day = calendar.monthrange(year, month + 1)[1]
    return moment.replace(year=year, month=month + 1, day=min(moment.day, last_day))


def _wildcard_test(pattern: str) -> TextTest:
    """Build the test for a pattern in which `*` is any text and `?` any one character.

    The parts between the stars are looked for one after the other, each at its
    first place after the part before it. Nothing is tried twice, so a pattern
    of many stars takes no longer than one of few.
    """
    parts: list[list[str]] = [[]]
    for piece in re.findall(r"\\.|.", pattern, re.DOTALL):
        if piece == "*":
            parts.append([])
        else:
            parts[-1].append("." if piece == "?" else re.escape(piece[-1]))
    if len(parts) == 1:
        whole = re.compile("".join(parts[0]), re.DOTALL)
        return lambda text: whole.fullmatch(text) is not None
    head, *middle, tail = parts
    start = re.compile("".join(head), re.DOTALL)
    end = re.compile("".join(tail), re.DOTALL)
    searches: list[tuple[int, re.Pattern[str]]] = []
    for part in filter(None, middle):
        # Any characters a part begins with only move the place to look from.
        exact = next((place for place, piece in enumerate(part) if piece != "."), len(part))
        searches.append((exact, re.compile("".join(part[exact:]), re.DOTALL)))

    def is_wanted(text: str) -> bool:
        found = start.match(text)
        if found is None:
            return False
        position = found.end()
        for skipped, search in searches:
            position += skipped
            found = search.search(text, position) if position <= len(text) else None
            if found is None:
                return False
            position = found.end()
        last = len(text) - len(tail)
        return last >= position and end.match(text, last) is not None

    return is_wanted


class CatalogueIndex:
    """The recorded datasets, ready to be searched.

    `now` is the time `NOW` stands for in a date range: the time of the
    recording, so that an answer does not change with the day it is asked.
    """

    def __init__(self, datasets: list[dict[str, Any]], now: datetime) -> None:
        self.datasets = datasets
        self._moment = _Moment(now.replace(tzinfo=None))
        self._exact: dict[str, _ExactField] = {}
        self._text: dict[str, _TextField] = {}

    @cached_property
    def _text_values(self) -> dict[str, list[list[str]]]:
        """The text of every field that is split into terms, by field and dataset."""
        resources = [dataset["resources"] for dataset in self.datasets]
        return {
            "title": [[dataset["title"]] for dataset in self.datasets],
            "notes": [[dataset.get("notes") or ""] for dataset in self.datasets],
            "res_name": [[item.get("name") or "" for item in items] for items in resources],
            "res_description": [
                [item.get("description") or "" for item in items] for items in resources
            ],
            "text": [self._catch_all(dataset) for dataset in self.datasets],
        }

    @staticmethod
    def _catch_all(dataset: Mapping[str, Any]) -> list[str]:
        """Return all the text of a dataset that a plain word is looked for in.

        Not in it, as on the portal: IDs, resource formats and addresses, the
        licence, and the dates CKAN keeps itself.
        """
        texts = [dataset["name"], dataset["title"], dataset.get("notes"), dataset.get("url")]
        texts += _names(dataset.get("tags")) + _names(dataset.get("groups"))
        texts.append((dataset.get("organization") or {}).get("title"))
        for resource in dataset["resources"]:
            texts += [resource.get("name"), resource.get("description")]
        texts += [_as_text(value) for name, value in dataset.items() if name not in CORE_FIELDS]
        return [text for text in texts if text]

    def text_field(self, name: str) -> _TextField | None:
        if name not in self._text_values:
            return None
        if name not in self._text:
            self._text[name] = _TextField(self._text_values[name])
        return self._text[name]

    def values(self, dataset: Mapping[str, Any], field: str) -> list[str]:
        """Return a dataset's values of a field that is compared whole; empty if it has none."""
        match field:
            case "tags" | "groups":
                return _names(dataset.get(field))
            case "organization":
                return [dataset[field]["name"]] if dataset.get(field) else []
            case "res_format":
                return [item["format"] for item in dataset["resources"] if item.get("format")]
            case "title_string":
                return [dataset["title"]]
            case "dataset_type":
                return [dataset.get("type", "dataset")]
            case "capacity":
                return ["private" if dataset.get("private") else "public"]
            case "id" | "name" | "license_id" | "state" | "owner_org":
                return [dataset[field]] if dataset.get(field) else []
            case "metadata_created" | "metadata_modified":
                return [dataset[field]] if dataset.get(field) else []
        if field in CORE_FIELDS or dataset.get(field) in (None, ""):
            return []
        return [_as_text(dataset[field])]

    def exact_field(self, name: str) -> _ExactField:
        if name not in self._exact:
            self._exact[name] = _ExactField(self.values(item, name) for item in self.datasets)
        return self._exact[name]

    def search(self, query: Query) -> Scores:
        """Return the datasets a query finds, by their place in the catalogue, with scores."""
        scores = self._find(query) or {}
        if not all(score < HIGHEST_SCORE for score in scores.values()):
            raise CatalogueSyntaxError("The frozen portal does not support weights this large")
        return scores

    def _find(self, query: Query) -> Scores | None:
        """Search; None means the query looks for nothing at all and is left out of its group."""
        match query:
            case Everything():
                return dict.fromkeys(range(len(self.datasets)), 1.0)
            case FieldText():
                return self._find_text(query)
            case AnyField():
                return self._find_anywhere(query)
            case Wildcard():
                return self._find_pattern(query)
            case Between():
                return self._find_between(query)
            case Boosted():
                scores = self._find(query.query)
                return scores and {key: value * query.factor for key, value in scores.items()}
            case Group():
                return self._find_group(query)

    def _find_text(self, query: FieldText) -> Scores | None:
        field = self.text_field(query.field)
        if field is None:
            return self.exact_field(query.field).find(query.text)
        terms = looked_up_terms(query.text)
        if not terms:
            return None
        if query.is_phrase:
            return field.find_phrase(terms)
        found = [field.find(term) for term in terms]
        return _summed(found, needed=len(found) if query.needs_all else 1)

    def _find_anywhere(self, query: AnyField) -> Scores:
        """Find a word in the fields of a plain search; the best field counts most."""
        weighted = {"name": 4.0, "title": 4.0, "tags": 2.0, "groups": 2.0, "text": 1.0}
        best: Scores = {}
        total: Scores = {}
        for field, weight in weighted.items():
            wanted = FieldText(field, query.text, query.is_phrase, needs_all=False)
            for dataset, score in (self._find_text(wanted) or {}).items():
                best[dataset] = max(best.get(dataset, 0.0), score * weight)
                total[dataset] = total.get(dataset, 0.0) + score * weight
        return {key: top + TIE_SHARE * (total[key] - top) for key, top in best.items()}

    def _find_pattern(self, query: Wildcard) -> Scores:
        text_field = self.text_field(query.field)
        pattern = query.pattern if text_field is None else query.pattern.lower()
        field = text_field or self.exact_field(query.field)
        return dict.fromkeys(field.find_all(_wildcard_test(pattern)), 1.0)

    def _find_between(self, query: Between) -> Scores:
        low, high = query.low, query.high
        if query.field in DATE_FIELDS:
            low = low and self._moment.read(low)
            high = high and self._moment.read(high)
        found: Scores = {}
        for value, holders in self.exact_field(query.field).holders.items():
            above = low is None or value > low or (query.includes_low and value == low)
            below = high is None or value < high or (query.includes_high and value == high)
            if above and below:
                found.update(dict.fromkeys(holders, 1.0))
        return found

    def _find_group(self, group: Group) -> Scores | None:
        roles: dict[Occur, list[Scores]] = {occur: [] for occur in Occur}
        for occur, query in group.clauses:
            scores = self._find(query)
            if scores is not None:
                roles[occur].append(scores)
        required, optional = roles[Occur.MUST], roles[Occur.SHOULD]
        if not any(roles.values()):
            return None
        found = _summed(required, needed=len(required)) if required else None
        least = group.least_optional if required else max(1, group.least_optional)
        extra = _summed(optional, needed=max(1, least))
        if found is None:
            found = extra
        elif least:
            found = {key: value + extra[key] for key, value in found.items() if key in extra}
        else:
            found = {key: value + extra.get(key, 0.0) for key, value in found.items()}
        excluded = set().union(*roles[Occur.MUST_NOT])
        return {key: value for key, value in found.items() if key not in excluded}


def _summed(found: list[Scores], needed: int) -> Scores:
    """Add up scores and keep the datasets that at least `needed` of the searches found."""
    counts: defaultdict[int, int] = defaultdict(int)
    totals: defaultdict[int, float] = defaultdict(float)
    for scores in found:
        for dataset, score in scores.items():
            counts[dataset] += 1
            totals[dataset] += score
    return {dataset: total for dataset, total in totals.items() if counts[dataset] >= needed}
