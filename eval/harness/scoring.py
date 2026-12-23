"""Score one attempt to answer a question, as `eval/questions/rubric.md` says.

Whether an answer is right depends on the model's final message alone. Why an
attempt failed is decided from its transcript. No model takes part in either.
"""

import json
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal, get_args

from eval.harness.questions import Answer, Question
from eval.harness.transcript import Transcript

# In the rubric's order: a failed attempt gets the first that applies.
Label = Literal[
    "malformed_tool_call",
    "answered_without_looking",
    "context_overflow",
    "step_limit",
    "gave_up",
    "wrong_source",
    "bad_arguments",
    "wrong_answer",
]
LABELS: tuple[Label, ...] = get_args(Label)
REPEATS = 3
FEWEST_CORRECT_REPEATS = 2

# Marks may stand before the word and between it and the colon: "**ANSWER:** 12".
ANSWER_LINE = re.compile(r"^[^\w\n]*answer[^\w\n]*:(.*)$", re.IGNORECASE | re.MULTILINE)
# Marks that may stand around an answer.
ANSWER_MARKS = " \t\r*_`\"'\N{LEFT DOUBLE QUOTATION MARK}\N{RIGHT DOUBLE QUOTATION MARK}"
APOSTROPHE_IN_WORD = re.compile(r"(?<=\w)['\N{RIGHT SINGLE QUOTATION MARK}](?=\w)")
# A hyphen after a word or a digit joins two things ("2010-2014"); it is not a minus.
NUMBER = re.compile(
    r"(?:(?<![\w)])[-\N{MINUS SIGN}])?"
    r"(?:(?:[0-9]{1,3}(?:,[0-9]{3})+(?![0-9])|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+)"
)
NUMBER_WORDS = {
    word: Decimal(number)
    for number, word in enumerate(
        (
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
        )
    )
}
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
MONTH_NAME = (
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?"
    r"|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
)
DAY_NUMBER = r"[0-9]{1,2}"
YEAR_NUMBER = r"[0-9]{4}(?![0-9])"
DATES = (
    re.compile(
        r"(?<![0-9])(?P<year>[0-9]{4})(?P<mark>[-/])(?P<month>[0-9]{1,2})(?P=mark)"
        rf"(?P<day>{DAY_NUMBER})(?![0-9])"
    ),
    re.compile(
        rf"\b(?P<name>{MONTH_NAME})\.? +(?P<day>{DAY_NUMBER})(?:st|nd|rd|th)?,? +"
        rf"(?P<year>{YEAR_NUMBER})",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?<![0-9])(?P<day>{DAY_NUMBER})(?:st|nd|rd|th)? +(?P<name>{MONTH_NAME})\.?,? +"
        rf"(?P<year>{YEAR_NUMBER})",
        re.IGNORECASE,
    ),
)
# How a line that gives no answer begins, in the form `plain_text` returns.
NO_ANSWER_OPENINGS = (
    "cannot",
    "cant",
    "could not",
    "couldnt",
    "i am unable",
    "i am not able",
    "i cannot",
    "i cant",
    "i could not",
    "i couldnt",
    "i do not",
    "i dont",
    "i was not able",
    "i was unable",
    "information not",
    "insufficient",
    "n a",
    "na",
    "no answer",
    "no data",
    "no information",
    "none",
    "not able",
    "not available",
    "not determined",
    "not enough",
    "not found",
    "not possible",
    "not provided",
    "not specified",
    "null",
    "unable",
    "unavailable",
    "undetermined",
    "unknown",
)
# How models write a call when they fail to make one.
CALL_MARKUP = re.compile(
    r"<\|?(?:tool_call|function_call)|<function\b|\[TOOL_CALLS\]|```tool_code", re.IGNORECASE
)
CALL_NAME_KEYS = frozenset({"name", "function", "tool"})
CALL_ARGUMENT_KEYS = frozenset({"arguments", "parameters", "args", "input"})


@dataclass(frozen=True)
class Score:
    """Whether an attempt was right, strictly and leniently, and why it failed if it did."""

    is_correct: bool
    is_correct_leniently: bool
    label: Label | None


def plain_text(text: str) -> str:
    """Reduce a text to what is compared: case, punctuation and a leading "the" are dropped.

    An apostrophe inside a word leaves one word: "Toronto's" does not contain an "s".
    """
    folded = unicodedata.normalize("NFKC", text).casefold().replace("&", " and ")
    joined = APOSTROPHE_IN_WORD.sub("", folded)
    return re.sub(r"[\W_]+", " ", joined).strip().removeprefix("the ")


def numbers_in(text: str) -> set[Decimal]:
    """Return the different numbers written in digits in a text."""
    return {
        Decimal(found.group().replace(",", "").replace("\N{MINUS SIGN}", "-"))
        for found in NUMBER.finditer(text)
    }


def dates_in(text: str) -> set[date]:
    """Return the different days a text names in a form that can mean only one day."""
    days: set[date] = set()
    for pattern in DATES:
        for found in pattern.finditer(text):
            parts = found.groupdict()
            month = parts.get("month") or MONTHS.index(parts["name"][:3].lower()) + 1
            try:
                days.add(date(int(parts["year"]), int(month), int(parts["day"])))
            except ValueError:
                continue
    return days


def given_answer(final_message: str) -> str | None:
    """Return what the last answer line of a message says, or None if it has no such line."""
    given = [line for line in ANSWER_LINE.findall(final_message) if plain_text(line)]
    return given[-1].strip(ANSWER_MARKS) if given else None


def _is_close(number: Decimal, answer: Answer) -> bool:
    return abs(number - Decimal(str(answer.value))) <= Decimal(str(answer.tolerance))


def is_accepted(answer: Answer, line: str) -> bool:
    """Say whether an answer line gives the reference answer."""
    written = plain_text(line)
    if written in {plain_text(form) for form in answer.forms}:
        return True
    match answer.type:
        case "text":
            return written == plain_text(str(answer.value))
        case "date":
            return dates_in(line) == {date.fromisoformat(str(answer.value))}
        case "integer" | "number":
            word = NUMBER_WORDS.get(written)
            numbers = numbers_in(line) if word is None else {word}
            return len(numbers) == 1 and _is_close(*numbers, answer)


def is_mentioned(answer: Answer, message: str) -> bool:
    """Say whether the reference answer stands anywhere in a message."""
    written = f" {plain_text(message)} "
    spellings = [*answer.forms, *([str(answer.value)] if answer.type == "text" else [])]
    if any(f" {plain_text(spelling)} " in written for spelling in spellings):
        return True
    match answer.type:
        case "text":
            return False
        case "date":
            return date.fromisoformat(str(answer.value)) in dates_in(message)
        case "integer" | "number":
            words = {NUMBER_WORDS[word] for word in written.split() if word in NUMBER_WORDS}
            return any(_is_close(number, answer) for number in numbers_in(message) | words)


def says_there_is_no_answer(line: str) -> bool:
    """Say whether an answer line only reports that no answer was found."""
    written = f"{plain_text(line)} "
    return any(written.startswith(f"{opening} ") for opening in NO_ANSWER_OPENINGS)


def _holds_a_call_as_json(text: str) -> bool:
    """Say whether a text contains a JSON object with a tool's name and its arguments."""
    decoder = json.JSONDecoder()
    for brace in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text, brace.start())
        except (ValueError, RecursionError):
            continue
        if CALL_NAME_KEYS & value.keys() and CALL_ARGUMENT_KEYS & value.keys():
            return True
    return False


def is_call_as_text(final_message: str, tools: Sequence[str]) -> bool:
    """Say whether a message contains a tool call written out instead of made.

    A line that starts like `search(` counts only in a message without an
    answer line; beside an answer it may just as well tell what was done.
    """
    if CALL_MARKUP.search(final_message) or _holds_a_call_as_json(final_message):
        return True
    if given_answer(final_message) is not None:
        return False
    return any(
        re.search(rf"^[^\w\n]*{re.escape(tool)} *\(", final_message, re.MULTILINE) for tool in tools
    )


def _reached_the_source(question: Question, transcript: Transcript, dataset_title: str) -> bool:
    """Say whether a successful call read the supporting table, or named the dataset."""
    successful = [call for call in transcript.calls if not call.is_error]
    if question.support.table is not None:
        tables = set(question.support.tables)
        return any(tables.intersection(call.tables_read) for call in successful)
    # A result may be JSON, in which a title's accents and quotation marks are escaped.
    names = {question.dataset, dataset_title, json.dumps(dataset_title)[1:-1]}
    return any(name in call.result for call in successful for name in names)


def failure_label(question: Question, transcript: Transcript, dataset_title: str) -> Label:
    """Return why an attempt whose answer is not right failed: the first label that applies."""
    calls = transcript.calls
    line = given_answer(transcript.final_message)
    gave_an_answer = line is not None and not says_there_is_no_answer(line)

    if (calls and calls[-1].is_malformed) or is_call_as_text(
        transcript.final_message, transcript.tools
    ):
        return "malformed_tool_call"
    if gave_an_answer and all(call.is_error for call in calls):
        return "answered_without_looking"
    if transcript.ran_out_of_room:
        return "context_overflow"
    if transcript.asked_past_limit:
        return "step_limit"
    if not gave_an_answer:
        return "gave_up"
    if not _reached_the_source(question, transcript, dataset_title):
        return "wrong_source"
    if calls[-1].is_error:
        return "bad_arguments"
    return "wrong_answer"


def score(question: Question, transcript: Transcript, dataset_title: str) -> Score:
    """Score one attempt. `dataset_title` is the title of the question's dataset."""
    line = given_answer(transcript.final_message)
    if line is not None and is_accepted(question.answer, line):
        return Score(is_correct=True, is_correct_leniently=True, label=None)
    return Score(
        is_correct=False,
        is_correct_leniently=is_mentioned(question.answer, transcript.final_message),
        label=failure_label(question, transcript, dataset_title),
    )


def is_answered(repeats: Sequence[Score]) -> bool:
    """Say whether a question counts as answered, given the scores of all its repeats."""
    if len(repeats) != REPEATS:
        raise ValueError(f"a question is judged on {REPEATS} repeats, not {len(repeats)}")
    return sum(repeat.is_correct for repeat in repeats) >= FEWEST_CORRECT_REPEATS
