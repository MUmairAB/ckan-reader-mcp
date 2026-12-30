# Architecture

`ckan-reader-mcp` is one Python package that runs as one process on the user's own computer. It stands between a language model and an open-data portal, and trusts neither: a model may act on text it was shown, and a portal's data can hold any text.

This page describes the server as three structures, as *Documenting Software Architectures: Views and Beyond* by Paul Clements and others proposes:

- the [module structure](#module-structure): how the code is divided, and which part may use which;
- the [component-and-connector structure](#component-and-connector-structure): what runs while a question is answered, and how the parts talk;
- the [allocation structure](#allocation-structure): where the software runs, how the repository and the installed package are laid out, and which tests belong to which part.

After them come the [boundaries](#boundaries) the server keeps, the reasons [why the tools look like this](#why-the-tools-look-like-this), and [what was left out](#what-was-left-out).

## Overview

A call enters at the left as a message of the Model Context Protocol and leaves at the right as a request to a portal.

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

The live and the recorded portal have the same interface. So the tests, the evaluation and `--snapshot` run the whole server, unchanged, without a network.

## Module structure

### Decomposition

The package is in `src/ckan_reader_mcp/`. Everything about the portals' side is in its subpackage `upstream`.

| Module | What it does |
|---|---|
| `cli`, `__main__` | reads the command line, chooses the portals and the transport, runs the server, and ends it on Ctrl-C |
| `server` | builds the MCP server, and the application that serves it over HTTP on loopback |
| `tools` | registers five functions as tools with their descriptions and parameters, refuses unknown arguments, limits the time of a call, and turns errors into tool errors |
| `catalog` | searches datasets, and reads what the catalogue says about one |
| `tables` | describes a table, checks column names and filters against it, and reads rows |
| `aggregate` | reads every matching row and calculates one figure, or one for each group |
| `arguments` | checks IDs, numbers and words before anything is done with them |
| `bounds` | keeps a result within its size, and says when something was left out |
| `results` | defines what each tool returns |
| `portals` | opens the portals a server reads, live or recorded, and gives each a client |
| `upstream.ckan` | builds the requests of four read actions, and reads the answers into typed models |
| `upstream.payloads` | defines what a portal's answers must look like |
| `upstream.portal` | defines `Portal`, the one method a source of portal data has to offer |
| `upstream.transport` | is the live portal: GET requests to one host, with pace, retries and limits |
| `upstream.connection` | opens connections to public addresses only |
| `upstream.cache` | keeps a live portal's answers for a few minutes |
| `upstream.frozen` | is the recorded portal: a package that answers from a snapshot the way CKAN does |
| `upstream.snapshot` | reads the files of a recorded copy, and checks their hashes |
| `config` | lists the portals that may be read, and checks one that is added |
| `errors` | holds every message about a failed call |

The MCP layer (`server`, `tools`) holds no logic about data. The domain modules (`catalog`, `tables`, `aggregate` and their helpers) do not know about MCP. The portal modules do not know what an answer is for.

### Uses relation and layers

![Module view: cli uses server, server uses tools, and tools use the domain modules aggregate, tables and catalog. These use upstream.ckan, which reads a portal through the Portal protocol that transport and frozen both provide. config and errors are at the bottom.](images/architecture-module-view.png)

A module uses modules of its own layer or of a layer below, never of one above, and no module leads back to itself. The figure shows the main relations. This table has all of them:

| Module | Uses |
|---|---|
| `__main__` | `cli` |
| `cli` | `config`, `portals`, `server`, `upstream.snapshot` |
| `server` | `portals`, `tools` |
| `tools` | `aggregate`, `arguments`, `catalog`, `errors`, `portals`, `results`, `tables`, `upstream.ckan` |
| `aggregate` | `arguments`, `bounds`, `catalog`, `errors`, `results`, `tables`, `upstream.ckan` |
| `tables` | `arguments`, `bounds`, `catalog`, `errors`, `results`, `upstream.ckan`, `upstream.payloads` |
| `catalog` | `arguments`, `bounds`, `config`, `errors`, `results`, `upstream.ckan`, `upstream.payloads` |
| `arguments` | `errors` |
| `bounds` | `errors` |
| `results` | none |
| `portals` | `config`, `upstream.cache`, `upstream.ckan`, `upstream.frozen`, `upstream.snapshot`, `upstream.transport` |
| `upstream.ckan` | `config`, `errors`, `upstream.cache`, `upstream.payloads`, `upstream.portal` |
| `upstream.transport` | `config`, `errors`, `upstream.connection`, `upstream.portal` |
| `upstream.connection` | `errors` |
| `upstream.cache` | `upstream.portal` |
| `upstream.frozen` | `upstream.portal`, `upstream.snapshot` |
| `upstream.payloads`, `upstream.portal`, `upstream.snapshot` | none |
| `config`, `errors` | none |

`tests/test_architecture.py` reads the imports of the code. It compares them with this table and checks that none leads to a layer above.

`upstream.ckan` is written for the `Portal` protocol and imports neither the live nor the recorded portal. Only `portals` knows both, and puts one of them in place when the server starts.

Libraries are kept to one place each where that is possible. Only `server` and `tools` import the MCP SDK, only `cli` imports Uvicorn, and only `upstream.transport` and `upstream.connection` import the HTTP client. The package needs the official MCP SDK and what comes with it, and nothing else. The SDK is held to one minor series (`mcp>=2.4,<2.5`).

## Component-and-connector structure

![Component and connector view: an MCP client starts the server and talks to it over standard input and output, or calls a running one over loopback HTTP. Inside the process a call passes the MCP layer, the domain functions and the CKAN client of one portal. That client asks a live portal over HTTPS or, with --snapshot, a recorded copy in files.](images/architecture-runtime-view.png)

### Components

| Component | Runs as | Code |
|---|---|---|
| MCP client | an application of the user, such as Claude Code or VS Code; it runs the model or reaches it | not part of this project |
| Server | one process, started by the client over stdio, or by hand with `--transport http` | `cli.py`, `server.py` |
| Tools | five functions in that process | `tools.py`, `catalog.py`, `tables.py`, `aggregate.py` |
| CKAN client | one object for each portal, shared by all calls | `upstream/ckan.py` |
| Answer cache | one for each live portal, in memory only | `upstream/cache.py` |
| Live portal | one HTTP client for each portal, with connections and a pace of its own | `upstream/transport.py`, `upstream/connection.py` |
| Frozen portal | with `--snapshot`, in place of the live ones | `upstream/frozen/`, `upstream/snapshot.py` |
| CKAN portals | the City of Toronto's, the Government of Canada's, and any that is added | named in `config.py` or on the command line |

### Connectors

**Client to server, over stdio.** The default. The client starts the process and exchanges the protocol's JSON-RPC messages with it over standard input and output. Standard output carries nothing else; log lines go to standard error. The server ends when its input closes.

**Client to server, over HTTP.** With `--transport http`, Uvicorn serves one address, `/mcp`, on `127.0.0.1`, port 8000 unless another is given. Each request stands alone and is answered with plain JSON, so several clients can share a server. There is no authentication: the server binds to loopback only, and checks the `Host` and `Origin` headers so that a web page from elsewhere cannot call it. Another program on the same machine can.

**Domain functions to a portal.** A call in the same process. `CkanClient` was given something that offers `get(action, params)`, and does not know whether it is live. It turns a status other than 200 into an error, and reads the body into a Pydantic model. What does not fit the model is refused, without repeating it. A live portal's answer that could be read is kept for 5 minutes.

**Live portal to the internet.** HTTPS GET for four CKAN read actions, to the one host of that portal. The name is resolved first, all its addresses must be public, and the connection goes to an address that was checked, while the certificate is still verified against the name. At most 4 requests run at a time. No key, no cookie and no proxy is used. [Portals and limits](upstream.md) has every limit.

**Frozen portal to files.** The manifest and the catalogue are read at the start, and each table when it is first asked for. Every file is checked against its hash in the manifest. A table's ID is looked up in the manifest before it is used as a file name.

### Runtime scenarios

**Answering a question.** The model decides which tool comes next; the server never starts anything by itself. For this question the four calls lead to six requests.

```mermaid
sequenceDiagram
  actor U as User
  participant C as MCP client and its model
  participant S as ckan-reader-mcp
  participant P as Toronto's portal
  C->>S: Which tools are there?
  S-->>C: Five, with descriptions and parameters
  U->>C: How many drinking water sources in Toronto's parks are open?
  C->>S: search_datasets
  S->>P: package_search
  S-->>C: Datasets with their IDs
  C->>S: get_dataset
  S->>P: package_show
  S-->>C: The dataset's record and its tables
  C->>S: describe_table
  S->>P: resource_show, datastore_search, package_show
  S-->>C: Columns with the publisher's remarks: 1 means open
  C->>S: aggregate_table, count by Status
  S->>P: datastore_search
  S-->>C: Rows for each status, the dataset's page and its licence
  C-->>U: The number of open sources, with the page to check it
```

**One calculation, inside the server.** A figure is made from every matching row, or there is none.

```mermaid
sequenceDiagram
  participant C as MCP client
  participant M as tools.py
  participant A as aggregate.py
  participant K as CkanClient and its cache
  participant L as LivePortal
  C->>M: aggregate_table with its arguments
  M->>M: Refuse unknown arguments, start the time limit
  M->>A: The portal's client and the arguments
  A->>K: The table's record, its first rows, its dataset
  K-->>A: From the cache if read in the last 5 minutes
  A->>A: Check column names and filters against the table
  loop Until every matching row is read
    A->>K: The next rows, only the columns needed
    K->>L: get("datastore_search", ...)
    L->>L: Wait for a turn, check the address, send, retry if busy
    L-->>K: The answer, within its size limit
    K-->>A: Typed rows
  end
  A->>A: Calculate, count the rows left out, name the source
  A-->>M: A result within its size
  M-->>C: The result as JSON
```

A table with more rows than one calculation may read is refused after the first page. If the number of rows changes between two pages, nothing is calculated.

**A wrong argument.** A model that filters by a column the table does not have gets this answer, and can correct itself:

> filters: filter 1: this table has no column with that name. Call describe_table and copy the name exactly.

The message is the server's own. It repeats neither the wrong name nor text from the portal. If the table was looked at in the last 5 minutes, no request is sent.

**A busy portal.** After status 429, a server error or a dropped connection the request is sent again, at most twice and after a growing wait. If the portal asks for a longer wait than the server is ready for, the call ends, and after status 429 the model is told how long to wait.

## Allocation structure

### Deployment

![Allocation view: on the user's computer, the MCP client, uv with the built server in its cache, the server process and an optional recorded copy; on the internet, GitHub and PyPI for installing and the CKAN portals the server reads; kept apart, the evaluation with a local model.](images/architecture-deployment-view.png)

Everything this project provides runs on the user's computer. There is no hosted service, and the server needs no key, no account and no configuration file. It writes no file: answers are kept in memory and are gone when the process ends. A portal receives the search words, IDs, column names and filter values of a call. What a client sends to its model, results of the tools included, is up to the client.

`uvx` builds the server from GitHub, takes its libraries from PyPI, and keeps both in uv's cache. It asks GitHub at every start unless a commit is named ([Clients](clients.md#before-you-start)).

The evaluation is not part of the server. It asked a local model in Ollama the same questions under three conditions, with the frozen portal behind the tools, and needs no network ([How the tools are evaluated](evaluation.md)).

### Implementation and install structure

| Path | Contents |
|---|---|
| `src/ckan_reader_mcp/` | the package, the only part that is installed |
| `tests/` | the test suite; it needs no network and no model |
| `tests/fixtures/` | recorded answers of both portals |
| `eval/harness/` | the evaluation: the agent, the baseline, the scoring and the report |
| `eval/questions/` | the questions, their reference answers and the rubric |
| `eval/results/`, `eval/reports/` | the recorded attempts, and the reports made from them |
| `eval/snapshot/toronto/` | the recorded copy of Toronto's catalogue |
| `scripts/` | checks of the built archives, an installed server and the live portals, and the tool reference |
| `docs/` | this documentation |
| `.github/workflows/ci.yml` | the checks that run for every change |

The wheel holds the package with its metadata and licence. The source archive holds the package, the README, the licence and `pyproject.toml`. `scripts/check_dist.py` compares both with the files Git tracks. The command `ckan-reader-mcp` is `ckan_reader_mcp.cli:main`. `eval` and `scripts` import the package; the package imports neither.

CI runs the formatter, the linter, the type checker, the tests and the build on Linux, macOS and Windows with Python 3.12 and 3.15. A second job runs the tests of the protocol and the command line with the newest libraries that `pyproject.toml` allows, because an installed server gets those. A third installs from GitHub as the README says and asks the installed server the scripted questions; it runs only while the repository is public.

### Work assignment

The parts meet at typed models and at the `Portal` protocol, so most of them can change by themselves.

| Area | Code | Tests | Checked by hand |
|---|---|---|---|
| Command line and transports | `cli.py`, `server.py` | `tests/test_cli.py`, `tests/protocol/` | the clients in [Clients](clients.md) |
| Tools as a model sees them | `tools.py`, `errors.py`, `results.py` | `tests/protocol/test_tools.py`, `tests/test_tool_reference.py` | the evaluation, with a model |
| Reading and calculating | `catalog.py`, `tables.py`, `aggregate.py`, `arguments.py`, `bounds.py` | `tests/domain/`, `tests/test_bounds.py` | |
| Live portals | `config.py`, `portals.py`, `upstream/transport.py`, `upstream/connection.py`, `upstream/cache.py`, `upstream/ckan.py` | `tests/upstream/`, `tests/test_config.py`, `tests/test_portals.py` | `scripts/live_check.py` |
| Recorded portal | `upstream/frozen/`, `upstream/snapshot.py` | `tests/upstream/test_frozen_conformance.py`, `tests/upstream/test_snapshot.py` | |
| Evaluation | `eval/` | `tests/harness/`, `tests/test_reported_result.py` | the runs with a model |
| Documentation and packaging | `docs/`, `scripts/`, `pyproject.toml` | `tests/test_links.py`, `tests/test_documented_limits.py`, `tests/test_architecture.py`, `tests/test_check_dist.py` | |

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

## Verification status

The tests cover the boundaries above, both transports and both ways of connecting, on three operating systems. They use recorded answers, not live ones. Both live portals were asked through all five tools on 29 December 2026, by hand. Two clients were checked from a question to its answer, on macOS ([Clients](clients.md)). How much the tools help was measured with one model on one recorded portal ([How the tools are evaluated](evaluation.md)).
