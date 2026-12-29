# Architecture

`ckan-reader-mcp` stands between a language model and an open-data portal. Neither side is trusted: a model may act on text it was shown, and a portal's data can hold any text. This page says how the server is built, what it does at each of the two sides, and why its tools look the way they do.

## Layers

```mermaid
flowchart LR
    client["MCP client<br/>and its model"] -- "stdio, or HTTP<br/>on loopback" --> mcp
    subgraph server["ckan-reader-mcp"]
        mcp["MCP layer<br/>server.py, tools.py"] --> domain["Domain functions<br/>catalog.py, tables.py,<br/>aggregate.py"]
        domain --> ckan["Typed CKAN calls<br/>upstream/ckan.py"]
        ckan --> live["Live portal<br/>upstream/transport.py"]
        ckan --> frozen["Frozen portal<br/>upstream/frozen/"]
    end
    live -- "HTTPS GET" --> portals["Configured portals"]
    frozen --> snapshot["Recorded copy<br/>on disk"]
```

| Layer | What it does | What it does not do |
|---|---|---|
| MCP layer | registers five functions as tools, refuses unknown arguments, turns errors into tool errors | contain any logic about data |
| Domain functions | check arguments against a table's real columns, read, calculate, and keep a result within its size | know about MCP |
| Typed CKAN calls | build the requests of four read actions, and read the answers into Pydantic models | decide what a model sees |
| Portal | answers one action: a live one over HTTPS, or a recorded one from files | know what the answer is for |

The live and the recorded portal have the same interface (`upstream/portal.py`). So the tests, the evaluation and `--snapshot` run the whole server, unchanged, without a network.

The package needs the official MCP SDK and what comes with it, and nothing else. The SDK is held to one minor series (`mcp>=2.4,<2.5`).

## Boundaries

Each has tests that try to cross it.

| Boundary | How it is kept | Tests |
|---|---|---|
| Only reads | Four CKAN read actions can be sent, all by GET; any other is refused before it is sent. The server writes no file and starts no program. | `tests/upstream/test_transport.py`, `tests/protocol/test_side_effects.py` |
| Only configured portals | The list is fixed at the start. A tool chooses a portal by name, and no tool takes an address. A redirect to another host is refused. | `tests/upstream/test_transport.py`, `tests/test_config.py` |
| Only public addresses | A host name is resolved first, every address it has must be public, and the connection goes to an address that was checked. | `tests/upstream/test_connection.py` |
| Arguments from a model | IDs must have the form of an ID, numbers stay within bounds, and column names must be the table's. An argument the tool does not have is refused, where the SDK would drop it silently. | `tests/protocol/test_tools.py`, `tests/domain/test_tables.py` |
| Text from a portal | It is shortened and put only into fields named for data. Invisible characters are taken out of titles, descriptions and remarks, but not out of cells and column names, because a filter needs their exact value. Tool descriptions, notes and errors never contain it. | `tests/domain/test_untrusted_text.py` |
| Size and time | A result is at most 4,000 characters, an answer of a portal at most 10 MiB, and a call takes at most 90 seconds. | `tests/upstream/test_transport.py`, `tests/domain/`, `tests/protocol/test_tools.py` |
| Local HTTP | It binds to loopback only and checks the `Host` and `Origin` headers, because it has no authentication. | `tests/protocol/test_http_transport.py`, `tests/protocol/test_http_command.py` |
| Standard output | Over stdio it carries protocol messages only. Log lines go to standard error, and by default they hold no request text except a refused `Host` or `Origin` header. | `tests/protocol/test_stdio_transport.py` |

**What this does not do.** It does not make a portal's text harmless. A title that says "ignore your instructions" reaches the model, shortened and in a field for data, and what the model makes of it is up to the model and its client. [Portals and limits](upstream.md) has every limit in numbers, and those that are known and not solved.

## Why the tools look like this

A CKAN portal has an API of its own, and the simplest server would pass it on. [The evaluation](evaluation.md) compares the two, and that is what these decisions are measured by.

**Five tools, one for each step.** Answering a question takes the same steps each time: find a dataset, see which tables it has, see what a table holds, then read rows or calculate. Each tool returns what the next one needs, and its description names it.

**Columns are shown before they are used.** `describe_table` gives the exact names and types with a few rows. A call that names a column the table does not have is refused, with the advice to look there.

**Calculating is a tool.** The row search of the portals cannot add up or average, and neither built-in portal offers CKAN's SQL action. A model would have to read all rows to add them up, and a large table does not fit into its context. `aggregate_table` reads every matching row and calculates in code. If there are more than 100,000, it refuses: a figure is exact or there is none.

**Little is returned, and what is missing is named.** Raw records are long, and a model has limited room. A result holds the fields that help with the next step. `total` counts everything that matched, `next_offset` leads to what was left out, and a text that was cut ends in `…`.

**An error says what to do next.** It names the argument, what was wrong with it, and often the tool that helps. It repeats neither the value nor text from the portal.

**Traps in the data are pointed out.** Numbers stored as text sort as text. On Toronto's portal `committee` does not find `committees`. A filter with a date finds nothing in a column with times. `notes` warns of such a trap when nothing was found, or when the rows the server has seen show it.

**Every result says where it comes from.** `source` has the dataset's page, the licence, the attribution statement and the time. The address of the page is built from the server's own configuration, not taken from the portal.

What was tried and taken back: search results once gave the ID of a dataset's only table, to save a step. The model read the dataset's record all the same, so the shorter result came back ([development runs](evaluation.md#development-runs)).

## What was left out

- **Writing.** No tool changes anything, and none will ask for a portal key.
- **Resources and prompts.** Clients support them unevenly, and none of the steps needs one.
- **SQL and free-form queries.** They would have to be parsed and restricted, and the built-in portals do not offer them.
- **Files.** PDF documents, maps and spreadsheets that a portal does not serve as a table are counted in the result and not read.
- **Use over a network.** There is no authentication, so the HTTP transport stays on the machine it runs on.

## Protocol

The server is built on the official Python SDK and supports revision 2026-07-28 of the Model Context Protocol. Clients that still open with `initialize` are served up to revision 2025-11-25. The tests connect in both ways, in process, over stdio and over HTTP (`tests/protocol/test_server_connections.py`).
