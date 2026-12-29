"""Prepare the questions for a review, and take the decisions in.

Usage: python -m eval.harness.review packet --snapshot DIRECTORY --out FILE [--notes FILE]
       python -m eval.harness.review apply --decisions FILE --by person|model

`packet` writes one web page that needs no network. For each question it shows
the proposed answer, how the reference script came to it, and the rows it rests
on. It reads no results, so nothing in it tells how a model answered. The
reviewer decides in the page and saves a file.

`apply` reads that file, or one of the same form that a language model wrote. An
accepted question becomes `human_reviewed` or `model_reviewed`, and
`review.json` keeps what was decided about which exact question, and by whom. A
decision about a question that has changed since is refused, and so is a file
that holds an older decision than the record, or a model's about a question a
person has decided. Comments are printed and not kept, because the file with
the decisions is the reviewer's own.
"""

import argparse
import inspect
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC
from difflib import SequenceMatcher
from html import escape
from pathlib import Path
from typing import Any, Literal, get_args

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from ckan_reader_mcp.config import TORONTO
from ckan_reader_mcp.upstream.snapshot import RecordedTable, Snapshot
from eval.harness.questions import Question, Split, from_ranges, load_questions, write_questions
from eval.harness.review_record import (
    Reviewed,
    Reviewer,
    ReviewRecord,
    Verdict,
    content_sha256,
    load_record,
    provenance,
    record_file,
)
from eval.questions.references import REFERENCES
from eval.questions.references.reading import (
    NO_VALUE,
    Computed,
    Filtered,
    Found,
    Ordered,
    Picked,
    Row,
    Source,
    Step,
    Tallied,
    followed,
    rows_of,
)

TEMPLATE = Path(__file__).with_name("review_packet.html")
# The held-out questions come first: they are not run without a review.
ORDER: tuple[Split, ...] = ("held_out", "development", "reserve")
SPLIT_NAMES = {"held_out": "Held out", "development": "Development", "reserve": "Reserve"}
MOST_ROWS = 60
MOST_VALUES = 30
# Beside the columns an answer rests on, a table shows this many others, cut short.
OTHER_COLUMNS = 5
CUT_BESIDE, CUT_IN_FULL = 60, 400
# Up to this many rows are easier to read as lists of their cells.
FEW_ROWS = 3
# A calculation with more parts than this has them folded away.
FEW_PARTS = 10
MOST_PLACES = 6
AROUND_A_PASSAGE = 400
ALIKE = 0.8
SHORTEST_PART = 3
COMPARED_AS = {
    "integer": "a whole number. <b>1,234</b> and <b>1234</b> are the same, and words around the "
    "number do not matter",
    "number": "a number",
    "text": "text. Capitals, punctuation, extra spaces and a leading “the” do not matter, and "
    "“&amp;” counts as “and”",
    "date": "a day. <b>2024-03-05</b>, <b>2024/03/05</b>, <b>March 5, 2024</b> and <b>5 March "
    "2024</b> are the same; <b>03/05/2024</b> is not accepted, because it can mean two days",
}


class ReviewError(Exception):
    """The packet cannot be made, or the decisions cannot be taken in."""


class Decision(BaseModel):
    """What the reviewer decided about one question, named by its exact content."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    question_sha256: str
    decision: Verdict
    comment: str = ""
    # Missing in files that an earlier page saved; the time of the file counts then.
    decided_at: AwareDatetime | None = None


class Decisions(BaseModel):
    """The file the page saves."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    format: Literal[1]
    saved_at: AwareDatetime
    decisions: dict[str, Decision]


# The page. Everything that comes from the portal or a question goes through `escape`.


def shown(value: Any, limit: int | None = None) -> str:
    """Write a cell for the page, marking an empty one."""
    if value is None or value == "":
        return '<span class="empty">empty</span>'
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    if limit is not None and len(text) > limit:
        text = f"{text[:limit]}…"
    return escape(text)


def as_table(
    columns: Sequence[str], rows: Iterable[Sequence[str]], marked: Iterable[str] = ()
) -> str:
    """Write a table of cells that are HTML already, with the marked columns set apart."""
    marks = frozenset(marked)
    classes = ['class="key"' if column in marks else "" for column in columns]
    head = "".join(
        f"<th {kind}>{escape(column)}</th>" for column, kind in zip(columns, classes, strict=True)
    )
    body = "".join(
        "<tr>"
        + "".join(f"<td {kind}>{cell}</td>" for cell, kind in zip(row, classes, strict=True))
        + "</tr>"
        for row in rows
    )
    content = f"<thead><tr>{head}</tr></thead><tbody>{body}</tbody>"
    return f'<div class="wide"><table>{content}</table></div>'


def folded(summary: str, content: str) -> str:
    """Write content that is shown when the reader asks for it."""
    return f"<details><summary>{escape(summary)}</summary>{content}</details>"


def rows_table(rows: Sequence[Row], fields: Sequence[str]) -> str:
    """Write rows with the columns that matter and a few others, and all columns folded away."""
    if not rows:
        return ""
    keys = [name for name in fields if name != "_id"]
    others = [
        name
        for name in rows[0]
        if name != "_id" and name not in keys and any(row[name] not in (None, "") for row in rows)
    ]

    def table(beside: Sequence[str], cut: int) -> str:
        columns = ["_id", *keys, *beside]
        cells = (
            [shown(row[name], None if name in keys else cut) for name in columns] for row in rows
        )
        return as_table(columns, cells, keys)

    written = table(others[:OTHER_COLUMNS], CUT_BESIDE)
    if len(others) <= OTHER_COLUMNS:
        return written
    if len(rows) <= FEW_ROWS:
        names = ["Column", *(f"_id {row['_id']}" for row in rows)]
        cells = ([escape(name), *(shown(row[name]) for row in rows)] for name in [*keys, *others])
        everything = as_table(names, cells)
    else:
        everything = table(others, CUT_IN_FULL)
    return written + folded(f"All {len(keys) + len(others)} columns that hold a value", everything)


def values_like(rows: Sequence[Row], column: str, stated: Any) -> tuple[str, list[tuple[Any, int]]]:
    """Return the values of a column that a reader might also mean, and what they are."""
    counts = Counter(row[column] for row in rows)
    if len(counts) <= MOST_VALUES:
        return f"All values in {column}", counts.most_common()
    wanted = str(stated).casefold()
    is_a_code = any(character.isdigit() for character in wanted)

    def likeness(value: Any) -> float:
        text = str(value).casefold()
        if text == wanted:
            return 2
        shorter = min(text, wanted, key=len)
        is_part = shorter in wanted and shorter in text and len(shorter) >= SHORTEST_PART
        # In a code or a number, a shared part means nothing.
        if is_part and not is_a_code:
            return 1
        ratio = SequenceMatcher(None, wanted, text).ratio()
        return ratio if ratio >= ALIKE and not is_a_code else 0

    alike = [(value, count) for value, count in counts.items() if likeness(value)]
    alike.sort(key=lambda pair: (-likeness(pair[0]), -pair[1]))
    different = sum(value not in NO_VALUE for value in counts)
    sought = "Spellings of" if is_a_code else "Values like"
    return (
        f"{sought} “{stated}” in {column}, which has {different:,} different values",
        alike[:MOST_VALUES],
    )


def words_told(words: str, columns: Iterable[str]) -> str:
    """Write what a script says about a step, with the names of the columns set apart."""
    names = sorted((re.escape(escape(name)) for name in columns), key=len, reverse=True)
    if not names:
        return escape(words)
    return re.sub(rf"(?<!\w)({'|'.join(names)})(?!\w)", r"<b>\1</b>", escape(words))


def kept_told(
    words: str, step: Filtered | Picked, fields: Sequence[str], rows_shown: frozenset[int]
) -> str:
    """Say how many rows were kept, and show a single one that is not shown further down."""
    told = f"<p>Kept the rows {words}: {step.kept:,} of {step.among:,}.</p>"
    if step.only is None or step.only["_id"] in rows_shown:
        return told
    # A later step may start from another column of this row.
    columns = list(dict.fromkeys([*columns_of(step), *fields]))
    return f"{told}<p>This is the row:</p>{rows_table([step.only], columns)}"


def filtered_step(
    step: Filtered, rows: Sequence[Row], fields: Sequence[str], rows_shown: frozenset[int]
) -> str:
    """Tell which rows were kept, and what else the columns hold."""
    conditions = " and ".join(
        f"<b>{escape(name)}</b> is <b>{shown(value)}</b>" for name, value in step.conditions.items()
    )
    told = kept_told(f"where {conditions}", step, fields, rows_shown)
    for name, stated in step.conditions.items():
        what, values = values_like(rows, name, stated)
        if [value for value, _ in values] == [stated]:
            told += f"<p>{escape(what)}: only this one.</p>"
            continue
        cells = ([shown(value), f"{count:,}"] for value, count in values)
        told += folded(what, as_table([name, "Rows in the whole table"], cells))
    return told


def ordered_step(step: Ordered, fields: Sequence[str], types: Mapping[str, str]) -> str:
    """Tell which row came first, and show the ones behind it."""
    which = "highest" if step.highest_first else "lowest"
    told = (
        f"<p>Put {step.with_value:,} rows in order of <b>{escape(step.column)}</b> "
        f"(stored as {escape(types.get(step.column, 'unknown'))}), {which} first. "
        "The first row counts; the rows behind it show that there is no tie.</p>"
    )
    if step.without_value:
        told += f"<p>{step.without_value:,} rows without a value were left out.</p>"
    columns = list(dict.fromkeys(["_id", step.column, *fields]))
    cells = ([shown(row[name]) for name in columns] for row in step.first)
    return told + as_table(columns, cells, [step.column])


def tallied_step(step: Tallied) -> str:
    """Tell which value came up most often, and show the ones behind it."""
    told = (
        f"<p>Counted the rows for each of the {step.values:,} values of "
        f"<b>{escape(step.column)}</b>. The most frequent one counts.</p>"
    )
    if step.without_value:
        told += f"<p>{step.without_value:,} rows without a value were left out.</p>"
    cells = ([shown(value), f"{count:,}"] for value, count in step.first)
    return told + as_table([step.column, "Rows"], cells)


def computed_step(step: Computed) -> str:
    """Tell what was computed, from which amounts, and what came out."""
    cells = ([shown(name), shown(amount)] for name, amount in step.parts[:MOST_ROWS])
    words = words_told(step.words, step.columns)
    told = f"<p>{words}. The result is <b>{shown(step.result)}</b>.</p>"
    parts = as_table(["What", "Amount"], cells)
    if len(step.parts) <= FEW_PARTS:
        return told + parts
    cut = f"The first {MOST_ROWS} of the" if len(step.parts) > MOST_ROWS else "The"
    return told + folded(f"{cut} {len(step.parts):,} amounts", parts)


def rounding_told(steps: Sequence[Step], answer: float | str) -> str:
    """Say so if the answer is a computed result that was rounded."""
    results = [step.result for step in steps if isinstance(step, Computed)]
    if isinstance(answer, str) or not results or answer in results:
        return ""
    for places in range(MOST_PLACES + 1):
        if round(results[-1], places) == answer:
            to = (
                f"{places} decimal place{'' if places == 1 else 's'}"
                if places
                else "a whole number"
            )
            return f"<p>The answer is this result, rounded to {to}.</p>"
    return ""


def passage(text: str, start: int, end: int) -> str:
    """Write part of a text with a passage marked."""
    before, after = max(0, start - AROUND_A_PASSAGE), min(len(text), end + AROUND_A_PASSAGE)
    return (
        f"<blockquote>{'…' if before else ''}{escape(text[before:start])}"
        f"<mark>{escape(text[start:end])}</mark>"
        f"{escape(text[end:after])}{'…' if after < len(text) else ''}</blockquote>"
    )


def step_told(
    step: Step,
    rows: Sequence[Row],
    fields: Sequence[str],
    types: Mapping[str, str],
    rows_shown: frozenset[int] = frozenset(),
) -> str:
    """Write one step of a reference script in words."""
    match step:
        case Filtered():
            return filtered_step(step, rows, fields, rows_shown)
        case Picked():
            return kept_told(words_told(step.words, step.columns), step, fields, rows_shown)
        case Ordered():
            return ordered_step(step, fields, types)
        case Tallied():
            return tallied_step(step)
        case Computed():
            return computed_step(step)
        case Found():
            return "<p>Read this in the description:</p>" + passage(step.text, step.start, step.end)


def columns_of(step: Step) -> tuple[str, ...]:
    """Return the columns a step looked at."""
    match step:
        case Filtered():
            return tuple(step.conditions)
        case Picked() | Computed():
            return step.columns
        case Ordered() | Tallied():
            return (step.column,)
        case Found():
            return ()


def accepted_told(question: Question) -> str:
    """Say how an answer is compared, and which other ways of writing it count."""
    answer = question.answer
    told = f"<p>Compared as {COMPARED_AS[answer.type]}."
    if answer.type == "number" and answer.tolerance:
        low, high = float(answer.value) - answer.tolerance, float(answer.value) + answer.tolerance
        told += f" Anything from {low:.10g} to {high:.10g} is accepted."
    elif answer.type == "number":
        told += " It must be exactly this one."
    told += "</p>"
    if answer.forms:
        forms = "".join(f"<li>{escape(form)}</li>" for form in answer.forms)
        told += f"<p>Also accepted:</p><ul>{forms}</ul>"
    return told


def supporting_rows(question: Question, rows: Sequence[Row]) -> list[Row]:
    """Return the rows the answer rests on."""
    wanted = frozenset(from_ranges(question.support.rows))
    return [row for row in rows if row["_id"] in wanted]


def record_told(question: Question, dataset: Mapping[str, Any], steps: Sequence[Step]) -> str:
    """Show the fields of the dataset's record that the answer rests on."""
    read = [step.text for step in steps if isinstance(step, Found)]
    cells = (
        [
            escape(name),
            "the text of the passage marked above"
            if dataset[name] in read
            else shown(dataset[name]),
        ]
        for name in question.support.fields
    )
    return as_table(["Field of the dataset's record", "Value"], cells)


def rows_told(supporting: Sequence[Row], among: int, columns: Sequence[str]) -> str:
    """Show the rows that the answer rests on."""
    told = f"<p>{len(supporting):,} of the table's {among:,} rows"
    if len(supporting) > MOST_ROWS:
        told += f"; the first {MOST_ROWS} are shown"
    return f"{told}.</p>{rows_table(supporting[:MOST_ROWS], columns)}"


def columns_told(table: RecordedTable, columns: Sequence[str]) -> str:
    """Show what the portal says about the columns that matter."""
    described = {field["id"]: field for field in table.fields}
    cells = (
        [
            escape(name),
            escape(described[name]["type"]),
            shown(described[name].get("info", {}).get("notes")),
        ]
        for name in columns
        if name != "_id"
    )
    return as_table(["Column", "Stored as", "The portal's note on it"], cells)


def tables_told(question: Question, dataset: Mapping[str, Any], snapshot: Snapshot) -> str:
    """List the dataset's tables, say which one the answer comes from, and name what is missing."""
    lines, missing = [], []
    for resource in dataset["resources"]:
        name = escape(resource["name"])
        if resource["id"] not in snapshot.manifest.tables:
            # The portal offers each table again as files in several formats.
            if not resource.get("is_datastore_cache_file"):
                missing.append(f"{name} ({escape(resource['format'])})")
            continue
        size = snapshot.manifest.tables[resource["id"]].rows
        use = ""
        if resource["id"] == question.support.table:
            use = " <b>(the answer comes from this one)</b>"
        elif resource["id"] in question.support.same_answer_in:
            use = " (gives the same answer)"
        lines.append(f"<li>{name}, {size:,} rows{use}</li>")
    told = f"<ul>{''.join(lines)}</ul>"
    if missing:
        told += f"<p>Also on the portal, but not in the recorded copy: {'; '.join(missing)}.</p>"
    return told


def question_section(
    question: Question, dataset: Mapping[str, Any], snapshot: Snapshot, note: str
) -> str:
    """Write everything a reviewer needs to judge one question."""
    support = question.support
    table: RecordedTable | None = None
    if support.table is not None:
        table = snapshot.table(support.table)
        if table is None:
            raise ReviewError(f"{question.id}: its table is not in the snapshot")
    rows = [] if table is None else rows_of(table)
    types = {} if table is None else {field["id"]: field["type"] for field in table.fields}
    script = REFERENCES[question.id]
    answer, steps = followed(script, Source(dict(dataset), rows))
    if answer.value != question.answer.value:
        raise ReviewError(f"{question.id}: the script gives {answer.value!r}, not the answer")
    used = [column for step in steps for column in columns_of(step)]
    columns = list(dict.fromkeys([*support.fields, *used]))
    supporting = supporting_rows(question, rows)
    rows_shown = frozenset(row["_id"] for row in supporting[:MOST_ROWS])
    told = "".join(
        f"<li>{step_told(step, rows, columns, types, rows_shown)}</li>" for step in steps
    )
    if table is None:
        rests_on = record_told(question, dataset, steps)
    else:
        rests_on = rows_told(supporting, len(rows), columns) + columns_told(table, columns)
    how = f"<ol>{told}</ol>" if told else "<p>The script below reads the answer directly.</p>"
    how += rounding_told(steps, answer.value)
    page = TORONTO.page_of(question.dataset)
    look = f'<p class="note"><b>Look at this closely.</b> {escape(note)}</p>' if note else ""
    category = question.category.replace("_", " ")
    return f"""
<section class="question" id="{question.id}" data-sha="{content_sha256(question)}" \
data-split="{question.split}" data-provenance="{question.provenance}">
<p class="where"><span>{question.id}</span> <span>{SPLIT_NAMES[question.split]}</span> \
<span>{category}</span></p>
<h2>{escape(question.question)}</h2>
<div class="answer"><p class="label">Proposed answer</p>
<p class="value">{shown(question.answer.value)}</p>{accepted_told(question)}</div>
{look}
<h3>How it was worked out</h3>
{how}
<details><summary>The script</summary><pre>{escape(inspect.getsource(script))}</pre></details>
<h3>What it rests on</h3>
{rests_on}
<h3>The dataset</h3>
<p><b>{escape(dataset["title"])}</b> (<a href="{escape(page)}" target="_blank" \
rel="noopener noreferrer">page on the portal</a>, which may have changed since)</p>
{tables_told(question, dataset, snapshot)}
<details><summary>Its description</summary>
<blockquote>{shown(dataset["notes"])}</blockquote></details>
</section>"""


def build_packet(
    questions: Sequence[Question], snapshot: Snapshot, notes: Mapping[str, str]
) -> str:
    """Return the page."""
    if unknown := set(notes) - {question.id for question in questions}:
        raise ReviewError(f"notes on questions that are not in the packet: {sorted(unknown)}")
    datasets = {dataset["name"]: dataset for dataset in snapshot.datasets}
    sections = "".join(
        question_section(question, datasets[question.dataset], snapshot, notes.get(question.id, ""))
        for question in questions
    )
    page = TEMPLATE.read_text(encoding="utf-8")
    recorded = snapshot.manifest.recorded_to
    values = {
        "RECORDED": f"{recorded.day} {recorded:%B %Y}",
        "ATTRIBUTION": escape(snapshot.manifest.licence.attribution),
        "QUESTIONS": sections,
    }
    for name, value in values.items():
        marker = f"<!-- {name} -->"
        if page.count(marker) != 1:
            raise ReviewError(f"the template must hold {marker} once")
        page = page.replace(marker, value)
    return page


def superseded(new: Reviewed, kept: Reviewed | None) -> bool:
    """Tell whether the record holds a later decision, or another one of the same moment."""
    if kept is None or new == kept:
        return False
    return new.decided_at <= kept.decided_at


def take_in(decisions: Decisions, by: Reviewer) -> list[str]:
    """Mark the accepted questions, keep the record, and return what is left to do."""
    record = dict(load_record().questions)
    splits = {split: load_questions(split) for split in ORDER}
    known = {question.id: question for split in ORDER for question in splits[split]}
    if unknown := set(decisions.decisions) - set(known):
        raise ReviewError(f"no such question: {', '.join(sorted(unknown))}")
    changed = [
        name
        for name, decision in decisions.decisions.items()
        if decision.question_sha256 != content_sha256(known[name])
    ]
    if changed:
        raise ReviewError(f"changed since they were reviewed: {', '.join(sorted(changed))}")
    if silent := [
        name
        for name, decision in decisions.decisions.items()
        if decision.decision in ("change", "remove") and not decision.comment.strip()
    ]:
        raise ReviewError(f"no reason given: {', '.join(sorted(silent))}")
    new = {
        name: Reviewed(
            question_sha256=decision.question_sha256,
            decision=decision.decision,
            decided_at=(decision.decided_at or decisions.saved_at).astimezone(UTC),
            by=by,
        )
        for name, decision in decisions.decisions.items()
    }
    if by == "model" and (
        decided := [name for name in new if name in record and record[name].by == "person"]
    ):
        raise ReviewError(f"a person has decided: {', '.join(sorted(decided))}")
    if late := [name for name in new if superseded(new[name], record.get(name))]:
        raise ReviewError(
            f"decided again after this file: {', '.join(sorted(late))}. Take in the newest file; "
            "nothing was changed"
        )
    record |= new
    for split, questions in splits.items():
        updated = [
            question.model_copy(update={"provenance": provenance(question, record)})
            for question in questions
        ]
        if updated != questions:
            write_questions(split, updated)
    ordered = {name: record[name] for name in known if name in record}
    content = ReviewRecord(questions=ordered).model_dump_json(indent=1)
    record_file().write_bytes(f"{content}\n".encode())
    return [
        f"{name}: {decision.decision}: {decision.comment.strip()}"
        for name, decision in decisions.decisions.items()
        if decision.comment.strip()
    ]


def standing() -> list[str]:
    """Return how far the review is, by set of questions."""
    lines = []
    for split in ORDER:
        questions = [question for question in load_questions(split) if question.removed is None]
        waiting = [
            question.id for question in questions if question.provenance == "machine_proposed"
        ]
        by_model = sum(question.provenance == "model_reviewed" for question in questions)
        line = f"{split}: {len(questions) - len(waiting)} of {len(questions)} accepted"
        line += f", {by_model} of them by a language model" if by_model else ""
        lines.append(f"{line}; not accepted: {', '.join(waiting)}" if waiting else line)
    return lines


def build_parser() -> argparse.ArgumentParser:
    """Describe the command line."""
    parser = argparse.ArgumentParser(
        prog="python -m eval.harness.review",
        description="Prepare the questions for a review, and take the decisions in.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    packet = commands.add_parser("packet", help="write the page to review the questions in")
    packet.add_argument("--snapshot", type=Path, required=True, help="the recorded portal")
    packet.add_argument("--out", type=Path, required=True, help="the page to write")
    packet.add_argument("--notes", type=Path, help="a JSON object of remarks by question")
    packet.add_argument("--split", choices=ORDER, action="append", help="only this split")
    apply = commands.add_parser("apply", help="take in the file the page saved")
    apply.add_argument("--decisions", type=Path, required=True, help="the file the page saved")
    apply.add_argument("--by", choices=get_args(Reviewer), required=True, help="who decided")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Write the packet or take the decisions in."""
    arguments = build_parser().parse_args(argv)
    try:
        if arguments.command == "packet":
            notes = {}
            if arguments.notes is not None:
                notes = json.loads(arguments.notes.read_text(encoding="utf-8"))
            splits = [split for split in ORDER if split in (arguments.split or ORDER)]
            questions = [question for split in splits for question in load_questions(split)]
            kept = [question for question in questions if question.removed is None]
            withdrawn = {question.id for question in questions if question.removed is not None}
            notes = {name: note for name, note in notes.items() if name not in withdrawn}
            page = build_packet(kept, Snapshot(arguments.snapshot), notes)
            arguments.out.parent.mkdir(parents=True, exist_ok=True)
            arguments.out.write_bytes(page.encode())
            print(f"{len(kept)} questions written to {arguments.out}")
            return 0
        decisions = Decisions.model_validate_json(arguments.decisions.read_bytes())
        for line in take_in(decisions, arguments.by):
            print(line)
    except (ReviewError, ValidationError) as error:
        print(f"review: {error}", file=sys.stderr)
        return 1
    counts = Counter(decision.decision for decision in decisions.decisions.values())
    print(", ".join(f"{name} {counts[name]}" for name in get_args(Verdict)))
    print("\n".join(standing()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
