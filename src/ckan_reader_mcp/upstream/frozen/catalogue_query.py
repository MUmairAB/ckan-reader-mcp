"""Read a catalogue search text into a query, as the portal's search engine reads it.

The portal has two ways of reading a text. One that holds a colon, and every
filter query, is read as a query language with fields, groups, ranges and
wildcards (`language_query`). Any other text is read as plain words
(`words_query`), where only quotes, `+`, `-` and the words AND, OR and NOT mean
something and enough of the words have to be found, not all of them.

Two rules carry over from the engine and look odd. Clauses are required unless
OR stands between them, and OR makes the clause before it and the one after it
optional; beside a required clause an optional one then has no effect on what
is found. An operator that is followed by a space is a word, not an operator.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum


class CatalogueSyntaxError(Exception):
    """A search text the engine cannot read, or that this module does not support."""


class Occur(Enum):
    """What a clause means for the group it stands in."""

    MUST = "must"
    SHOULD = "should"
    MUST_NOT = "must not"


@dataclass(frozen=True)
class Everything:
    """Every dataset."""


@dataclass(frozen=True)
class FieldText:
    """Text looked for in one field.

    A text field may split it into several words: `is_phrase` asks for them
    next to each other, `needs_all` for all of them, otherwise one is enough.
    """

    field: str
    text: str
    is_phrase: bool = False
    needs_all: bool = True


@dataclass(frozen=True)
class AnyField:
    """One word or phrase looked for in all the fields a plain search covers."""

    text: str
    is_phrase: bool = False


@dataclass(frozen=True)
class Wildcard:
    """A pattern in one field; `*` stands for any text and `?` for one character."""

    field: str
    pattern: str


@dataclass(frozen=True)
class Between:
    """A range in one field; a missing end is open."""

    field: str
    low: str | None
    high: str | None
    includes_low: bool
    includes_high: bool


@dataclass(frozen=True)
class Boosted:
    """A query whose score counts `factor` times."""

    query: "Query"
    factor: float


@dataclass(frozen=True)
class Group:
    """Clauses, and how many of the optional ones must be found."""

    clauses: tuple[tuple[Occur, "Query"], ...]
    least_optional: int = 0


type Query = Everything | FieldText | AnyField | Wildcard | Between | Boosted | Group

DEFAULT_FIELD = "text"
SPACE = " \t\n\r\u3000"
SPECIAL = '!():^[]"{}~\\'
WORD = re.compile(
    rf"(?:\\.|[^{re.escape(SPACE + SPECIAL)}+\-/])(?:\\.|[^{re.escape(SPACE + SPECIAL)}])*",
    re.DOTALL,
)
QUOTED = re.compile(r'"((?:\\.|[^"\\])*)"', re.DOTALL)
RANGE = re.compile(
    r'([\[{])\s*("[^"]*"|[^\s\]}"]+)\s+TO\s+("[^"]*"|[^\s\]}"]+)\s*([\]}])', re.DOTALL
)
BOOST = re.compile(r"\^(\d+(?:\.\d+)?)")
ESCAPE = re.compile(r"\\(.)", re.DOTALL)
WILD = re.compile(r"(?<!\\)(?:\\\\)*[*?]")
OPERATORS = {"AND": "AND", "&&": "AND", "OR": "OR", "||": "OR", "NOT": "NOT", "!": "NOT"}
PLAIN_WORD = re.compile(rf'[^{SPACE}"]+')


@dataclass(frozen=True)
class _Piece:
    """One piece of a search text: an operator, a bracket, or something to look for."""

    kind: str
    text: str = ""
    query: Query | None = None


def _operand(query: Query) -> _Piece:
    return _Piece("operand", query=query)


def language_query(text: str) -> Query:
    """Read a text in the engine's query language."""
    reader = _LanguageReader(text)
    query = reader.read_group(DEFAULT_FIELD, is_nested=False)
    if isinstance(query, Group) and all(occur is Occur.MUST_NOT for occur, _ in query.clauses):
        # Alone, "not this" means everything but this; inside a group it finds nothing.
        return Group((*query.clauses, (Occur.MUST, Everything())))
    return query


def filter_query(text: str) -> Query:
    """Read a filter query, to which the portal adds its own required clauses.

    The addition is why `tags:a OR tags:b` filters nothing: both clauses are
    optional, and a dataset is let through by the portal's clauses alone.
    """
    reader = _LanguageReader(text)
    query = reader.read_group(DEFAULT_FIELD, is_nested=False, keeps_group=True)
    assert isinstance(query, Group)
    return Group((*query.clauses, (Occur.MUST, Everything())))


class _LanguageReader:
    """Reads the query language from left to right."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.position = 0

    def fail(self) -> CatalogueSyntaxError:
        return CatalogueSyntaxError(f"Cannot parse '{self.text}'")

    def unsupported(self, what: str) -> CatalogueSyntaxError:
        return CatalogueSyntaxError(f"The frozen portal does not support {what}: '{self.text}'")

    def skip_space(self) -> None:
        while self.position < len(self.text) and self.text[self.position] in SPACE:
            self.position += 1

    def take(self, pattern: re.Pattern[str]) -> re.Match[str] | None:
        match = pattern.match(self.text, self.position)
        if match is not None:
            self.position = match.end()
        return match

    def peek(self) -> str:
        return self.text[self.position : self.position + 1]

    def read_group(self, field: str, *, is_nested: bool, keeps_group: bool = False) -> Query:
        """Read clauses up to the end of the text or the closing bracket."""
        pieces = list(self._pieces(field, is_nested=is_nested))
        clauses = _clauses(pieces, requires_by_default=True)
        if clauses is None:
            raise self.fail()
        if len(clauses) == 1 and clauses[0][0] is not Occur.MUST_NOT and not keeps_group:
            return clauses[0][1]
        return Group(tuple(clauses))

    def _pieces(self, field: str, *, is_nested: bool) -> Iterator[_Piece]:
        while True:
            self.skip_space()
            character = self.peek()
            if character == "" or character == ")":
                if (character == ")") != is_nested:
                    raise self.fail()
                self.position += len(character)
                return
            if character in "+-!":
                following = self.text[self.position + 1 : self.position + 2]
                if following == "":
                    raise self.fail()
                self.position += 1
                if following in SPACE:
                    yield _operand(FieldText(field, character))
                else:
                    yield _Piece("NOT" if character in "-!" else "+")
                continue
            word = self.take(WORD)
            if word is None:
                yield _operand(self._boosted(self._operand_in(field)))
            elif word.group() in OPERATORS:
                yield _Piece(OPERATORS[word.group()])
            else:
                yield _operand(self._boosted(self._after_word(field, word.group())))

    def _after_word(self, field: str, word: str) -> Query:
        """Read on after a word: it names a field if a colon follows."""
        if self.peek() != ":":
            return self._word(field, word)
        self.position += 1
        self.skip_space()
        name = ESCAPE.sub(r"\1", word)
        value = self.take(WORD)
        if value is None:
            return self._operand_in(name)
        if name == value.group() == "*":
            return Everything()
        return self._word(name, value.group())

    def _word(self, field: str, word: str) -> Query:
        if WILD.search(word):
            return Wildcard(field, word)
        return FieldText(field, ESCAPE.sub(r"\1", word))

    def _operand_in(self, field: str) -> Query:
        """Read something other than a word: a phrase, a group or a range."""
        character = self.peek()
        if character == "(":
            self.position += 1
            return self.read_group(field, is_nested=True)
        if character == '"':
            quoted = self.take(QUOTED)
            if quoted is None:
                raise self.fail()
            return FieldText(field, ESCAPE.sub(r"\1", quoted.group(1)), is_phrase=True)
        if character and character in "[{":
            between = self.take(RANGE)
            if between is None:
                raise self.fail()
            opening, low, high, closing = between.groups()
            ends = [None if end == "*" else end.strip('"') for end in (low, high)]
            return Between(field, ends[0], ends[1], opening == "[", closing == "]")
        if character == "/":
            raise self.unsupported("regular expressions")
        raise self.fail()

    def _boosted(self, query: Query) -> Query:
        """Read what may follow an operand: a weight."""
        if self.peek() == "~":
            raise self.unsupported("fuzzy words and loose phrases")
        boost = self.take(BOOST)
        return query if boost is None else Boosted(query, float(boost.group(1)))


def words_query(text: str) -> Query:
    """Read a text as plain words, of which enough must be found."""
    clauses = _clauses(list(_plain_pieces(text)), requires_by_default=False)
    if clauses is None:
        raise CatalogueSyntaxError(f"Cannot parse '{text}'")
    optional = sum(occur is Occur.SHOULD for occur, _ in clauses)
    return Group(tuple(clauses), _least_optional(optional))


def _least_optional(count: int) -> int:
    """Return how many of `count` words must be found: `2<-1 5<80%`."""
    if count <= 2:
        return count
    return count - 1 if count <= 5 else count * 80 // 100


def _without_last_operators(text: str) -> str:
    """Drop operators at the end, which have nothing to act on, from the space before them on."""
    end = len(text)
    while end and (text[end - 1].isspace() or text[end - 1] in "+-"):
        end -= 1
    while end < len(text) and not text[end].isspace():
        end += 1
    return text[:end] if len(text) - end > 1 else text


def _plain_pieces(text: str) -> Iterator[_Piece]:
    """Split a plain text; quotes count only if every one has its partner."""
    if text.count('"') % 2:
        text = text.replace('"', " ")
    text = _without_last_operators(text)
    position = 0
    while position < len(text):
        character = text[position]
        if character in SPACE:
            position += 1
        elif character == '"':
            end = text.index('"', position + 1)
            yield _operand(AnyField(text[position + 1 : end], is_phrase=True))
            position = end + 1
        elif character in "+-" and text[position + 1 : position + 2].strip():
            yield _Piece("NOT" if character == "-" else "+")
            position += 1
        else:
            match = PLAIN_WORD.match(text, position)
            assert match is not None
            word = match.group()
            is_operator = word in ("AND", "OR", "NOT")
            yield _Piece(word) if is_operator else _operand(AnyField(word))
            position = match.end()


def _clauses(
    pieces: list[_Piece], *, requires_by_default: bool
) -> list[tuple[Occur, Query]] | None:
    """Give each operand its role from the operators around it; None if they do not fit."""
    clauses: list[tuple[Occur, Query]] = []
    joined_by = ""
    modifier = ""
    for piece in pieces:
        if piece.query is None:
            if piece.kind in ("AND", "OR"):
                if not clauses or joined_by or modifier:
                    return None
                joined_by = piece.kind
            elif modifier:
                return None
            else:
                modifier = piece.kind
            continue
        if clauses and clauses[-1][0] is not Occur.MUST_NOT:
            if joined_by == "AND":
                clauses[-1] = (Occur.MUST, clauses[-1][1])
            elif joined_by == "OR" and requires_by_default:
                clauses[-1] = (Occur.SHOULD, clauses[-1][1])
        if modifier == "NOT":
            occur = Occur.MUST_NOT
        elif requires_by_default:
            occur = Occur.SHOULD if joined_by == "OR" else Occur.MUST
        else:
            occur = Occur.MUST if modifier == "+" or joined_by == "AND" else Occur.SHOULD
        clauses.append((occur, piece.query))
        joined_by = modifier = ""
    if joined_by or modifier or not clauses:
        return None
    return clauses
