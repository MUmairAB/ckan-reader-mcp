# ckan-reader-mcp

<!-- The MCP registry reads the next line to confirm who owns the package. -->
<!-- mcp-name: io.github.MUmairAB/ckan-reader-mcp -->

A read-only [Model Context Protocol](https://modelcontextprotocol.io) server for CKAN open-data portals. It gives an AI assistant three steps for answering a question from a portal: find a dataset, inspect it, query its rows.

**Status: in development.** The server runs and its tools are tested, but there is no release yet.

## Does it help?

A local model was asked 36 questions about Toronto's open data, three times each: with these five tools, and with a baseline that offers the portal's API as one tool, described with the same care. Everything else was the same.

**With the designed tools, qwen3.5:9b answered 31 of 36 questions; with the passthrough baseline, 17 of 36. The designed tools did better.**

The difference is 14 questions, with a 95% interval from 6 to 21 (p = 0.003). Without any tools the model answered 1 of 36. A question counts as answered if at least two of the three answers are correct. The tools were not adjusted on these questions.

Most of the difference comes from finding a row, counting and calculating, and calculating favours the five tools by construction. In the other three kinds of question the two were within one question of each other, and with questions that take two steps both did badly: 3 of 6 answered, against 2.

This is one 9-billion-parameter model on one laptop, with a recorded copy of one portal. The questions and the tools have the same author. Language models proposed the questions and reviewed them; no person has. A result shows at most 4,000 characters, which often cut the raw answers of the baseline. [How the tools are evaluated](docs/evaluation.md) has the method, the limits and the runs before this one, and [the report](eval/reports/held-out.md) every question.

## Tools

| | |
|---|---|
| `search_datasets` | finds datasets in the catalogue by words |
| `get_dataset` | reads what the catalogue says about one dataset, and lists its tables |
| `describe_table` | gives a table's columns, its number of rows and a few sample rows |
| `query_table` | reads or counts the rows that match filters or words |
| `aggregate_table` | calculates a count, sum, average, minimum or maximum over all matching rows, for the whole table or per group |

No tool changes anything on a portal. A result is at most 4,000 characters. It says so when a list in it is not complete, and a text that was cut ends in `…`.

## Running it from a checkout

It needs Python 3.12 or later and [uv](https://docs.astral.sh/uv/).

```
uv run ckan-reader-mcp
```

This serves the City of Toronto's and the Government of Canada's portals over stdio, for an MCP client that starts the server itself. Other ways to run it:

| | |
|---|---|
| `--snapshot eval/snapshot/toronto` | serves the recorded copy of Toronto's portal that is part of this repository, and contacts none |
| `--portal NAME=ADDRESS` | adds another CKAN portal by the HTTPS address of its site |
| `--transport http` | serves on `http://127.0.0.1:8000/mcp`, for clients on this machine only |

[Portals and limits](docs/upstream.md) says what the portals are sent and where the server stops. [The frozen portal](docs/frozen-portal.md) describes the recorded copy the tests run against.

## Licence

MIT. See [LICENSE](LICENSE).
