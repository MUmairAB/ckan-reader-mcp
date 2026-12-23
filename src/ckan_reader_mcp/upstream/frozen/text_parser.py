"""Split text into search tokens the way PostgreSQL's default text parser does.

The portal's row search runs on PostgreSQL full-text search, and what a search
finds depends on how that parser cuts a cell into tokens: "2010-2014" becomes
the numbers 2010 and -2014, "ISLAND-121" the word "island" and the number
-121, "Apt.Bldg" one host name, "A/B" one file path. A simpler tokenizer
would find rows the portal does not, so this module follows the parser's
state machine: its states, the order in which each state tries its
alternatives, and its backtracking.

The state tables are derived from PostgreSQL's `wparser_def.c`. Left out: the
rule that skips the content of script and style elements, and the fixed list
of spacing marks (Unicode's mark categories stand in for it). The parts of
this file that derive from PostgreSQL are used under its licence:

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

import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import NamedTuple

# Token types, named as PostgreSQL names them.
ASCIIWORD = "asciiword"
WORD = "word"
NUMWORD = "numword"
EMAIL = "email"
URL = "url"
HOST = "host"
SFLOAT = "sfloat"
VERSION = "version"
HWORD_NUMPART = "hword_numpart"
HWORD_PART = "hword_part"
HWORD_ASCIIPART = "hword_asciipart"
BLANK = "blank"
TAG = "tag"
PROTOCOL = "protocol"
NUMHWORD = "numhword"
ASCIIHWORD = "asciihword"
HWORD = "hword"
URL_PATH = "url_path"
FILE = "file"
FLOAT = "float"
INT = "int"
UINT = "uint"
ENTITY = "entity"

# What an action does besides choosing the next state.
BINGO = 1  # a token ends here
POP = 2  # this path failed: go back to the saved position and try its next alternative
PUSH = 4  # save the position, then try this path
RERUN = 8  # look at the same character again in the new state
CLEAR = 16  # forget the last saved position: this path is taken
MERGE = 32  # carry on from here in the state that was saved
CLEAR_ALL = 64  # forget every saved position

MARK_CATEGORIES = frozenset({"Mn", "Mc", "Me", "Cf"})
URL_EXCLUDED = frozenset('"<>\\^`{|}')

type Test = Callable[["_Parser", str, str], bool]


class Token(NamedTuple):
    """One piece of the text: its type and the text itself."""

    type: str
    text: str


@dataclass
class _Cursor:
    """A place in the text and the state there; saved cursors form a chain to go back to."""

    state: str
    position: int
    token_length: int
    pushed_at: int | None = None
    previous: "_Cursor | None" = None


@dataclass(frozen=True)
class _Action:
    """One alternative of a state: tried if `test` accepts the character."""

    test: Test | None
    argument: str
    flags: int
    next_state: str | None
    token_type: str
    special: Callable[["_Parser"], None] | None


def _is_end(_parser: "_Parser", character: str, _argument: str) -> bool:
    return character == ""


def _is_ascii_letter(_parser: "_Parser", character: str, _argument: str) -> bool:
    return character.isascii() and character.isalpha()


def _is_letter(_parser: "_Parser", character: str, _argument: str) -> bool:
    return character.isalpha()


def _is_digit(_parser: "_Parser", character: str, _argument: str) -> bool:
    return character != "" and character in "0123456789"


def _is_hex_digit(_parser: "_Parser", character: str, _argument: str) -> bool:
    return character != "" and character in "0123456789abcdefABCDEF"


def _is_letter_or_digit(parser: "_Parser", character: str, argument: str) -> bool:
    return character.isalpha() or _is_digit(parser, character, argument)


def _is_not_letter_or_digit(parser: "_Parser", character: str, argument: str) -> bool:
    return character != "" and not _is_letter_or_digit(parser, character, argument)


def _is_space(_parser: "_Parser", character: str, _argument: str) -> bool:
    return character.isspace()


def _is_mark(_parser: "_Parser", character: str, _argument: str) -> bool:
    return character != "" and unicodedata.category(character) in MARK_CATEGORIES


def _is(_parser: "_Parser", character: str, argument: str) -> bool:
    return character == argument


def _is_url_character(_parser: "_Parser", character: str, _argument: str) -> bool:
    return character != "" and "\x20" < character < "\x7f" and character not in URL_EXCLUDED


def _stops_host(parser: "_Parser", _character: str, _argument: str) -> bool:
    """Say, once, that a host being read again as part of a web address ends here."""
    if parser.want_host:
        parser.want_host = False
        return True
    return False


def _is_host(parser: "_Parser", _character: str, _argument: str) -> bool:
    """Read a host name from here with a second parser; step over it if there is one."""
    probe = _Parser(parser.text, parser.cursor.position, want_host=True)
    if not probe.advance() or probe.token_type != HOST:
        return False
    parser.cursor.position += probe.token_length
    parser.cursor.token_length += probe.token_length
    return True


def _is_url_path(parser: "_Parser", _character: str, _argument: str) -> bool:
    """Read the path of a web address from here; step over it if there is one."""
    probe = _Parser(parser.text, parser.cursor.position)
    probe.cursor = _Cursor("url_path_first", probe.cursor.position, 0, None, probe.cursor)
    if not probe.advance() or probe.token_type != URL_PATH:
        return False
    parser.cursor.position += probe.token_length
    parser.cursor.token_length += probe.token_length
    return True


def _rewind_to_token_start(parser: "_Parser") -> None:
    """Go back to where the token began, so its parts are read again as tokens."""
    parser.cursor.position -= parser.cursor.token_length


def _rewind_for_host(parser: "_Parser") -> None:
    parser.want_host = True
    _rewind_to_token_start(parser)


def _restart_token(parser: "_Parser") -> None:
    _rewind_to_token_start(parser)
    parser.cursor.token_length = 0


def _step(test: Test | None, state: str | None, argument: str = "") -> _Action:
    return _Action(test, argument, 0, state, "", None)


def _try(test: Test, state: str, argument: str = "") -> _Action:
    return _Action(test, argument, PUSH, state, "", None)


def _fail(test: Test | None = None) -> _Action:
    return _Action(test, "", POP, None, "", None)


def _commit(test: Test, state: str, argument: str = "") -> _Action:
    return _Action(test, argument, CLEAR, state, "", None)


def _token(
    test: Test | None,
    token_type: str,
    state: str = "base",
    *,
    argument: str = "",
    flags: int = 0,
    special: Callable[["_Parser"], None] | None = None,
) -> _Action:
    return _Action(test, argument, BINGO | flags, state, token_type, special)


def _compound(token_type: str, test: Test | None = None) -> _Action:
    """End a hyphenated word and arrange for its parts to follow as tokens."""
    return _token(test, token_type, "hyphen_parts", flags=CLEAR_ALL, special=_rewind_to_token_start)


STATES: dict[str, tuple[_Action, ...]] = {
    "base": (
        _step(_is_end, None),
        _try(_is, "tag_first", "<"),
        _step(_is_ascii_letter, "ascii_word"),
        _step(_is_letter, "word"),
        _step(_is_digit, "unsigned_int"),
        _try(_is, "signed_int_first", "-"),
        _try(_is, "signed_int_first", "+"),
        _try(_is, "entity_first", "&"),
        _try(_is, "file_twiddle", "~"),
        _try(_is, "file_first", "/"),
        _try(_is, "path_first_first", "."),
        _step(None, "space"),
    ),
    "space": (
        _token(_is_end, BLANK),
        _token(_is, BLANK, argument="<"),
        _token(_is, BLANK, argument="-"),
        _token(_is, BLANK, argument="+"),
        _token(_is, BLANK, argument="&"),
        _token(_is, BLANK, argument="/"),
        _step(_is_not_letter_or_digit, "space"),
        _token(None, BLANK),
    ),
    "ascii_word": (
        _token(_is_end, ASCIIWORD),
        _step(_is_ascii_letter, None),
        _try(_is, "host_first_domain", "."),
        _try(_is, "file_next", "."),
        _try(_is, "host_first_alnum", "-"),
        _try(_is, "hyphen_ascii_word_first", "-"),
        _try(_is, "host_first_alnum", "_"),
        _try(_is, "email", "@"),
        _try(_is, "protocol_first", ":"),
        _try(_is, "file_first", "/"),
        _try(_is_digit, "host"),
        _step(_is_digit, "num_word"),
        _step(_is_letter, "word"),
        _step(_is_mark, "word"),
        _token(None, ASCIIWORD),
    ),
    "word": (
        _token(_is_end, WORD),
        _step(_is_letter, None),
        _step(_is_mark, None),
        _step(_is_digit, "num_word"),
        _try(_is, "hyphen_word_first", "-"),
        _token(None, WORD),
    ),
    "num_word": (
        _token(_is_end, NUMWORD),
        _step(_is_letter_or_digit, "num_word"),
        _step(_is_mark, "num_word"),
        _try(_is, "email", "@"),
        _try(_is, "file_first", "/"),
        _try(_is, "file_next", "."),
        _try(_is, "hyphen_num_word_first", "-"),
        _token(None, NUMWORD),
    ),
    "unsigned_int": (
        _token(_is_end, UINT),
        _step(_is_digit, None),
        _try(_is, "host_first_domain", "."),
        _try(_is, "unsigned_decimal_first", "."),
        _try(_is, "mantissa_first", "e"),
        _try(_is, "mantissa_first", "E"),
        _try(_is, "host_first_alnum", "-"),
        _try(_is, "host_first_alnum", "_"),
        _try(_is, "email", "@"),
        _try(_is_ascii_letter, "host"),
        _step(_is_letter, "num_word"),
        _step(_is_mark, "num_word"),
        _try(_is, "file_first", "/"),
        _token(None, UINT),
    ),
    "signed_int_first": (
        _fail(_is_end),
        _commit(_is_digit, "signed_int"),
        _fail(),
    ),
    "signed_int": (
        _token(_is_end, INT),
        _step(_is_digit, None),
        _try(_is, "decimal_first", "."),
        _try(_is, "mantissa_first", "e"),
        _try(_is, "mantissa_first", "E"),
        _token(None, INT),
    ),
    "unsigned_decimal_first": (
        _fail(_is_end),
        _commit(_is_digit, "unsigned_decimal"),
        _fail(),
    ),
    "unsigned_decimal": (
        _token(_is_end, FLOAT),
        _step(_is_digit, "unsigned_decimal"),
        _try(_is, "version_first", "."),
        _try(_is, "mantissa_first", "e"),
        _try(_is, "mantissa_first", "E"),
        _token(None, FLOAT),
    ),
    "decimal_first": (
        _fail(_is_end),
        _commit(_is_digit, "decimal"),
        _fail(),
    ),
    "decimal": (
        _token(_is_end, FLOAT),
        _step(_is_digit, "decimal"),
        _try(_is, "signed_version", "."),
        _try(_is, "mantissa_first", "e"),
        _try(_is, "mantissa_first", "E"),
        _token(None, FLOAT),
    ),
    # A signed decimal followed by another ".digit" is a version after all:
    # the sign becomes a blank and the number is read again without it.
    "signed_version": (
        _fail(_is_end),
        _Action(_is_digit, "", RERUN, "signed_version_sign", "", _restart_token),
        _fail(),
    ),
    "signed_version_sign": (
        _fail(_is_end),
        _token(_is_digit, BLANK, "unsigned_int", flags=CLEAR_ALL),
        _step(None, None),
    ),
    "version_first": (
        _fail(_is_end),
        _commit(_is_digit, "version"),
        _fail(),
    ),
    "version": (
        _token(_is_end, VERSION),
        _step(_is_digit, "version"),
        _try(_is, "version_first", "."),
        _token(None, VERSION),
    ),
    "mantissa_first": (
        _fail(_is_end),
        _commit(_is_digit, "mantissa"),
        _step(_is, "mantissa_sign", "+"),
        _step(_is, "mantissa_sign", "-"),
        _fail(),
    ),
    "mantissa_sign": (
        _fail(_is_end),
        _commit(_is_digit, "mantissa"),
        _fail(),
    ),
    "mantissa": (
        _token(_is_end, SFLOAT),
        _step(_is_digit, "mantissa"),
        _token(None, SFLOAT),
    ),
    "entity_first": (
        _fail(_is_end),
        _step(_is, "entity_number_first", "#"),
        _step(_is_ascii_letter, "entity"),
        _step(_is, "entity", ":"),
        _step(_is, "entity", "_"),
        _fail(),
    ),
    "entity": (
        _fail(_is_end),
        _step(_is_letter_or_digit, "entity"),
        _step(_is, "entity", ":"),
        _step(_is, "entity", "_"),
        _step(_is, "entity", "."),
        _step(_is, "entity", "-"),
        _step(_is, "entity_end", ";"),
        _fail(),
    ),
    "entity_number_first": (
        _fail(_is_end),
        _step(_is, "entity_hex_first", "x"),
        _step(_is, "entity_hex_first", "X"),
        _step(_is_digit, "entity_number"),
        _fail(),
    ),
    "entity_hex_first": (
        _fail(_is_end),
        _step(_is_hex_digit, "entity_hex"),
        _fail(),
    ),
    "entity_number": (
        _fail(_is_end),
        _step(_is_digit, "entity_number"),
        _step(_is, "entity_end", ";"),
        _fail(),
    ),
    "entity_hex": (
        _fail(_is_end),
        _step(_is_hex_digit, "entity_hex"),
        _step(_is, "entity_end", ";"),
        _fail(),
    ),
    "entity_end": (_token(None, ENTITY, flags=CLEAR),),
    "tag_first": (
        _fail(_is_end),
        _try(_is, "tag_close_first", "/"),
        _try(_is, "comment_first", "!"),
        _try(_is, "xml_begin", "?"),
        _try(_is_ascii_letter, "tag_name"),
        _try(_is, "tag_name", ":"),
        _try(_is, "tag_name", "_"),
        _fail(),
    ),
    "xml_begin": (
        _fail(_is_end),
        _step(_is_ascii_letter, "tag"),
        _fail(),
    ),
    "tag_close_first": (
        _fail(_is_end),
        _step(_is_ascii_letter, "tag_name"),
        _fail(),
    ),
    "tag_name": (
        _fail(_is_end),
        _step(_is, "tag_begin_end", "/"),
        _step(_is, "tag_end", ">"),
        _step(_is_space, "tag"),
        _step(_is_letter_or_digit, None),
        _step(_is, None, ":"),
        _step(_is, None, "_"),
        _step(_is, None, "."),
        _step(_is, None, "-"),
        _fail(),
    ),
    "tag_begin_end": (
        _fail(_is_end),
        _step(_is, "tag_end", ">"),
        _fail(),
    ),
    "tag": (
        _fail(_is_end),
        _step(_is, "tag_end", ">"),
        _step(_is, "tag_single_quoted", "'"),
        _step(_is, "tag_double_quoted", '"'),
        _step(_is_ascii_letter, None),
        _step(_is_digit, None),
        *(_step(_is, None, character) for character in "=-_#/:.&?%~"),
        _step(_is_space, None),
        _fail(),
    ),
    "tag_single_quoted": (
        _fail(_is_end),
        _try(_is, "tag_escaped", "\\"),
        _step(_is, "tag", "'"),
        _step(None, None),
    ),
    "tag_double_quoted": (
        _fail(_is_end),
        _try(_is, "tag_escaped", "\\"),
        _step(_is, "tag", '"'),
        _step(None, None),
    ),
    "tag_escaped": (
        _fail(_is_end),
        _Action(None, "", MERGE, None, "", None),
    ),
    "tag_end": (_token(None, TAG, flags=CLEAR_ALL),),
    "comment_first": (
        _fail(_is_end),
        _step(_is, "comment_last", "-"),
        _step(_is, "tag", "D"),
        _step(_is, "tag", "d"),
        _fail(),
    ),
    "comment_last": (
        _fail(_is_end),
        _step(_is, "comment", "-"),
        _fail(),
    ),
    "comment": (
        _fail(_is_end),
        _step(_is, "comment_close_first", "-"),
        _step(None, None),
    ),
    "comment_close_first": (
        _fail(_is_end),
        _step(_is, "comment_close_last", "-"),
        _step(None, "comment"),
    ),
    "comment_close_last": (
        _fail(_is_end),
        _step(_is, None, "-"),
        _step(_is, "comment_end", ">"),
        _step(None, "comment"),
    ),
    "comment_end": (_token(None, TAG, flags=CLEAR_ALL),),
    "host_first_domain": (
        _fail(_is_end),
        _step(_is_ascii_letter, "host_domain_second"),
        _step(_is_digit, "host"),
        _fail(),
    ),
    "host_domain_second": (
        _fail(_is_end),
        _step(_is_ascii_letter, "host_domain"),
        _try(_is_digit, "host"),
        _try(_is, "host_first_alnum", "-"),
        _try(_is, "host_first_alnum", "_"),
        _try(_is, "host_first_domain", "."),
        _try(_is, "email", "@"),
        _fail(),
    ),
    "host_domain": (
        _token(_is_end, HOST, flags=CLEAR_ALL),
        _step(_is_ascii_letter, "host_domain"),
        _try(_is_digit, "host"),
        _try(_is, "port_first", ":"),
        _try(_is, "host_first_alnum", "-"),
        _try(_is, "host_first_alnum", "_"),
        _try(_is, "host_first_domain", "."),
        _try(_is, "email", "@"),
        _fail(_is_digit),
        _token(_stops_host, HOST, "url_path_start", flags=CLEAR_ALL),
        _try(_is, "full_url", "/"),
        _token(None, HOST, flags=CLEAR_ALL),
    ),
    "port_first": (
        _fail(_is_end),
        _step(_is_digit, "port"),
        _fail(),
    ),
    "port": (
        _token(_is_end, HOST, flags=CLEAR_ALL),
        _step(_is_digit, "port"),
        _token(_stops_host, HOST, "url_path_start", flags=CLEAR_ALL),
        _try(_is, "full_url", "/"),
        _token(None, HOST, flags=CLEAR_ALL),
    ),
    "host_first_alnum": (
        _fail(_is_end),
        _step(_is_digit, "host"),
        _step(_is_ascii_letter, "host"),
        _fail(),
    ),
    "host": (
        _fail(_is_end),
        _step(_is_digit, "host"),
        _step(_is_ascii_letter, "host"),
        _try(_is, "email", "@"),
        _try(_is, "host_first_domain", "."),
        _try(_is, "host_first_alnum", "-"),
        _try(_is, "host_first_alnum", "_"),
        _fail(),
    ),
    "email": (
        _fail(_stops_host),
        _token(_is_host, EMAIL, flags=CLEAR_ALL),
        _fail(),
    ),
    "file_first": (
        _fail(_is_end),
        _step(_is_ascii_letter, "file"),
        _step(_is_digit, "file"),
        _step(_is, "path_first", "."),
        _step(_is, "file", "_"),
        _fail(),
    ),
    "file_twiddle": (
        _fail(_is_end),
        _step(_is_ascii_letter, "file"),
        _step(_is_digit, "file"),
        _step(_is, "file", "_"),
        _step(_is, "file_first", "/"),
        _fail(),
    ),
    "path_first": (
        _fail(_is_end),
        _step(_is_ascii_letter, "file"),
        _step(_is_digit, "file"),
        _step(_is, "file", "_"),
        _step(_is, "path_second", "."),
        _step(_is, "file_first", "/"),
        _fail(),
    ),
    "path_first_first": (
        _fail(_is_end),
        _step(_is, "path_second", "."),
        _step(_is, "file_first", "/"),
        _fail(),
    ),
    "path_second": (
        _token(_is_end, FILE, flags=CLEAR),
        _Action(_is, "/", PUSH, "file_first", "", None),
        _token(_is, FILE, argument="/", flags=CLEAR),
        _token(_is_space, FILE, flags=CLEAR),
        _fail(),
    ),
    "file": (
        _token(_is_end, FILE),
        _step(_is_ascii_letter, "file"),
        _step(_is_digit, "file"),
        _try(_is, "file_next", "."),
        _step(_is, "file", "_"),
        _step(_is, "file", "-"),
        _try(_is, "file_first", "/"),
        _token(None, FILE),
    ),
    "file_next": (
        _fail(_is_end),
        _commit(_is_ascii_letter, "file"),
        _commit(_is_digit, "file"),
        _commit(_is, "file", "_"),
        _fail(),
    ),
    "url_path_first": (
        _fail(_is_end),
        _step(_is_url_character, "url_path"),
        _fail(),
    ),
    "url_path_start": (_step(None, "url_path"),),
    "url_path": (
        _token(_is_end, URL_PATH),
        _step(_is_url_character, "url_path"),
        _token(None, URL_PATH),
    ),
    "full_url": (
        _fail(_is_end),
        _token(_is_url_path, URL, flags=CLEAR_ALL, special=_rewind_for_host),
        _fail(),
    ),
    "protocol_first": (
        _fail(_is_end),
        _step(_is, "protocol_second", "/"),
        _fail(),
    ),
    "protocol_second": (
        _fail(_is_end),
        _step(_is, "protocol_end", "/"),
        _fail(),
    ),
    "protocol_end": (_token(None, PROTOCOL, flags=CLEAR_ALL),),
    "hyphen_ascii_word_first": (
        _fail(_is_end),
        _step(_is_ascii_letter, "hyphen_ascii_word"),
        _step(_is_letter, "hyphen_word"),
        _step(_is_digit, "hyphen_digit_lookahead"),
        _fail(),
    ),
    "hyphen_ascii_word": (
        _compound(ASCIIHWORD, _is_end),
        _step(_is_ascii_letter, "hyphen_ascii_word"),
        _step(_is_letter, "hyphen_word"),
        _step(_is_mark, "hyphen_word"),
        _step(_is_digit, "hyphen_num_word"),
        _try(_is, "hyphen_ascii_word_first", "-"),
        _compound(ASCIIHWORD),
    ),
    "hyphen_word_first": (
        _fail(_is_end),
        _step(_is_letter, "hyphen_word"),
        _step(_is_digit, "hyphen_digit_lookahead"),
        _fail(),
    ),
    "hyphen_word": (
        _compound(HWORD, _is_end),
        _step(_is_letter, "hyphen_word"),
        _step(_is_mark, "hyphen_word"),
        _step(_is_digit, "hyphen_num_word"),
        _try(_is, "hyphen_word_first", "-"),
        _compound(HWORD),
    ),
    "hyphen_num_word_first": (
        _fail(_is_end),
        _step(_is_letter, "hyphen_num_word"),
        _step(_is_digit, "hyphen_digit_lookahead"),
        _fail(),
    ),
    "hyphen_num_word": (
        _compound(NUMHWORD, _is_end),
        _step(_is_letter_or_digit, "hyphen_num_word"),
        _step(_is_mark, "hyphen_num_word"),
        _try(_is, "hyphen_num_word_first", "-"),
        _compound(NUMHWORD),
    ),
    # Digits after a hyphen join the word only if a letter follows them.
    "hyphen_digit_lookahead": (
        _fail(_is_end),
        _step(_is_digit, "hyphen_digit_lookahead"),
        _step(_is_letter, "hyphen_num_word"),
        _step(_is_mark, "hyphen_num_word"),
        _fail(),
    ),
    "hyphen_parts": (
        _Action(_is_end, "", RERUN, "base", "", None),
        _step(_is_ascii_letter, "hyphen_ascii_part"),
        _step(_is_letter, "hyphen_word_part"),
        _try(_is_digit, "hyphen_unsigned_int"),
        _step(_is_digit, "hyphen_num_part"),
        _try(_is, "hyphen_parts_hyphen", "-"),
        _Action(None, "", RERUN, "base", "", None),
    ),
    "hyphen_parts_hyphen": (
        _fail(_is_end),
        _token(_is_letter_or_digit, BLANK, "hyphen_parts", flags=CLEAR),
        _token(_is_mark, BLANK, "hyphen_parts", flags=CLEAR),
        _fail(),
    ),
    "hyphen_word_part": (
        _token(_is_end, HWORD_PART),
        _step(_is_letter, "hyphen_word_part"),
        _step(_is_mark, "hyphen_word_part"),
        _step(_is_digit, "hyphen_num_part"),
        _token(None, HWORD_PART, "hyphen_parts"),
    ),
    "hyphen_ascii_part": (
        _token(_is_end, HWORD_ASCIIPART),
        _step(_is_ascii_letter, "hyphen_ascii_part"),
        _step(_is_letter, "hyphen_word_part"),
        _step(_is_mark, "hyphen_word_part"),
        _step(_is_digit, "hyphen_num_part"),
        _token(None, HWORD_ASCIIPART, "hyphen_parts"),
    ),
    "hyphen_num_part": (
        _token(_is_end, HWORD_NUMPART),
        _step(_is_letter_or_digit, "hyphen_num_part"),
        _step(_is_mark, "hyphen_num_part"),
        _token(None, HWORD_NUMPART, "hyphen_parts"),
    ),
    "hyphen_unsigned_int": (
        _fail(_is_end),
        _step(_is_digit, None),
        _commit(_is_letter, "hyphen_num_part"),
        _commit(_is_mark, "hyphen_num_part"),
        _fail(),
    ),
}


class _Parser:
    """Read one token at a time from a text, starting at `start`."""

    def __init__(self, text: str, start: int = 0, *, want_host: bool = False) -> None:
        self.text = text
        self.cursor = _Cursor("base", start, 0)
        self.want_host = want_host
        self.token_start = start
        self.token_length = 0
        self.token_type = ""

    def advance(self) -> bool:
        """Read the next token; return False when the text is used up."""
        text = self.text
        if self.cursor.position >= len(text):
            return False
        self.token_start = self.cursor.position
        self.cursor.pushed_at = None
        while self.cursor.position <= len(text):
            cursor = self.cursor
            character = text[cursor.position] if cursor.position < len(text) else ""
            actions = STATES[cursor.state]
            index = 0
            if cursor.pushed_at is not None:
                # Back from a failed path: carry on with the alternative after it.
                index = cursor.pushed_at + 1
                cursor.pushed_at = None
            action = actions[index]
            while action.test is not None and not action.test(self, character, action.argument):
                index += 1
                action = actions[index]
            if action.special is not None:
                action.special(self)
            if action.flags & BINGO:
                self.token_length = cursor.token_length
                cursor.token_length = 0
                self.token_type = action.token_type
            if action.flags & POP:
                if cursor.previous is None:
                    return False
                cursor = self.cursor = cursor.previous
            elif action.flags & PUSH:
                cursor.pushed_at = index
                cursor = self.cursor = _Cursor(
                    cursor.state, cursor.position, cursor.token_length, None, cursor
                )
            elif action.flags & CLEAR:
                if cursor.previous is not None:
                    cursor.previous = cursor.previous.previous
            elif action.flags & CLEAR_ALL:
                cursor.previous = None
            elif action.flags & MERGE and cursor.previous is not None:
                saved = cursor.previous
                saved.position = cursor.position
                saved.token_length = cursor.token_length
                cursor = self.cursor = saved
            if action.next_state is not None:
                cursor.state = action.next_state
            if action.flags & BINGO:
                return True
            at_end = cursor.position >= len(text)
            if at_end and not action.flags & RERUN:
                return False
            if action.flags & (RERUN | POP):
                continue
            if not at_end:
                cursor.position += 1
                cursor.token_length += 1
        return False


def tokens(text: str) -> Iterator[Token]:
    """Yield every token of `text` in order, blanks included."""
    parser = _Parser(text)
    while parser.advance():
        start = parser.token_start
        yield Token(parser.token_type, text[start : start + parser.token_length])
