# Portals and limits

This page says which portals the server reads, what it sends them, and where it stops.

## The portals

| | Toronto (default) | Canada |
|---|---|---|
| Name in the configuration | `toronto` | `canada` |
| API | `https://ckan0.cf.opendata.inter.prod-toronto.ca/api/3/action` | `https://open.canada.ca/data/api/3/action` |
| CKAN version on 20 December 2026 | 2.11.3 | 2.10.8 |
| Datasets on 20 December 2026 | 557 | 48,596 |
| Open licence | [Open Government Licence – Toronto](https://open.toronto.ca/open-data-licence/) | [Open Government Licence – Canada](https://open.canada.ca/en/open-government-licence-canada) |

Both were asked on 20 and 23 December 2026. Neither needs a key.

A tool can choose between the configured portals by name. No tool takes an address, and no address found in a portal's data is ever contacted. Whoever starts the server can add another portal with `--portal NAME=ADDRESS`. Its address must be a public host name, reached over HTTPS on the standard port, with no user name in it.

With `--snapshot DIRECTORY` the server answers from a recorded copy of a portal and contacts none.

A result carries the attribution statement of a portal's own open licence only if the dataset is under that licence. Canada's catalogue also lists provincial datasets under other licences; for those the result gives the licence's name as the portal states it and no statement.

## What is sent

The server sends GET requests for four CKAN actions: `package_search`, `package_show`, `resource_show` and `datastore_search`. A request carries the search words, IDs, column names and filter values of the call, and a user agent that says `ckan-reader-mcp`. It keeps no cookies. Nothing is sent anywhere else.

Before each request the host name is resolved, and every address it has must be a public one. The connection then goes to an address that was checked, while the certificate is still verified against the name. A name that is made to point into a private network is therefore refused. Each portal has connections of its own, which reach no other host.

**Proxies are not supported.** The server ignores `HTTPS_PROXY` and similar settings, because behind a proxy it could not check where a connection ends. On a network that requires a proxy it cannot reach the portals.

## Limits towards a portal

These hold for each portal by itself.

| | |
|---|---|
| Redirects | at most 3, only to the same host over HTTPS; any other address is refused |
| Time | 5 seconds to connect to an address and 5 more to agree on encryption, 20 between two parts of an answer, 45 for a request with everything it leads to |
| Addresses | at most 3 of a host are tried, one of each IP version among them if it has both |
| Size of an answer | 10 MiB, before and after decompression, counted while it arrives; at most 64 MiB for one calculation |
| Compression | gzip or none; an answer in any other, or with something after its end, is not read |
| Repeats | at most 2, after status 429 or 5xx, a failed lookup of the name, or a connection that fails or drops, with a growing wait; an answer that takes too long is not asked for again |
| `Retry-After` | followed up to 10 seconds; after a longer one the portal is not asked again, and for status 429 the model is told how long to wait |
| Pace | at most 4 requests at a time, started at least 0.2 seconds apart |
| Memory | answers that could be read are reused for 5 minutes, up to 32 MiB |

Canada's `robots.txt` asks crawlers to wait 20 seconds between requests. The server does not keep that delay: it does not crawl, it sends the few requests one tool call needs. The command that records the test data below does keep it.

## Limits of a result

A result is at most 4,000 characters of JSON. If rows, columns, tables, datasets or groups were left out, the result says so and says how to get the rest. A text that was cut ends in `…`. A call that is not answered within 90 seconds, with all the requests it leads to, ends with an error.

| | |
|---|---|
| Datasets per search | 1 to 10 |
| Summary of a dataset in a search | 200 characters |
| Description of a dataset | 600 characters |
| Columns listed per call | 50 |
| Rows per call | 0 to 50, fewer if they do not fit |
| Text in a cell | 200 characters, less if no row would fit otherwise |
| Groups per calculation | 1 to 50, fewer if they do not fit |
| Name of a group | 400 characters, less if no group would fit otherwise |
| Rows read for a calculation | 100,000, within 60 seconds |

A calculation reads every matching row or is refused. It is never an estimate. Rows without a value, and rows whose value is no plain number, are left out, and the result says how many of each there are. A table longer than one page is read anew for each calculation. If its number of rows changes in between, nothing is calculated; a change that leaves the number the same is not noticed.

## Known limits

- **Text from a portal is not trustworthy.** A title, a remark or a cell can be written to read like an instruction to a model. The server keeps such text short, in fields named for data, and out of its own messages. It cannot make it harmless. Cells, column names and the names of groups also keep characters that a person does not see, because a filter needs their exact value.
- A row search finds whole words, and a row must hold all of them. On Toronto's portal a word is found only as it is written: `committee` does not find `committees`. On Canada's portal words are compared by their English stem: `food` also finds `foods`.
- Words joined by a slash count as one word. A search for `victim` does not find a row that holds only `Victim/Suspect`.
- A filter compares whole values, upper and lower case included. It can look for an empty text but not for null.
- In a column of dates with times, a filter with a date alone matches midnight of that day only. If no row matches, or the table's first rows show other times of day, the result says so.
- Most portals store times without a time zone. A filter value with a zone other than UTC is refused for such a column, because the portal would drop the zone and compare the rest.
- A column whose name contains a comma or a quotation mark cannot be sorted by, because the portals offer no way to name it. It can be read and calculated with.
- Many tables hold numbers and dates as text. Numbers in a text column sort as text, and the result says so if it has seen one. A calculation reads them as numbers if at least half of the column's values are plain numbers. Values such as `$5` or `<5` are not read, so a sum or a maximum does not cover them.
- Many Toronto tables hold the word `None` where a value is missing. It is shown as it is, with a note, and calculations leave it out. Used as a group, it is one of the groups that are counted.
- Over HTTP, Ctrl-C does not end the server while a client holds a stream open, as VS Code does. It ends when that client is closed.
- Files that a portal does not offer as a table, such as PDF documents or maps, cannot be read. Canada's catalogue had 6,491 tables for its 48,596 datasets on 20 December 2026, and a search cannot be limited to datasets that have one.
- Canadian titles and descriptions are the ones the portal gives by default. Some of its names and columns are in English and French together.

## How this is tested

The tests need no network. The limits above have tests that try to cross them, mostly in `tests/upstream/test_transport.py`, `tests/upstream/test_connection.py` and `tests/test_config.py`.

`tests/fixtures/portals/` holds real answers of both portals to a fixed list of calls, recorded on 23 December 2026. `tests/domain/test_recorded_portals.py` runs the server's functions on them. It fails if the server starts to send a request that is not among the recorded ones. The answers were recorded with:

```
uv run python -m eval.harness.record_portals --portal toronto --work data/recording/portals --out tests/fixtures/portals
uv run python -m eval.harness.record_portals --portal canada --work data/recording/portals --out tests/fixtures/portals
```

Everything else is tested against the [frozen portal](frozen-portal.md), a recorded copy of Toronto's catalogue.

Recorded answers do not show when a portal changes. This command asks both live portals one question through all five tools:

```
uv run python -m scripts.live_check
```

It is run by hand and never from CI. It sends about 13 requests, one a second to Toronto and one every 20 seconds to Canada, so it takes about two minutes. On 29 December 2026 both portals passed.
