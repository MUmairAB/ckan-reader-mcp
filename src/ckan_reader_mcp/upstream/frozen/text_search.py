"""Match and rank text the way PostgreSQL's full-text search does.

The portal's row search is PostgreSQL full-text search, and the recorded
answers show its details: which rows a query finds depends on how both sides
are reduced to words, and the `rank` it returns is `ts_rank` with
normalization 32. This module reproduces the three pieces involved:

- `vector` turns a text into its words and their positions (`to_tsvector`);
- `plain_query` and `expression_query` turn a search text into a query tree
  (`plainto_tsquery` and `to_tsquery`), the second with the operators `&`,
  `|`, `!`, `<->`, `<N>`, parentheses, quoted words, `:*` and weight labels;
- `matches` and `rank` evaluate a query against a vector (`@@` and `ts_rank`).

Two configurations are known: `simple` keeps every word as written, lower
case; `english` drops English stop words and stems the rest.

The rank is computed in single precision, step by step as PostgreSQL does,
because the portal prints it to the last digit.

The query grammar, the phrase matching and the rank formulas are derived from
PostgreSQL's `tsquery.c`, `tsquery_cleanup.c`, `tsvector_op.c`, `to_tsany.c`
and `tsrank.c`. The parts of this file that derive from PostgreSQL are used
under its licence:

PostgreSQL Database Management System
(also known as Postgres, formerly known as Postgres95)

Portions Copyright (c) 1996-2026, PostgreSQL Global Development Group

Portions Copyright (c) 1994, The Regents of the University of California

Permission to use, copy, modify, and distribute this software and its
documentation for any purpose, without fee, and without a written agreement
is hereby granted, provided that the above copyright notice and this
paragraph and the following two paragraphs appear in all copies.

IN NO EVENT SHALL THE UNIVERSITY OF CALIFORNIA BE LIABLE TO ANY PARTY FOR
DIRECT, INDIRECT, SPECIAL, INCIDENTAL, OR CONSEQUENTIAL DAMAGES, INCLUDING
LOST PROFITS, ARISING OUT OF THE USE OF THIS SOFTWARE AND ITS
DOCUMENTATION, EVEN IF THE UNIVERSITY OF CALIFORNIA HAS BEEN ADVISED OF THE
POSSIBILITY OF SUCH DAMAGE.

THE UNIVERSITY OF CALIFORNIA SPECIFICALLY DISCLAIMS ANY WARRANTIES,
INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS FOR A PARTICULAR PURPOSE.  THE SOFTWARE PROVIDED HEREUNDER IS
ON AN "AS IS" BASIS, AND THE UNIVERSITY OF CALIFORNIA HAS NO OBLIGATIONS TO
PROVIDE MAINTENANCE, SUPPORT, UPDATES, ENHANCEMENTS, OR MODIFICATIONS.
"""

import math
import struct
from collections.abc import Iterator
from dataclasses import dataclass, field

from ckan_reader_mcp.upstream.frozen import text_parser
from ckan_reader_mcp.upstream.frozen.stemmer import STOP_WORDS, stem

ENGLISH = "english"
SIMPLE = "simple"
LANGUAGES = (ENGLISH, SIMPLE)

# Token types that `english` stems; it only lower-cases the other indexed types.
STEMMED_TYPES = frozenset(
    {
        text_parser.ASCIIWORD,
        text_parser.WORD,
        text_parser.ASCIIHWORD,
        text_parser.HWORD,
        text_parser.HWORD_ASCIIPART,
        text_parser.HWORD_PART,
    }
)
# Token types no configuration indexes. They do not take up a position either.
UNINDEXED_TYPES = frozenset(
    {text_parser.BLANK, text_parser.TAG, text_parser.PROTOCOL, text_parser.ENTITY}
)
LAST_POSITION = 16_383
MOST_POSITIONS_PER_WORD = 255
LONGEST_TOKEN_BYTES = 2_046
LONGEST_STEMMED_BYTES = 1_000
MOST_PHRASE_DISTANCE = 16_384

AND = "&"
OR = "|"
NOT = "!"
PHRASE = "<->"
# Which operator binds tighter; NOT alone groups from the right.
PRIORITY = {OR: 1, AND: 2, PHRASE: 3, NOT: 4}
# Characters that end a word in a search expression.
OPERATOR_CHARACTERS = frozenset("!&|()<")
WEIGHT_LABELS = "ABCD"
# Every position in a vector built from text carries the lowest weight label.
STORED_WEIGHT_LABEL = "D"
POSITION_WEIGHT = 0.1
# The sum of 1/n^2 over all n, as the rank code writes it.
ZETA_2 = 1.64493406685
FARTHEST_COUNTED_DISTANCE = 100

type Vector = dict[str, tuple[int, ...]]
type Query = Term | Not | And | Or | Phrase


class QuerySyntaxError(Exception):
    """The database would refuse this search expression; the message is its own."""


@dataclass(frozen=True)
class Term:
    """One word to find: exactly, or as the start of a word when `prefix` is set."""

    word: str
    prefix: bool = False
    weights: str = ""


@dataclass(frozen=True)
class Not:
    """True where the operand is not found."""

    operand: Query


@dataclass(frozen=True)
class And:
    """Both sides are found."""

    left: Query
    right: Query


@dataclass(frozen=True)
class Or:
    """Either side is found."""

    left: Query
    right: Query


@dataclass(frozen=True)
class Phrase:
    """The right side is found `distance` positions after the left side."""

    left: Query
    right: Query
    distance: int = 1


@dataclass(frozen=True)
class _Leaf:
    """A term of a query as first read; None stands where a stop word was."""

    term: Term | None


@dataclass(frozen=True)
class _Negation:
    """A negation in a query as first read."""

    operand: "_Draft"


@dataclass(frozen=True)
class _Pair:
    """Two parts of a query as first read, joined by AND, OR or PHRASE."""

    operator: str
    left: "_Draft"
    right: "_Draft"
    distance: int = 1


type _Draft = _Leaf | _Negation | _Pair

_STOP = _Leaf(None)


def _lower(text: str) -> str:
    """Lower-case each character by itself, as the database does."""
    if text.isascii():
        return text.lower()
    return "".join(
        lowered if len(lowered := character.lower()) == 1 else character for character in text
    )


def _is_longer(text: str, limit: int) -> bool:
    """Say whether a text takes more than `limit` bytes as UTF-8."""
    return len(text) * 4 > limit and len(text.encode()) > limit


def lexemes(text: str, language: str) -> Iterator[tuple[str, int]]:
    """Yield each indexed word of `text` with its position, counted from 1.

    A stop word is not yielded but still takes up a position; a blank or a
    tag does not.
    """
    position = 0
    for token in text_parser.tokens(text):
        if token.type in UNINDEXED_TYPES:
            continue
        if _is_longer(token.text, LONGEST_TOKEN_BYTES):
            continue
        position += 1
        word = _lower(token.text)
        if language == ENGLISH and token.type in STEMMED_TYPES:
            if word in STOP_WORDS:
                continue
            if not _is_longer(word, LONGEST_STEMMED_BYTES):
                word = stem(word)
        yield word, min(position, LAST_POSITION)


def vector(text: str, language: str) -> Vector:
    """Return the words of `text` and where each one stands."""
    found: dict[str, list[int]] = {}
    for word, position in lexemes(text, language):
        positions = found.setdefault(word, [])
        is_full = len(positions) >= MOST_POSITIONS_PER_WORD
        if not positions or (not is_full and positions[-1] not in (LAST_POSITION, position)):
            positions.append(position)
    return {word: tuple(positions) for word, positions in found.items()}


def _operand(text: str, language: str, joiner: str, prefix: bool, weights: str) -> _Draft:
    """Turn one operand's text into terms joined by `joiner`.

    A stop word between two kept words leaves a placeholder, so that a phrase
    still counts the gap; stop words before the first or after the last kept
    word leave nothing.
    """
    draft: _Draft | None = None
    last_position = 0
    for word, position in lexemes(text, language):
        if draft is not None:
            while last_position + 1 < position:
                draft = _Pair(joiner, draft, _STOP)
                last_position += 1
        last_position = position
        leaf = _Leaf(Term(word, prefix, weights))
        draft = leaf if draft is None else _Pair(joiner, draft, leaf)
    return _STOP if draft is None else draft


def _without_stops(draft: _Draft) -> tuple[Query | None, int, int]:
    """Remove stop-word placeholders from a draft query.

    Returns the tidied query, or None if nothing is left, and how many
    positions a removed placeholder adds to a phrase on the left and on the
    right of this part.
    """
    if isinstance(draft, _Leaf):
        return draft.term, 0, 0
    if isinstance(draft, _Negation):
        operand, left_gap, right_gap = _without_stops(draft.operand)
        return (None if operand is None else Not(operand)), left_gap, right_gap
    left, left_outer, left_inner = _without_stops(draft.left)
    right, right_inner, right_outer = _without_stops(draft.right)
    if draft.operator == PHRASE:
        if left is None and right is None:
            gap = left_outer + draft.distance + right_inner
            return None, gap, gap
        if left is None:
            return right, left_outer + draft.distance + right_inner, right_outer
        if right is None:
            return left, left_outer, left_inner + draft.distance + right_outer
        distance = draft.distance + left_inner + right_inner
        return Phrase(left, right, distance), left_outer, right_outer
    if left is None and right is None:
        gap = max(left_outer, right_inner)
        return None, gap, gap
    if left is None:
        return right, right_inner, right_outer
    if right is None:
        return left, left_outer, left_inner
    return (And(left, right) if draft.operator == AND else Or(left, right)), 0, 0


def plain_query(text: str, language: str) -> Query | None:
    """Return a query that needs every word of `text`, or None if no word is left."""
    return _without_stops(_operand(text, language, AND, False, ""))[0]


@dataclass(frozen=True)
class _Piece:
    """One piece of a search expression: an operand, an operator or a parenthesis."""

    kind: str
    text: str = ""
    prefix: bool = False
    weights: str = ""
    distance: int = 0


_OPERAND = "operand"
_OPERATOR = "operator"
_OPEN = "open"
_CLOSE = "close"


@dataclass
class _ExpressionReader:
    """Read a search expression piece by piece."""

    text: str
    index: int = 0
    wants_operand: bool = True
    at_start: bool = True
    depth: int = 0

    def syntax_error(self) -> QuerySyntaxError:
        return QuerySyntaxError(f'syntax error in tsquery: "{self.text}"')

    def character(self) -> str:
        return self.text[self.index] if self.index < len(self.text) else ""

    def next_piece(self) -> _Piece | None:
        """Return the next piece, or None at the end of the expression."""
        while True:
            character = self.character()
            if self.wants_operand:
                if character == NOT:
                    self.index += 1
                    self.at_start = False
                    return _Piece(_OPERATOR, NOT)
                if character == "(":
                    self.index += 1
                    self.at_start = False
                    self.depth += 1
                    return _Piece(_OPEN)
                if character == ":":
                    raise self.syntax_error()
                if not character.isspace():
                    word = self.read_word()
                    if word is not None:
                        weights, prefix = self.read_modifiers()
                        self.wants_operand = False
                        self.at_start = False
                        return _Piece(_OPERAND, word, prefix, weights)
                    if self.at_start:
                        return None
                    raise QuerySyntaxError(f'no operand in tsquery: "{self.text}"')
            else:
                if character in (AND, OR):
                    self.index += 1
                    self.wants_operand = True
                    return _Piece(_OPERATOR, character)
                distance = self.read_phrase_operator()
                if distance is not None:
                    self.wants_operand = True
                    return _Piece(_OPERATOR, PHRASE, distance=distance)
                if character == ")":
                    self.index += 1
                    self.depth -= 1
                    if self.depth < 0:
                        raise self.syntax_error()
                    return _Piece(_CLOSE)
                if character == "":
                    if self.depth:
                        raise self.syntax_error()
                    return None
                if not character.isspace():
                    raise self.syntax_error()
            self.index += 1

    def read_word(self) -> str | None:
        """Read one operand: a bare word, or text in single quotes; None at the end."""
        word: list[str] = []
        state = "start"
        state_after_escape = ""
        while True:
            character = self.character()
            if state == "start":
                if character == "":
                    return None
                if character == "'":
                    state = "quoted"
                elif character == "\\":
                    state, state_after_escape = "escaped", "word"
                elif character in OPERATOR_CHARACTERS:
                    raise self.syntax_error()
                elif not character.isspace():
                    word.append(character)
                    state = "word"
            elif state == "escaped":
                if character == "":
                    raise QuerySyntaxError(f'there is no escaped character: "{self.text}"')
                word.append(character)
                state = state_after_escape
            elif state == "word":
                if character == "\\":
                    state, state_after_escape = "escaped", "word"
                elif (
                    character == ""
                    or character.isspace()
                    or character in OPERATOR_CHARACTERS
                    or character == ":"
                ):
                    return "".join(word)
                else:
                    word.append(character)
            elif state == "quoted":
                if character == "'":
                    state = "quote_in_quoted"
                elif character == "\\":
                    state, state_after_escape = "escaped", "quoted"
                elif character == "":
                    raise self.syntax_error()
                else:
                    word.append(character)
            elif character == "'":
                # A doubled quote inside quotes stands for one quote.
                word.append(character)
                state = "quoted"
            else:
                if not word:
                    raise self.syntax_error()
                return "".join(word)
            self.index += 1

    def read_modifiers(self) -> tuple[str, bool]:
        """Read what may follow an operand's colon: weight labels and `*` for a prefix."""
        if self.character() != ":":
            return "", False
        self.index += 1
        weights: set[str] = set()
        prefix = False
        while (character := self.character()) != "":
            if character == "*":
                prefix = True
            elif character in WEIGHT_LABELS or character in WEIGHT_LABELS.lower():
                weights.add(character.upper())
            else:
                break
            self.index += 1
        return "".join(sorted(weights)), prefix

    def read_phrase_operator(self) -> int | None:
        """Read `<->` or `<N>` and return its distance; None if there is none here.

        The database accepts the operator only when something follows it.
        """
        text = self.text
        index = self.index
        if not text.startswith("<", index):
            return None
        index += 1
        distance = 1
        if text.startswith("-", index):
            index += 1
        else:
            end = index
            while end < len(text) and text[end] in "0123456789":
                end += 1
            if end == index:
                return None
            distance = int(text[index:end])
            if distance > MOST_PHRASE_DISTANCE:
                raise QuerySyntaxError(
                    "distance in phrase operator must be an integer value "
                    f"between zero and {MOST_PHRASE_DISTANCE} inclusive"
                )
            index = end
        if not text.startswith(">", index) or index + 1 >= len(text):
            return None
        self.index = index + 1
        return distance


def _read_expression(reader: _ExpressionReader, language: str, output: list[_Draft]) -> None:
    """Read pieces up to a closing parenthesis or the end; leave one draft on `output`."""
    operators: list[_Piece] = []
    while (piece := reader.next_piece()) is not None:
        if piece.kind == _OPERAND:
            output.append(_operand(piece.text, language, PHRASE, piece.prefix, piece.weights))
        elif piece.kind == _OPERATOR:
            _apply_operators(operators, output, piece.text)
            operators.append(piece)
        elif piece.kind == _OPEN:
            _read_expression(reader, language, output)
        else:
            break
    _apply_operators(operators, output, OR)


def _apply_operators(operators: list[_Piece], output: list[_Draft], incoming: str) -> None:
    """Apply the waiting operators that bind at least as tightly as the incoming one."""
    priority = PRIORITY[incoming]
    while operators:
        waiting = PRIORITY[operators[-1].text]
        if (incoming != NOT and priority > waiting) or (incoming == NOT and priority >= waiting):
            break
        operator = operators.pop()
        right = output.pop()
        if operator.text == NOT:
            output.append(_Negation(right))
        else:
            output.append(_Pair(operator.text, output.pop(), right, operator.distance))


def expression_query(text: str, language: str) -> Query | None:
    """Return the query a search expression describes, or None if no word is left.

    Raises `QuerySyntaxError` for an expression the database refuses.
    """
    output: list[_Draft] = []
    _read_expression(_ExpressionReader(text), language, output)
    if not output:
        return None
    return _without_stops(output[-1])[0]


def _term_positions(stored: Vector, term: Term) -> tuple[int, ...] | None:
    """Return where a term is found in a vector, or None if it is not."""
    if term.weights and STORED_WEIGHT_LABEL not in term.weights:
        return None
    if not term.prefix:
        return stored.get(term.word)
    positions = {
        position
        for word, found in stored.items()
        if word.startswith(term.word)
        for position in found
    }
    return tuple(sorted(positions)) if positions else None


@dataclass
class _Found:
    """Where part of a phrase was found: end positions, or their complement if `negated`."""

    positions: list[int] = field(default_factory=list)
    negated: bool = False
    width: int = 0


def _merge(
    left: _Found,
    right: _Found,
    left_offset: int,
    right_offset: int,
    *,
    both: bool = False,
    left_only: bool = False,
    right_only: bool = False,
) -> list[int]:
    """Walk two position lists in step and keep the positions the flags ask for."""
    kept: list[int] = []
    left_index = right_index = 0
    while left_index < len(left.positions) or right_index < len(right.positions):
        if left_index < len(left.positions):
            left_position = left.positions[left_index] + left_offset
        elif right_only:
            left_position = math.inf
        else:
            break
        if right_index < len(right.positions):
            right_position = right.positions[right_index] + right_offset
        elif left_only:
            right_position = math.inf
        else:
            break
        if left_position < right_position:
            if left_only:
                kept.append(int(left_position))
            left_index += 1
        elif left_position == right_position:
            if both:
                kept.append(int(right_position))
            left_index += 1
            right_index += 1
        else:
            if right_only:
                kept.append(int(right_position))
            right_index += 1
    return kept


def _find_phrase(stored: Vector, query: Query) -> _Found | None:
    """Return where a query that needs positions is found, or None if nowhere."""
    if isinstance(query, Term):
        positions = _term_positions(stored, query)
        return None if positions is None else _Found(list(positions))
    if isinstance(query, Not):
        found = _find_phrase(stored, query.operand)
        if found is None:
            return _Found(negated=True)
        if found.positions:
            found.negated = not found.negated
            return found
        return None
    left = _find_phrase(stored, query.left)
    if isinstance(query, Or):
        right = _find_phrase(stored, query.right)
        if left is None and right is None:
            return None
        left = left or _Found()
        right = right or _Found()
        width = max(left.width, right.width)
        offsets = (width - left.width, width - right.width)
        if left.negated and right.negated:
            return _Found(_merge(left, right, *offsets, both=True), True, width)
        if left.negated:
            return _Found(_merge(left, right, *offsets, left_only=True), True, width)
        if right.negated:
            return _Found(_merge(left, right, *offsets, right_only=True), True, width)
        positions = _merge(left, right, *offsets, both=True, left_only=True, right_only=True)
        return _Found(positions, False, width) if positions else None
    if left is None:
        return None
    right = _find_phrase(stored, query.right)
    if right is None:
        return None
    if isinstance(query, Phrase):
        width = query.distance + left.width + right.width
        offsets = (query.distance + right.width, 0)
    else:
        width = max(left.width, right.width)
        offsets = (width - left.width, width - right.width)
    if left.negated and right.negated:
        positions = _merge(left, right, *offsets, both=True, left_only=True, right_only=True)
        return _Found(positions, True, width)
    if left.negated:
        positions = _merge(left, right, *offsets, right_only=True)
    elif right.negated:
        positions = _merge(left, right, *offsets, left_only=True)
    else:
        positions = _merge(left, right, *offsets, both=True)
    return _Found(positions, False, width) if positions else None


def _is_found(stored: Vector, query: Query) -> bool:
    if isinstance(query, Term):
        return _term_positions(stored, query) is not None
    if isinstance(query, Not):
        return not _is_found(stored, query.operand)
    if isinstance(query, And):
        return _is_found(stored, query.left) and _is_found(stored, query.right)
    if isinstance(query, Or):
        return _is_found(stored, query.left) or _is_found(stored, query.right)
    return _find_phrase(stored, query) is not None


def matches(stored: Vector, query: Query | None) -> bool:
    """Say whether a vector satisfies a query.

    An empty query and an empty vector match nothing, not even a negation.
    """
    if query is None or not stored:
        return False
    return _is_found(stored, query)


def single(value: float) -> float:
    """Round to single precision, the precision the database computes the rank in."""
    return struct.unpack("<f", struct.pack("<f", value))[0]


SINGLE_POSITION_WEIGHT = single(POSITION_WEIGHT)


def _terms(query: Query) -> list[Term]:
    """Return the query's terms, one per distinct word, in byte order."""
    if isinstance(query, Term):
        found = [query]
    elif isinstance(query, Not):
        found = _terms(query.operand)
    else:
        found = _terms(query.left) + _terms(query.right)
    distinct: dict[str, Term] = {}
    for term in found:
        distinct.setdefault(term.word, term)
    return sorted(distinct.values(), key=lambda term: term.word.encode())


def _stored_entries(stored: Vector, term: Term) -> list[tuple[int, ...]]:
    """Return the position lists of the stored words a term names, in byte order."""
    if not term.prefix:
        positions = stored.get(term.word)
        return [] if positions is None else [positions]
    words = sorted(
        (word for word in stored if word.startswith(term.word)), key=lambda word: word.encode()
    )
    return [stored[word] for word in words]


def _rank_of_any(stored: Vector, terms: list[Term]) -> float:
    """Rank a query whose terms are alternatives: each found word adds on its own."""
    weight = SINGLE_POSITION_WEIGHT
    total = 0.0
    for term in terms:
        for positions in _stored_entries(stored, term):
            occurrences = 0.0
            for index in range(len(positions)):
                occurrences = single(occurrences + single(weight / ((index + 1) * (index + 1))))
            total = single(total + single(single(weight + occurrences) - weight) / ZETA_2)
    return single(total / len(terms)) if terms else total


def _closeness(distance: int) -> float:
    """Return how much two words `distance` positions apart count for."""
    if distance > FARTHEST_COUNTED_DISTANCE:
        return single(1e-30)
    return single(1.0 / (1.005 + 0.05 * math.exp(single(distance) / 1.5 - 2)))


def _rank_of_all(stored: Vector, terms: list[Term]) -> float:
    """Rank a query that needs all its terms: pairs of words count more the closer they are."""
    if len(terms) < 2:
        return _rank_of_any(stored, terms)
    weight = SINGLE_POSITION_WEIGHT
    pair_weight = single(weight * weight)
    total = -1.0
    latest: list[tuple[int, ...] | None] = [None] * len(terms)
    for index, term in enumerate(terms):
        for positions in _stored_entries(stored, term):
            latest[index] = positions
            for earlier in latest[:index]:
                if earlier is None:
                    continue
                for position in positions:
                    for other in earlier:
                        distance = abs(position - other)
                        if distance == 0:
                            continue
                        pair = single(math.sqrt(single(pair_weight * _closeness(distance))))
                        total = pair if total < 0 else single(1.0 - (1.0 - total) * (1.0 - pair))
    return total


def rank(stored: Vector, query: Query | None) -> float:
    """Return the rank the database gives a vector for a query, as `ts_rank(..., 32)`."""
    if query is None or not stored:
        return 0.0
    terms = _terms(query)
    if isinstance(query, And | Phrase):
        value = _rank_of_all(stored, terms)
    else:
        value = _rank_of_any(stored, terms)
    if value < 0:
        value = single(1e-20)
    return single(value / single(value + 1))


def rank_text(value: float) -> str:
    """Write a rank as the database prints it: the shortest digits that read back the same."""
    if value == 0:
        return "0"
    for digits in range(1, 10):
        text = f"{value:.{digits}g}"
        if single(float(text)) == value:
            return text
    return f"{value:.9g}"
