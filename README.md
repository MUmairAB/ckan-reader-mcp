# ckan-reader-mcp

<!-- The MCP registry reads the next line to confirm who owns the package. -->
<!-- mcp-name: io.github.MUmairAB/ckan-reader-mcp -->

A read-only [Model Context Protocol](https://modelcontextprotocol.io) server for CKAN open-data portals. It gives an AI assistant three steps for answering a question from a portal: find a dataset, inspect it, query its rows. The City of Toronto's and the Government of Canada's portals are built in, and neither needs a key.

**With the designed tools, qwen3.5:9b answered 31 of 36 held-out questions; with the passthrough baseline, 17 of 36. The designed tools did better.** The baseline offers the portal's API as one tool, described with the same care. [What this shows, and what it does not](#does-it-help) is below.

**Status: working, not yet released.** It is installed from this repository, as the [quick start](#quick-start) shows.

## What an MCP server is, and why you need one

A language model answers from the text it was trained on. It does not know how many drinking water sources are open today, and it cannot look that up by itself. In [the evaluation](#does-it-help), a model without tools answered 1 of 36 questions about Toronto's open data.

The data is public, and the portals have an API for programs. What is missing is the connection between that API and the assistant. The Model Context Protocol (MCP) is an open standard for this connection:

- **An MCP server** is a program that offers *tools*. A tool is a function with a name, a description and parameters, for example `search_datasets` with a `query`. This project is an MCP server.
- **An MCP client** is the application you talk to, for example Claude Code or VS Code. It shows the tools to its model, calls the ones the model chooses, and gives the results back to it.

Without a standard, every application would need its own connection to every source of data. With one, a server is written once for all clients that speak the protocol.

![You ask an AI assistant, the MCP client. Its model calls a tool of ckan-reader-mcp, the MCP server, which asks the open-data portal and returns a short result. One question about drinking water takes four calls: search_datasets, get_dataset, describe_table and aggregate_table.](docs/images/how-it-works.png)

A server could also hand the portal's API to the model as it is. That is the baseline above, which did worse: its raw answers are long and were often cut, and the API cannot add up or average. This server splits the work into five steps, checks every call, keeps each result short, calculates in code, and can only read.

## Quick start

It needs [uv](https://docs.astral.sh/uv/) and Git. uv fetches Python 3.12 or later if there is none.

```
uvx --from git+https://github.com/MUmairAB/ckan-reader-mcp ckan-reader-mcp --version
```

This builds the server and prints its version. Run it once before you set up a client: the first start can take longer than a client waits.

Then give it to an MCP client, which starts the server by itself. In Claude Code:

```
claude mcp add ckan-reader -- uvx --from git+https://github.com/MUmairAB/ckan-reader-mcp ckan-reader-mcp
```

Ask something like *How many drinking water sources in Toronto's parks are open?* Two clients were checked, Claude Code and VS Code with GitHub Copilot; [Clients](docs/clients.md) has the versions and dates, and how to set each one up. [The demo](docs/demo.md) goes from here to an answer you can check.

The server supports revision 2026-07-28 of the protocol, and clients that still open with `initialize`, up to revision 2025-11-25.

| Option | |
|---|---|
| `--portal NAME=ADDRESS` | adds another CKAN portal by the HTTPS address of its site |
| `--transport http` | serves on `http://127.0.0.1:8000/mcp`, for clients on this machine only; `--port` changes the port |
| `--snapshot DIRECTORY` | serves a recorded copy of a portal and contacts none; [one of Toronto's](docs/frozen-portal.md) is in this repository, in `eval/snapshot/toronto` |

## Tools

| | |
|---|---|
| `search_datasets` | finds datasets in the catalogue by words |
| `get_dataset` | reads what the catalogue says about one dataset, and lists its tables |
| `describe_table` | gives a table's columns, its number of rows and a few sample rows |
| `query_table` | reads or counts the rows that match filters or words |
| `aggregate_table` | calculates a count, sum, average, minimum or maximum over all matching rows, for the whole table or per group |

Asked how many drinking water sources in Toronto's parks are open, a model can search for the dataset, read its record, and look at the table. The column `Status` holds a number, and only the publisher's remark beside it says that 1 means open. So it counts the rows with that value: 30 of 802 in the copy recorded on 20 December 2026. The result names the dataset's page, its licence and the time it was read.

No tool changes anything on a portal. A result is at most 4,000 characters. It says so when a list in it is not complete, and a text that was cut ends in `…`. [The tool reference](docs/tools.md) has every parameter, with an example of each call and its result.

## Does it help?

A local model was asked 36 questions about Toronto's open data, three times each: with these five tools, and with the baseline. Everything else was the same. A question counts as answered if at least two of the three answers are correct.

| | Answered |
|---|---:|
| Designed tools | 31 of 36 |
| Passthrough baseline | 17 of 36 |
| No tools | 1 of 36 |

The difference is 14 questions, with a 95% interval from 6 to 21 (p = 0.003). The questions were held out: the tools were not adjusted on them.

Most of the difference comes from finding a row, counting and calculating, and calculating favours the five tools by construction. In the other three kinds of question the two were within one question of each other, and with questions that take two steps both did badly: 3 of 6 answered, against 2.

This is one 9-billion-parameter model on one laptop, with a recorded copy of one portal. The questions and the tools were made in the same project. Language models proposed the questions and reviewed them; no person has. A result shows at most 4,000 characters, which often cut the raw answers of the baseline.

[How the tools are evaluated](docs/evaluation.md) has the method, the limits and the runs before this one, and [the report](eval/reports/held-out.md) every question. The report is made from the recorded attempts, without a model:

```
uv run python -m eval.harness.report eval/results/qwen3.5-9b-*-held-out.jsonl --out eval/reports/held-out.md
```

## Architecture

[The architecture page](docs/architecture.md) describes the server in three views: how the code is divided, what runs while a question is answered, and where it runs. It also says what the server trusts, how that is enforced and tested, and why the tools look the way they do.

### Module View

![Module view: cli uses server, server uses tools, and tools use the domain modules aggregate, tables and catalog. These use upstream.ckan, which reads a portal through the Portal protocol that transport and frozen both provide. config and errors are at the bottom.](docs/images/architecture-module-view.png)

A module uses its own layer or one below, never one above. The MCP layer holds no logic about data, and the domain modules do not know about MCP. `ckan` is written for a protocol that a live and a recorded portal both provide, so the tests run the whole server without a network.

### Component & Connector View (Runtime)

![Component and connector view: an MCP client starts the server and talks to it over standard input and output, or calls a running one over loopback HTTP. Inside the process a call passes the MCP layer, the domain functions and the CKAN client of one portal. That client asks a live portal over HTTPS or, with --snapshot, a recorded copy in files.](docs/images/architecture-runtime-view.png)

The server is one process. A client starts it and talks to it over standard input and output, or calls a running one over HTTP on the same machine. The server contacts the configured portals and nothing else.

### Allocation View (Deployment)

![Allocation view: on your computer, the MCP client, uv with the built server in its cache, the server process and an optional recorded copy; on the internet, GitHub and PyPI for installing and the CKAN portals the server reads; kept apart, the evaluation with a local model.](docs/images/architecture-deployment-view.png)

Everything runs on your computer except the portals, and whatever model your client uses. The server needs no key and no configuration file, and writes no file.

## Limits

- **Text from a portal is not trustworthy.** A title or a cell can be written to read like an instruction to a model. The server shortens such text and keeps it in fields named for data. It cannot make it harmless.
- **Only tables can be read,** not PDF documents, maps or other files. Canada's catalogue had 6,491 tables for its 48,596 datasets on 20 December 2026.
- **Long texts are cut,** a description at 600 characters and a cell at 200, and no tool shows the rest. One of the 36 questions cannot be answered with the five tools for this reason.
- **A search in rows finds whole words.** On Toronto's portal `committee` does not find `committees`.
- **A calculation reads at most 100,000 rows.** With more it is refused, not estimated.
- **Data can be wrong or out of date.** The server shows what the portal has, and when it was asked.
- **HTTP is for this machine only.** There is no authentication, so the server refuses to serve on any other address. Proxies are not supported.

[Portals and limits](docs/upstream.md) has all of them, with what is sent to the portals.

## Development

```
git clone https://github.com/MUmairAB/ckan-reader-mcp
cd ckan-reader-mcp
uv run pytest
```

The tests need no network and no model, and the suite itself blocks connections to other machines. [CI](.github/workflows/ci.yml) runs them on Linux, macOS and Windows with Python 3.12 and 3.15.

## Licences

The code is under the [MIT licence](LICENSE).

The data is not. It belongs to the publishers of each portal and comes with their licences, which every result names. The recorded copy in `eval/snapshot/toronto` contains information licensed under the [Open Government Licence – Toronto](https://open.toronto.ca/open-data-licence/); its [notice](eval/snapshot/toronto/NOTICE.md) says what was left out. The recorded answers in `tests/fixtures` contain information licensed under that licence and under the [Open Government Licence – Canada](https://open.canada.ca/en/open-government-licence-canada). Neither government has reviewed or endorsed this project.
