# The frozen portal

The frozen portal answers CKAN API requests from a recorded copy of the City of Toronto Open Data catalogue, without a network connection. Tests and the evaluation run against it, so their results do not change when the live portal does. It answers any request to the actions it has, not only the ones that were recorded.

It imitates the live portal, including behaviour that looks like a defect. The most important case is the row search: `q=committee` finds nothing in a table where hundreds of rows contain the word. The live portal stems the words of a search but not the words it has stored, so a word is found only if its stem is the word itself. A tool that works around this has to be tested against a portal that behaves this way.

## What it answers

| Action | Answered from |
|---|---|
| `package_search`, `package_show`, `package_list`, `resource_show` | the 528 recorded dataset records |
| `datastore_search`, `datastore_info` | the 188 recorded tables, 92,325 rows |
| `datastore_search_sql` | always 404, as on the live portal |
| any other action | 400, the live portal's answer to an action it does not know |

The records and tables are in `eval/snapshot/toronto/`, recorded on 20 December 2026, 3.6 MB compressed. Its `NOTICE.md` gives the licence, what was left out, and where a person's name can still stand.

## How closely it agrees

437 requests were sent to the live portal on 20 and 23 December 2026. `tests/fixtures/toronto/probes.json` lists them and `answers.jsonl` holds the trimmed answers. The requests were chosen to find out how the portal behaves, many of them at its edges; they are not a sample of ordinary use. `tests/upstream/test_frozen_conformance.py` replays all of them:

| Recorded answer | Requests | Agreement |
|---|---|---|
| Row search, answered | 198 | 166 identical to the byte; 31 differ only in the order of tied or distinct rows, or in which tied rows a page shows; 1 differs (search language, below) |
| Row search, refused or failed | 49 | all 49 have the same status and the same message, or page title |
| Dataset search, every match listed | 118 | 114 find exactly the recorded datasets within the snapshot; 4 differ for the reasons below |
| Dataset search, one page or a count | 35 | all 35 find every dataset the recorded page shows |
| Order of ranked dataset searches | 73 lists | the same first dataset in all 73; 98% of the pairs with different scores are in the same order (384,776 of 392,436) |

The other 37 are requests for single records, table descriptions and lists, refused dataset searches, and actions the frozen portal does not have.

Four searches find other datasets. In two (`on-street`, and `311 service requests`) the words also stand in contact addresses, which the snapshot leaves out; 28 and 6 datasets are missing. The other two filter by date and were recorded three days after the snapshot, when some datasets had been updated; 4 are missing and 7 are extra.

Run the comparison with:

```
uv run pytest tests/upstream/test_frozen_conformance.py
```

## Known differences

**Data**

- 528 datasets are present where the live portal had 557. The others do not carry the open licence. Counts, facets and search scores are lower or different accordingly.
- A table the snapshot leaves out answers 404, and its resource is marked `datastore_active: false`.
- Contact fields are missing from dataset records.
- Three tables lack columns that name people or that would show which single homes are subsidized. The notice lists them. A request that names one is refused as an unknown column.
- `datastore_info` gives `null` for the sizes of the table, its indexes and the database, and leaves out empty column labels.

**Order**

- Rows that tie on the sort keys come in `_id` order, and datasets that tie come in name order. The live portal returns both in no fixed order.
- Rows of a `distinct` page come in the order in which their values first appear.
- Dataset search scores are computed from the snapshot, so they differ from the live scores.
- How accents and rare punctuation marks sort was not observed and follows Unicode.

**Refused here, answered by the live portal**

- `tag_list`, `organization_list`, `group_list`, `license_list` and every other action not in the table above.
- `datastore_search` with `language` set to anything but `english` or `simple`.
- `package_search` with `defType`, `qf`, `mm`, `df`, `tie`, `bf`, `boost`, `qt`, `fq_list` or `extras`, with `fl=*`, with a facet on a text field, or with a fuzzy word, a loose phrase or a regular expression in the query.

Each of these is refused with a message that names the option. So are requests at the edge of what the search can do. How the live portal answers these was not observed:

- a parameter longer than 2,000 characters; the longest one recorded has 210
- a query of more than about 900 words, or with brackets nested that deep
- `NaN`, `Infinity` or a number too large for a float inside a JSON parameter
- a date filter that reaches outside the years 1 to 9999
- a search weight that takes a score past 10^38

**Simplified**

- A refused database or search query carries the reason only. The live portal also quotes the SQL statement or the search engine's parameters.
- HTML error pages are this project's own. They have the live page's status and title; the live page carries the City's logo, which the data licence does not cover.
- `NOW` in a date filter means the time of the recording.
- `total_estimation_threshold` is accepted, and the total is always exact.
- Dates in row filters are understood in ISO form, with slashes, without separators, and with the month's English name. PostgreSQL reads more forms.
- Table aliases and the `_table_metadata` table do not exist.
- A filter value that is a list inside a list is refused with a message that may differ from the live one.
- A search field the snapshot does not hold finds nothing, as an unknown field does on the live portal.

## How it was worked out

CKAN's source code was not used. The behaviour comes from the recorded answers, from the public documentation of CKAN, PostgreSQL and Solr, and for the text parser, the query grammar and the rank from PostgreSQL's implementation, whose licence is in the modules concerned.

To record the requests again (one request a second, against the live portal) and rebuild the answers:

```
uv run python -m eval.harness.record --work data/recording/toronto --stage probes --probes tests/fixtures/toronto/probes.json
uv run python -m eval.harness.build_answers --work data/recording/toronto --probes tests/fixtures/toronto/probes.json --snapshot eval/snapshot/toronto --out tests/fixtures/toronto/answers.jsonl
```
