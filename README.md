# ckan-reader-mcp

<!-- The MCP registry reads the next line to confirm who owns the package. -->
<!-- mcp-name: io.github.MUmairAB/ckan-reader-mcp -->

A read-only [Model Context Protocol](https://modelcontextprotocol.io) server for CKAN open-data portals. It gives an AI assistant three steps for answering a question from a portal: find a dataset, inspect it, query its rows.

**Status: in development.** The server runs and its tools are tested, but there is no release yet. One local model has been tried on the [18 development questions](docs/evaluation.md#the-first-development-run), which the tools may be adjusted on. The held-out questions, which will give the reported result, have not been run.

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

[Portals and limits](docs/upstream.md) says what the portals are sent and where the server stops. [The frozen portal](docs/frozen-portal.md) describes the recorded copy the tests run against. [How the tools are evaluated](docs/evaluation.md) describes the comparison with a plain API tool.

## Licence

MIT. See [LICENSE](LICENSE).
