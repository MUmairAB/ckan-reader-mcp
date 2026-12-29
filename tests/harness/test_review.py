"""The review page shows what a reviewer needs, and only a person's decision marks a question."""

import json
import re
from html import escape, unescape
from pathlib import Path
from typing import Any

import pytest

from eval.harness import questions as question_files
from eval.harness import review
from eval.harness.questions import (
    SPLITS,
    Answer,
    Question,
    Support,
    from_ranges,
    load_questions,
    write_questions,
)
from eval.harness.review import (
    ORDER,
    ReviewError,
    accepted_told,
    build_packet,
    main,
    passage,
    provenance,
    question_section,
    rounding_told,
    rows_table,
    shown,
    step_told,
    tables_told,
    values_like,
    words_told,
)
from eval.harness.review_record import content_sha256, load_record
from eval.questions.references.reading import (
    Computed,
    Filtered,
    Found,
    Ordered,
    Picked,
    Reference,
    Source,
    Step,
    Tallied,
    average,
    different,
    followed,
    highest,
    lowest,
    most_frequent,
    number_in,
    percentage,
    picked,
    said_in,
    total,
    where,
)
from tests.support.recorded_answers import SNAPSHOT_DIRECTORY, toronto_snapshot

QUESTIONS = [question for split in ORDER for question in load_questions(split)]
SOURCE = Source({}, [{"_id": n, "size": size} for n, size in enumerate([4, 9, 7, 4, "None"], 1)])


def question(identifier: str) -> Question:
    (found,) = [question for question in QUESTIONS if question.id == identifier]
    return found


def dataset_of(asked: Question) -> dict[str, Any]:
    (found,) = [each for each in toronto_snapshot().datasets if each["name"] == asked.dataset]
    return found


def text_of(page: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", page)).split())


@pytest.fixture(scope="module")
def packet() -> str:
    return build_packet(QUESTIONS, toronto_snapshot(), {})


@pytest.fixture
def copied_questions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Question files that a test may change, none of them reviewed or withdrawn."""
    proposed = {
        split: [
            question.model_copy(update={"provenance": "machine_proposed", "removed": None})
            for question in load_questions(split)
        ]
        for split in SPLITS
    }
    monkeypatch.setattr(question_files, "QUESTIONS_DIRECTORY", tmp_path)
    for split, questions in proposed.items():
        write_questions(split, questions)
    return tmp_path


def apply(
    directory: Path,
    decisions: dict[str, dict[str, str]],
    saved_at: str = "2027-01-02T23:30:00-04:00",
    by: str = "person",
) -> int:
    path = directory / "decisions.json"
    for name, decision in decisions.items():
        if "question_sha256" not in decision:
            decision["question_sha256"] = content_sha256(question(name))
    file = {"format": 1, "saved_at": saved_at, "decisions": decisions}
    path.write_text(json.dumps(file), encoding="utf-8")
    return main(["apply", "--decisions", str(path), "--by", by])


def status(identifier: str) -> str:
    found = {question.id: question for split in SPLITS for question in load_questions(split)}
    return found[identifier].provenance


# The page


def test_the_page_has_every_question_with_its_answer(packet: str) -> None:
    sections = packet.split('<section class="question"')[1:]

    assert [re.findall(r' id="([^"]+)"', section)[0] for section in sections] == [
        question.id for question in QUESTIONS
    ]
    for asked, section in zip(QUESTIONS, sections, strict=True):
        text = text_of("<" + section)
        assert " ".join(asked.question.split()) in text
        assert f"Proposed answer {asked.answer.value}" in text
        assert all(form in text for form in asked.answer.forms)
        assert content_sha256(asked) in section


def test_the_held_out_questions_come_first(packet: str) -> None:
    splits = re.findall(r'data-split="([^"]+)"', packet)

    assert list(dict.fromkeys(splits)) == ["held_out", "development", "reserve"]


def test_the_page_loads_nothing(packet: str) -> None:
    assert "default-src 'none'" in packet
    assert not re.search(r"<(link|img|iframe|object|embed|base)\b|\bsrc=", packet)
    assert "@import" not in packet
    assert "url(" not in packet


def test_the_page_tells_how_an_extreme_was_found() -> None:
    page = text_of(build_packet([question("dev-08")], toronto_snapshot(), {}))

    assert "Kept the rows where TYPE is Bottle Filling Station : 167 of 802." in page
    assert "in order of PostedDate (stored as timestamp), lowest first" in page
    assert page.index("Cherry Beach Sports Fields 790") < page.index("Rennie Park")


def told(step: Step, rows_shown: frozenset[int] = frozenset()) -> str:
    return text_of(step_told(step, SOURCE.rows, ["size"], {"size": "text"}, rows_shown))


def test_a_single_row_is_shown_unless_it_stands_further_down() -> None:
    row = SOURCE.rows[1]
    by_value = Filtered({"size": 9}, 1, 5, row)
    by_words = Picked("whose size is odd & large", ("size",), 1, 5, row)

    assert "size is 9 : 1 of 5. This is the row: _id size 2 9" in told(by_value)
    assert told(by_words) == (
        "Kept the rows whose size is odd & large: 1 of 5. This is the row: _id size 2 9"
    )
    assert "whose <b>size</b> is odd &amp; large" in step_told(by_words, SOURCE.rows, [], {})
    assert "This is the row" not in told(by_value, frozenset({2})) + told(by_words, frozenset({2}))


def test_a_row_that_leads_to_the_next_step_shows_how() -> None:
    row = {"_id": 2, "size": 9, **dict.fromkeys("abcdef", "v"), "next": "x"}

    written = step_told(Filtered({"size": 9}, 1, 5, row), SOURCE.rows, ["next"], {})

    assert '<th class="key">size</th><th class="key">next</th>' in written.split("<details>")[0]


@pytest.mark.parametrize(
    ("words", "columns", "written"),
    [
        ("whose size mentions sizes", ("size",), "whose <b>size</b> mentions sizes"),
        ("by A & B over A", ("A", "A & B"), "by <b>A &amp; B</b> over <b>A</b>"),
        ("where 1 < 2", (), "where 1 &lt; 2"),
    ],
)
def test_the_columns_a_step_names_are_set_apart(
    words: str, columns: tuple[str, ...], written: str
) -> None:
    assert words_told(words, columns) == written


def test_a_calculation_is_shown_with_its_parts() -> None:
    many = tuple((f"_id {n}", n) for n in range(61))

    assert told(
        Computed("Added up size over 2 rows", ("size",), (("_id 1", 4), ("_id 2", 9)), 13)
    ) == ("Added up size over 2 rows. The result is 13 . What Amount _id 1 4 _id 2 9")
    few, folded, cut = (
        step_told(Computed("Added", (), many[:count], 1), SOURCE.rows, [], {})
        for count in (10, 11, 61)
    )
    assert "<details>" not in few
    assert "<details><summary>The 11 amounts</summary>" in folded
    assert "<summary>The first 60 of the 61 amounts</summary>" in cut
    assert "_id 59" in cut
    assert "_id 60" not in cut


@pytest.mark.parametrize(
    ("result", "answer", "told"),
    [
        (12.3456, 12.35, "The answer is this result, rounded to 2 decimal places."),
        (12.3456, 12.3, "The answer is this result, rounded to 1 decimal place."),
        (12.3456, 12, "The answer is this result, rounded to a whole number."),
        (12.5, 12.5, ""),
        (12.5, 99, ""),
        (12.5, "12.5", ""),
    ],
)
def test_the_page_says_when_a_result_was_rounded(
    result: float, answer: float | str, told: str
) -> None:
    steps = [Filtered({"size": 4}, 2, 5), Computed("Divided", (), (), result)]

    assert text_of(rounding_told(steps, answer)) == told
    assert rounding_told(steps[:1], answer) == ""


def test_every_column_a_step_used_is_marked_and_explained() -> None:
    page = rests_on(build_packet([question("dev-09")], toronto_snapshot(), {}))

    assert '<th class="key">Comments</th><th class="key">LOCATION</th>' in page
    assert "Comments text Open field for comments on this asset" in text_of(page)
    assert "Fountain leaking" in page


def test_a_description_is_not_written_twice() -> None:
    page = build_packet([question("dev-16")], toronto_snapshot(), {})

    assert "notes the text of the passage marked above" in text_of(rests_on(page))


def test_the_steps_say_which_end_counts_and_what_was_left_out() -> None:
    rows = tuple(SOURCE.rows[:2])

    top = told(Ordered("size", True, rows, 4, 1))
    bottom = told(Ordered("size", False, rows, 4, 0))
    some, all_of_them = (
        told(Tallied("size", ((4, 2),), 3, 1)),
        told(Tallied("size", ((4, 2),), 3, 0)),
    )

    assert "(stored as text), highest first" in top
    assert "lowest first" in bottom
    assert "1 rows without a value were left out." in top
    assert "1 rows without a value were left out." in some
    assert "left out" not in bottom + all_of_them
    assert told(Filtered({"size": 4}, 2, 5)).endswith(
        "All values in size size Rows in the whole table 4 2 9 1 7 1 None 1"
    )


def test_the_page_marks_the_passage_an_answer_was_read_in() -> None:
    page = build_packet([question("dev-16")], toronto_snapshot(), {})

    assert "<mark>School Locations</mark>" in page


def rests_on(page: str) -> str:
    return page.split("<h3>What it rests on</h3>")[1].split("<h3>")[0]


def first_table(page: str) -> str:
    return rests_on(page).split("</table>")[0]


def test_only_the_rows_an_answer_rests_on_are_shown() -> None:
    asked = question("dev-14")
    part = first_table(build_packet([asked], toronto_snapshot(), {}))

    shown_rows = [int(row) for row in re.findall(r"<tr><td >(\d+)</td>", part)]
    assert shown_rows == list(from_ranges(asked.support.rows))
    assert text_of(part).startswith("14 of the table's 405 rows. _id ASSETTYPE STATUS")
    assert part.count('<td class="key">Info Pillar</td>') == 14


@pytest.mark.parametrize(("most", "told"), [(14, "rows."), (13, "rows; the first 13 are shown.")])
def test_a_list_of_rows_that_is_cut_says_so(
    monkeypatch: pytest.MonkeyPatch, most: int, told: str
) -> None:
    monkeypatch.setattr(review, "MOST_ROWS", most)

    part = first_table(build_packet([question("dev-14")], toronto_snapshot(), {}))

    assert f"14 of the table's 405 {told}" in text_of(part)
    assert part.count("<tr><td") == most


def test_the_tables_of_the_dataset_are_told_apart() -> None:
    licences, meetings = (
        text_of(tables_told(asked, dataset_of(asked), toronto_snapshot()))
        for asked in (question("dev-04"), question("dev-03"))
    )

    assert licences.count("(the answer comes from this one)") == 1
    assert licences.count("(gives the same answer)") == 1
    assert meetings.count(" rows") == 2
    assert meetings.count("(the answer comes from this one)") == 1
    # The portal's copies of the tables in other formats are not worth a word.
    assert meetings.endswith(
        "but not in the recorded copy: committee-meeting-statistics-readme (XLS)."
    )
    assert "Also on the portal" not in licences
    assert "data-2010-2014, 551 rows (the answer comes from this one)" in meetings


def test_a_fact_from_the_record_is_shown_with_its_field() -> None:
    page = build_packet([question("dev-10")], toronto_snapshot(), {})

    assert "owner_unit Analytics & Innovation" in text_of(rests_on(page))
    assert "The script below reads the answer directly." in page


@pytest.mark.parametrize(
    ("answer", "told"),
    [
        (Answer(type="integer", value=3), "Compared as a whole number."),
        (Answer(type="number", value=2.5), "Compared as a number. It must be exactly this one."),
        (
            Answer(type="number", value=2.5, tolerance=0.05),
            "Compared as a number. Anything from 2.45 to 2.55 is accepted.",
        ),
        (Answer(type="text", value="Dr"), "Compared as text. Capitals, punctuation,"),
        (Answer(type="date", value="2024-03-05"), "Compared as a day. 2024-03-05"),
    ],
)
def test_the_page_says_how_an_answer_is_compared(answer: Answer, told: str) -> None:
    asked = question("dev-01").model_copy(update={"answer": answer})

    assert text_of(accepted_told(asked)).startswith(told)
    assert "Also accepted" not in accepted_told(asked)


def test_other_accepted_spellings_stand_apart() -> None:
    answer = Answer(type="text", value="1 Main St", forms=("1 Main Street, Toronto", "1 Main"))
    asked = question("dev-01").model_copy(update={"answer": answer})

    assert accepted_told(asked).endswith("<ul><li>1 Main Street, Toronto</li><li>1 Main</li></ul>")


def test_a_passage_shows_where_it_was_cut() -> None:
    long = "a" * 401 + "HERE" + "b" * 401

    assert text_of(passage("x HERE y", 2, 6)) == "x HERE y"
    assert text_of(passage(long, 401, 405)) == f"…{'a' * 400} HERE {'b' * 400}…"


def test_a_template_without_a_place_for_the_questions_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    template = tmp_path / "template.html"
    template.write_text("<!-- RECORDED --><!-- ATTRIBUTION -->", encoding="utf-8")
    monkeypatch.setattr(review, "TEMPLATE", template)

    with pytest.raises(ReviewError, match="QUESTIONS"):
        build_packet([question("dev-01")], toronto_snapshot(), {})


def test_a_withdrawn_question_is_not_asked_about(copied_questions: Path) -> None:
    first, *others = load_questions("development")
    write_questions("development", [first.model_copy(update={"removed": "Two answers."}), *others])
    out = copied_questions / "packet.html"

    main(["packet", "--snapshot", str(SNAPSHOT_DIRECTORY), "--out", str(out)])

    page = out.read_text(encoding="utf-8")
    assert 'id="dev-01"' not in page
    assert page.count('<section class="question"') == 71


def test_a_remark_on_a_withdrawn_question_is_left_out(
    copied_questions: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first, *others = load_questions("development")
    write_questions("development", [first.model_copy(update={"removed": "Two answers."}), *others])
    notes, out = copied_questions / "notes.json", copied_questions / "packet.html"
    asked = ["packet", "--snapshot", str(SNAPSHOT_DIRECTORY), "--split", "development"]
    asked += ["--notes", str(notes), "--out", str(out)]

    notes.write_text('{"dev-01": "Is this right?", "dev-02": "And this?"}', encoding="utf-8")
    assert main(asked) == 0
    page = out.read_text(encoding="utf-8")
    assert ("Is this right?" in page, "And this?" in page) == (False, True)

    notes.write_text('{"dev-99": "Is this right?"}', encoding="utf-8")
    assert main(asked) == 1
    assert "dev-99" in capsys.readouterr().err


def test_a_remark_stands_with_its_question() -> None:
    asked = [question("dev-01"), question("dev-02")]
    page = build_packet(asked, toronto_snapshot(), {"dev-02": "Is <this> right?"})

    first, second = page.split('<section class="question"')[1:]
    assert "Look at this closely" not in first
    assert "Is &lt;this&gt; right?" in second


def test_a_remark_on_a_question_that_is_not_there_is_refused() -> None:
    with pytest.raises(ReviewError, match="dev-99"):
        build_packet([question("dev-01")], toronto_snapshot(), {"dev-99": "?"})


def test_an_answer_that_does_not_recompute_stops_the_page() -> None:
    asked = question("dev-01")
    wrong = asked.model_copy(update={"answer": asked.answer.model_copy(update={"value": 17})})

    with pytest.raises(ReviewError, match="dev-01: the script gives 16"):
        build_packet([wrong], toronto_snapshot(), {})


def test_a_question_about_a_table_that_was_not_recorded_stops_the_page() -> None:
    asked = question("dev-01")
    support = asked.support.model_copy(update={"table": "no-such-table"})

    with pytest.raises(ReviewError, match="dev-01: its table is not in the snapshot"):
        build_packet([asked.model_copy(update={"support": support})], toronto_snapshot(), {})


def test_text_from_the_portal_cannot_become_part_of_the_page() -> None:
    hostile = '<script>alert("x")</script>'

    for written in (
        shown(hostile),
        rows_table([{"_id": 1, hostile: hostile}], [hostile]),
        passage(f"before {hostile} after", 7, 7 + len(hostile)),
    ):
        assert "<script" not in written
        assert "&lt;script&gt;" in written


def test_neither_can_text_from_a_question_its_dataset_or_a_remark() -> None:
    hostile = '<img src="x" onerror="alert(1)">'
    asked = question("dev-01").model_copy(update={"question": hostile})
    dataset = dataset_of(asked)
    renamed = [resource | {"name": hostile} for resource in dataset["resources"]]
    dataset = dataset | {"title": hostile, "notes": hostile, "resources": renamed}

    written = question_section(asked, dataset, toronto_snapshot(), hostile)

    assert "<img" not in written
    places = (
        "<h2>{}</h2>",
        "closely.</b> {}</p>",
        "<p><b>{}</b> (<a",
        "<li>{}, ",
        "<blockquote>{}</blockquote>",
    )
    for place in places:
        assert place.format(escape(hostile)) in written


def test_an_empty_cell_is_not_shown_as_a_word() -> None:
    assert text_of(shown(None)) == "empty"
    assert "class=" in shown("")
    assert shown("None") == "None"
    assert shown(0) == "0"


def test_long_cells_are_cut_only_in_columns_that_do_not_matter() -> None:
    row = {"_id": 1, "key": "k" * 500, "other": "o" * 500}

    written = rows_table([row], ["key"])

    assert "k" * 500 in written
    assert f"{'o' * 60}…" in written
    assert "o" * 61 not in written


@pytest.mark.parametrize(("count", "head"), [(2, "Column _id 1 _id 2"), (4, "_id key a b c")])
def test_a_wide_table_has_its_other_columns_folded_away(count: int, head: str) -> None:
    names = ["empty", *"abcdefg"]
    rows = [
        {"_id": n, "key": "k", **dict.fromkeys(names, "v"), "empty": None}
        for n in range(1, count + 1)
    ]

    first, folded = rows_table(rows, ["key"]).split("<details>")

    assert text_of(first).startswith("_id key a b c d e 1 k")
    assert "All 8 columns that hold a value" in folded
    assert head in text_of(folded)
    assert "empty" not in first + folded


def test_a_table_that_is_not_wide_has_nothing_folded_away() -> None:
    row = {"_id": 1, "key": "k", **dict.fromkeys("abcde", "v")}

    assert "<details>" not in rows_table([row], ["key"])
    assert rows_table([], ["key"]) == ""


def test_other_spellings_of_a_value_are_shown() -> None:
    names = [f"street {number}" for number in range(40)]
    rows = [{"town": name} for name in [*names, "North York", "NORTH YORK", "North-York", "York"]]

    _, few = values_like(rows[:5], "town", "street 1")
    _, alike = values_like(rows, "town", "North York")

    assert len(few) == 5
    assert {value for value, _ in alike[:2]} == {"North York", "NORTH YORK"}
    assert {value for value, _ in alike[2:]} == {"North-York", "York"}


def test_codes_are_not_alike_because_they_share_a_part() -> None:
    rows = [{"code": code} for code in ["TO-12", "TO-1", "TO-123", 12, *range(100, 140), None]]

    told, alike = values_like(rows, "code", "to-12")

    assert alike == [("TO-12", 1)]
    assert "Spellings of “to-12” in code, which has 44 different values" in told


def test_a_value_that_nothing_resembles_gets_a_sentence_and_no_table() -> None:
    rows = [{"_id": n, "town": f"{n * 7919:06}"} for n in range(40)]

    written = step_told(Filtered({"town": "007919"}, 1, 40), rows, [], {})

    assert "which has 40 different values: only this one." in written
    assert "<table>" not in written


def test_the_command_writes_the_page(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    notes, out = tmp_path / "notes.json", tmp_path / "new" / "packet.html"
    notes.write_text('{"dev-01": "Look."}', encoding="utf-8")
    arguments = ["packet", "--snapshot", str(SNAPSHOT_DIRECTORY), "--split", "development"]

    assert main([*arguments, "--notes", str(notes), "--out", str(out)]) == 0
    page = out.read_text(encoding="utf-8")
    assert page.count('<section class="question"') == 18
    assert "Look at this closely.</b> Look.</p>" in page
    assert "18 questions" in capsys.readouterr().out


# What the reference helpers tell


def test_a_script_tells_its_steps() -> None:
    def script(source: Source) -> Reference:
        kept = where(source.rows, {"size": 4})
        top, bottom = highest(source.rows, "size"), lowest(kept[:1], "size")
        value, count = most_frequent(source.rows, "size")
        assert (top["size"], bottom["size"], value, count) == (9, 4, 4, 2)
        return said_in("It is refreshed daily.", r"refreshed (\w+)")

    answer, steps = followed(script, SOURCE)

    assert answer.value == "daily"
    assert steps == [
        Filtered({"size": 4}, 2, 5, None),
        Ordered("size", True, tuple(SOURCE.rows[n] for n in (1, 2, 3, 0)), 4, 1),
        Ordered("size", False, (SOURCE.rows[0],), 1, 0),
        Tallied("size", ((4, 2), (9, 1), (7, 1)), 3, 1),
        Found("It is refreshed daily.", 16, 21),
    ]


def test_calculations_tell_their_parts() -> None:
    rows = [{"_id": 1, "n": "4"}, {"_id": 2, "n": 2.5}, {"_id": 3, "n": " -1 "}]
    values = [{"v": "a"}, {"v": "b"}, {"v": "a"}, {"v": "None"}]

    def script(_source: Source) -> Reference:
        assert total(rows, "n") == 5.5
        assert average(rows[:2], "n") == 3.25
        assert percentage(1, 8, "Divided one by eight") == 12.5
        assert different(values, "v") == 2
        (row,) = picked(rows, "with a negative n", ("n",), lambda row: number_in(row, "n") < 0)
        return Reference(row["_id"])

    answer, steps = followed(script, SOURCE)

    assert answer.value == 3
    assert steps == [
        Computed(
            "Added up n over 3 rows", ("n",), (("_id 1", 4), ("_id 2", 2.5), ("_id 3", -1)), 5.5
        ),
        Computed(
            "Added up n over 2 rows and divided by 2", ("n",), (("_id 1", 4), ("_id 2", 2.5)), 3.25
        ),
        Computed("Divided one by eight", (), (("Part", 1), ("Whole", 8)), 12.5),
        Computed(
            "Counted the different values of v, each with its number of rows",
            ("v",),
            (("a", 2), ("b", 1)),
            2,
        ),
        Picked("with a negative n", ("n",), 1, 3, rows[2]),
    ]


def test_a_script_run_by_itself_tells_nothing_to_the_one_before_or_after() -> None:
    def counting(source: Source) -> Reference:
        return Reference(len(source.rows))

    _, before = followed(counting, SOURCE)
    where(SOURCE.rows, {"size": 4})
    _, after = followed(counting, SOURCE)

    assert (before, after) == ([], [])


# Taking the decisions in


def test_only_an_accepted_question_is_marked(
    copied_questions: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    decisions = {
        "held-01": {"decision": "accept"},
        "dev-02": {"decision": "change", "comment": "Name the term."},
        "res-03": {"decision": "remove", "comment": "Two answers."},
    }

    assert apply(copied_questions, decisions) == 0

    marked = [
        question.id
        for split in SPLITS
        for question in load_questions(split)
        if question.provenance == "human_reviewed"
    ]
    assert marked == ["held-01"]
    told = capsys.readouterr().out
    assert "dev-02: change: Name the term." in told
    assert "held-01" not in told
    assert "accept 1, change 1, remove 1, open 0" in told
    assert "held_out: 1 of 36 accepted; not accepted: held-02, held-03," in told
    assert "development: 0 of 18 accepted; not accepted: dev-01, dev-02," in told
    record = (copied_questions / "review.json").read_text(encoding="utf-8")
    assert list(json.loads(record)["questions"]) == ["held-01", "dev-02", "res-03"]
    assert json.loads(record)["questions"]["held-01"]["decided_at"] == "2027-01-03T03:30:00Z"
    assert "Name the term" not in record


def test_a_models_review_is_never_a_persons(
    copied_questions: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    both = {"dev-01": {"decision": "accept"}, "dev-02": {"decision": "accept"}}
    assert apply(copied_questions, both, by="model") == 0

    assert (status("dev-01"), status("dev-02")) == ("model_reviewed", "model_reviewed")
    told = capsys.readouterr().out
    assert "development: 2 of 18 accepted, 2 of them by a language model; not accepted:" in told

    later, latest = "2027-01-03T12:00:00Z", "2027-01-04T12:00:00Z"
    assert apply(copied_questions, {"dev-01": {"decision": "accept"}}, later) == 0
    assert (status("dev-01"), status("dev-02")) == ("human_reviewed", "model_reviewed")
    record = (copied_questions / "review.json").read_bytes()
    assert [each["by"] for each in json.loads(record)["questions"].values()] == ["person", "model"]

    changed = {name: {"decision": "remove", "comment": "Two answers."} for name in both}
    assert apply(copied_questions, changed, latest, by="model") == 1
    assert "a person has decided: dev-01" in capsys.readouterr().err
    assert (copied_questions / "review.json").read_bytes() == record


def test_who_decided_has_to_be_said(copied_questions: Path) -> None:
    with pytest.raises(SystemExit):
        main(["apply", "--decisions", str(copied_questions / "decisions.json")])


def test_decisions_can_come_in_parts_and_be_taken_back(copied_questions: Path) -> None:
    apply(copied_questions, {"dev-01": {"decision": "accept"}})
    apply(copied_questions, {"dev-02": {"decision": "accept"}})
    assert (status("dev-01"), status("dev-02")) == ("human_reviewed", "human_reviewed")

    later = "2027-01-03T08:00:00-04:00"
    second = {"decision": "change", "comment": "On reflection."}
    assert apply(copied_questions, {"dev-01": second}, later) == 0

    assert (status("dev-01"), status("dev-02")) == ("machine_proposed", "human_reviewed")


def test_an_acceptance_that_is_taken_back_no_longer_counts(
    copied_questions: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    accepted = {"decision": "accept", "decided_at": "2027-01-02T10:00:00.250-04:00"}
    taken_back = {"decision": "open", "decided_at": "2027-01-02T10:00:00.750-04:00"}
    assert apply(copied_questions, {"dev-01": dict(accepted)}) == 0
    assert "development: 1 of 18 accepted; not accepted: dev-02," in capsys.readouterr().out

    assert apply(copied_questions, {"dev-01": dict(taken_back)}) == 0

    assert "development: 0 of 18 accepted; not accepted: dev-01," in capsys.readouterr().out
    assert status("dev-01") == "machine_proposed"
    assert apply(copied_questions, {"dev-01": dict(accepted)}) == 1
    assert status("dev-01") == "machine_proposed"


@pytest.mark.parametrize("newest", ["2027-01-02T23:30:00-04:00", "2027-01-03T04:00:00Z"])
def test_a_file_older_than_the_record_changes_nothing(
    copied_questions: Path, capsys: pytest.CaptureFixture[str], newest: str
) -> None:
    """The second time is later than the first although its clock shows an earlier hour."""
    old = "2027-01-02T23:30:00-04:00"
    rejected = {"decision": "change", "comment": "Name the term."}
    assert apply(copied_questions, {"dev-01": rejected}, newest) == 0
    before = {path.name: path.read_bytes() for path in copied_questions.iterdir()}

    accepted = {"dev-01": {"decision": "accept"}, "dev-02": {"decision": "accept"}}
    assert apply(copied_questions, accepted, old) == 1

    assert "decided again after this file: dev-01. Take in the newest" in capsys.readouterr().err
    after = {path.name: path.read_bytes() for path in copied_questions.iterdir()}
    assert {**after, "decisions.json": b""} == {**before, "decisions.json": b""}


def test_a_file_can_be_taken_in_twice_and_again_with_more_in_it(copied_questions: Path) -> None:
    first = {"decision": "accept", "decided_at": "2027-01-02T10:00:00-04:00"}
    assert apply(copied_questions, {"dev-01": dict(first)}) == 0
    assert apply(copied_questions, {"dev-01": dict(first)}) == 0

    more = {"dev-01": dict(first), "dev-02": {"decision": "accept"}}
    assert apply(copied_questions, more, "2027-01-04T09:00:00-04:00") == 0

    assert (status("dev-01"), status("dev-02")) == ("human_reviewed", "human_reviewed")


def test_when_all_are_accepted_none_is_listed(
    copied_questions: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    questions = load_questions("development")
    write_questions("development", [questions[0], questions[1].model_copy(update={"removed": "x"})])

    apply(copied_questions, {"dev-01": {"decision": "accept"}})

    assert "development: 1 of 1 accepted\n" in capsys.readouterr().out


@pytest.mark.parametrize(
    "changed",
    [
        {"question": "Another question?"},
        {"answer": Answer(type="integer", value=17)},
        {"answer": Answer(type="integer", value=16, forms=("sixteen",))},
        {"support": Support(table="another-table", rows="1", fields=("Term",))},
    ],
)
def test_a_question_changed_after_its_review_is_not_marked_again(
    copied_questions: Path, changed: dict[str, Any]
) -> None:
    apply(copied_questions, {"dev-01": {"decision": "accept"}})
    first, *others = load_questions("development")
    write_questions("development", [first.model_copy(update=changed), *others])

    apply(copied_questions, {"dev-02": {"decision": "accept"}})

    assert (status("dev-01"), status("dev-02")) == ("machine_proposed", "human_reviewed")


@pytest.mark.parametrize(
    ("name", "decision", "reason"),
    [
        ("dev-01", {"decision": "accept", "question_sha256": "0" * 64}, "changed since"),
        ("dev-01", {"decision": "change", "comment": "  "}, "no reason given: dev-01"),
        ("dev-01", {"decision": "perhaps"}, "Input should be"),
        ("dev-77", {"decision": "accept", "question_sha256": "0" * 64}, "no such question"),
    ],
)
def test_decisions_that_do_not_fit_change_nothing(
    copied_questions: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    decision: dict[str, Any],
    reason: str,
) -> None:
    before = {path.name: path.read_bytes() for path in copied_questions.iterdir()}

    assert apply(copied_questions, {"dev-02": {"decision": "accept"}, name: decision}) == 1

    (copied_questions / "decisions.json").unlink()
    assert reason in capsys.readouterr().err
    assert {path.name: path.read_bytes() for path in copied_questions.iterdir()} == before


def test_the_mark_itself_does_not_change_what_was_reviewed() -> None:
    asked = question("dev-01")

    marked = asked.model_copy(update={"provenance": "human_reviewed"})
    reworded = asked.model_copy(update={"question": asked.question + " "})

    assert content_sha256(marked) == content_sha256(asked)
    assert content_sha256(reworded) != content_sha256(asked)


def test_every_question_marked_as_reviewed_was_accepted_as_it_stands() -> None:
    record = load_record().questions

    for asked in QUESTIONS:
        assert asked.provenance == provenance(asked, record)
