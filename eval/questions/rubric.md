# Rubric

This page says what a question in this set must be, which answers count as correct, and how a failed run is labelled. It was written before the questions, and the questions before the tools they measure. What it says about their review was added when that took place.

## What is asked

Each question can be answered from the recorded copy of the City of Toronto Open Data portal in `eval/snapshot/toronto/`, and from nothing else. The datasets were drawn at random and assigned to a split before any question existed (`datasets.json`). This is the second draw: the first put closely related tables into different splits and was discarded before any question was written. All questions about one dataset are in one split.

| Split | Datasets | Questions | Used for |
|---|---|---|---|
| `development` | 6 | 18 | Designing and tuning the tools, the baseline and the prompt |
| `held_out` | 12 | 36 | The reported result, run once |
| `reserve` | 6 | 18 | Untouched unless something changes after a held-out result |

There are six categories. Each dataset gets one question in each of three.

| Category | What it asks for | How the answer is made |
|---|---|---|
| `catalogue_lookup` | A fact from the dataset's own record: who publishes it, how often it is refreshed, something its description says | Read one field |
| `row_lookup` | One cell of one row | Exactly one row fits the question |
| `filtered_count` | How many rows meet one or two conditions | Count the rows whose cells equal the stated values. A thing entered twice counts twice, and the wording says "entries" where that happens |
| `extreme` | The row with the largest, smallest, latest or earliest value | Put the rows in order; the first is the answer |
| `aggregate` | A total, an average, a share, a number of different values, or the most frequent value | Compute over all rows, or over all that meet a condition |
| `two_step` | Something that can only be asked for once a first answer is known | One query supplies a value the next one uses |

Aggregate questions favour tools that can compute over a table. They are one category in six, and every report shows the categories separately.

## What makes a question valid

1. **One source.** The wording points to one dataset of the catalogue without quoting its identifier. Where a dataset has several tables, the question says which one it means (a year, a term), or the answer is the same in each.
2. **One answer.** A row lookup fits exactly one row. An extreme and a most frequent value have no tie: rows that tie come back in no fixed order. Where only the time of day decides, the question says "date and time". Where a table splits a number by several columns, the question names all of them.
3. **Answerable from what is recorded.** A code that appears in a table is quoted in the question unless the table or the dataset's description makes its meaning plain. Where some cells combine several values, the question says whether only the single value counts.
4. **Empty is not a value.** Many text columns of this portal hold the word `None` where there is no value, and some hold `null`, `N/A` or `-`. None of these is ever an answer, and a question about the most frequent or largest value leaves them out.
5. **Not answerable without looking.** The answer should not follow from the question or from general knowledge. The no-tools condition measures how far this holds.
6. **No personal matters.** No question concerns a private person, a death or a small count of people.
7. **Neutral towards the tools.** No question mentions a tool, a parameter or the portal's software.

The splits are kept apart by dataset, not by phrasing. Some kinds of question recur in several splits because a catalogue record has few fields: how often a dataset is refreshed (`dev-13`, `held-04`, `held-13`) and who owns or publishes it (`dev-10`, `held-01`, `held-25`, `res-01`, `res-16`). They ask about different datasets, but a tool tuned to show these fields well on the development questions will show them well on the others too.

Questions whose correct answer is "the data does not say" are not part of the set. A question found to be ambiguous is corrected before the split is measured, or removed.

## What each question records

| Field | Meaning |
|---|---|
| `id` | Stable identifier. It is never shown to a model |
| `split`, `category`, `dataset` | As above |
| `question` | The text a model is given, in full |
| `answer` | The type, the value, other accepted forms, and a tolerance for a `number` |
| `support` | The table and the rows the answer rests on (their `_id` values, as ranges), and the columns or record fields involved. `same_answer_in` names other tables of the dataset that give the same answer |
| `provenance` | `machine_proposed` until the question has been accepted, then `human_reviewed` if a person did it, or `model_reviewed` if a language model did |
| `removed` | The reason, if the question was withdrawn. It stays in the file, and reports list it |

Every answer has a reference script in `references/`, found by the question's `id`, that computes it from the snapshot. A test runs all of them and compares the value and the supporting rows with the file.

## Which answers are accepted

The model is told to end its reply with a line `ANSWER: <value>`. The last such line with a value in it is read. Capital letters do not matter, and bold, quotation marks and code marks around it are ignored. A reply without that line has no answer.

A reply is read as if it had been typed on a keyboard. Typographic hyphens, spaces and digits count as the ordinary ones, characters that do not show are dropped, as are raised and lowered ones, `&amp;` is `&`, and LaTeX around an answer, such as `\boxed{12}`, is taken off. A typographic space between groups of three digits is dropped too. An ordinary one is not, because `4 205` can be two numbers.

| Type | Accepted if |
|---|---|
| `integer` | The line holds exactly one number, however often, and it equals the value. `1,234`, `1234` and `1234.0` are the same number. Words around the number do not matter. A line that is only a number word from zero to twelve counts as that number |
| `number` | The same, and the difference from the value is at most the question's tolerance, which is half of the last decimal place asked for, or nothing if the value stands in one cell |
| `text` | The whole line equals the value or one of the listed forms, ignoring case, punctuation, repeated spaces and a leading "the". `&` and "and" are the same |
| `date` | The line holds exactly one date and it is the right day. Read are `2024-03-05`, `2024/03/05`, `March 5, 2024` and `5 March 2024`, also with a shortened month (`Mar`) or an ending (`5th`), with a time of day ignored. `03/05/2024` is not accepted, because it can mean two days |

For every type, a line that equals one of the question's listed forms is accepted too. The forms exist for spellings a careful reader would call the same answer ("yearly" for "annually", "Drive" for "Dr"); they are fixed before a split is measured.

A **lenient** score is reported beside this one: the right value appears anywhere in the final message. It shows how many failures are only a matter of format. It also counts lucky mentions, so it is never the headline.

A question counts as answered by a model when at least two of its three repeats are correct.

## Why a run failed

Each run that is not correct gets one label: the first in this list that applies. The label is decided by code, from the record of the run alone.

| Label | Applies if |
|---|---|
| `malformed_tool_call` | The last call the model tried was not one: it named a tool that does not exist, its arguments were not a set of named values or were nested more than 20 levels deep, the program that runs the model could not read it, or it was written out as text in the final message. Written out means tool-call markup, or an object with a tool's name and its arguments. `tool(` counts only in a message without an answer line, because beside an answer it may tell what was done |
| `answered_without_looking` | The model gave an answer although no tool had returned anything but errors, or none was called |
| `context_overflow` | The conversation, or a reply, was longer than the room the model had, or the reply was stopped because it repeated itself without end |
| `step_limit` | The model asked for another call in its last reply, after the last call allowed had been answered |
| `gave_up` | The final message has no answer line, or the line says that there is no answer, as `N/A` or "could not be determined" do. The words that count are listed in `eval/harness/scoring.py` |
| `wrong_source` | No successful call searched the rows of the supporting table, be it only to count them; for a catalogue question, no result named the dataset. `describe_table` shows sample rows and so counts as a search; the baseline's `datastore_info` shows only columns and does not |
| `bad_arguments` | The right source was reached, but the last call before the answer was refused |
| `wrong_answer` | None of the above: the right source was read and the answer is wrong |

In the no-tools condition nothing can be looked up, so a wrong answer there is `answered_without_looking`.

A run that ends because the harness, the recorded portal, a tool's server or the model server failed is not a result. It is repeated, not labelled.

## Review

Every question is reviewed against the supporting rows, without seeing how any model answered. Until then it is `machine_proposed`, and the held-out split is not run. The review was meant for a person and was done by a language model instead: two runs of it that took no part in making the tools, each for a part of the questions. They worked out every answer from the recorded data before they looked at the proposed one. Such a question is `model_reviewed`. That finds wrong answers and second readings, but the reviewer can share the blind spots of the model that proposed the questions, so it does not replace a person. A person's later decision replaces the model's. A report states how many of its questions had been reviewed, and by whom.

`python -m eval.harness.review packet` writes a page for a person's review. For each question it shows the proposed answer, the steps of the reference script and the rows. `apply` takes in the decisions the page saves, or those a model wrote in the same form, and has to be told which of the two decided. `review.json` then says which questions were accepted, which need a change, which are to be removed, by whom and when, with the hash of the exact question. A decision can be taken back, and a file with an older decision than the record is refused. A question that is changed after its review has to be reviewed again: a run of the held-out questions starts only if the last decision about each of them, as it stands, was to accept it, or to remove it if it is left out.

A question is withdrawn only for a defect in the question or its reference answer, never because models fail on it.
