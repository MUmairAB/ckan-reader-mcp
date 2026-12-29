# Clients

A client is listed here only after a question was answered in it from start to end. Others should work if they speak the Model Context Protocol, but that has not been checked.

| Client | Version | Date | System | Transport | Protocol revision | Portal |
|---|---|---|---|---|---|---|
| Claude Code | 2.1.356 | 29 December 2026 | macOS 26.7.3 | stdio | 2026-07-28 | Toronto, live |
| Claude Code | 2.1.356 | 29 December 2026 | macOS 26.7.3 | HTTP | 2026-07-28 | Toronto, recorded copy |

The question was: *How many drinking water sources in Toronto's parks are open, and how many are there in all? Cite the dataset's page.* In both checks the model, Claude Haiku 5.5, made four calls: `search_datasets`, `get_dataset`, `describe_table` and `aggregate_table`. Its answer was that of the last result, 25 of 802 on the live portal and 30 of 802 in the copy recorded on 20 December 2026, and it named the dataset's page and licence. The server was installed from this repository on GitHub with the commands below.

The questions were asked with `claude -p`, and the server's tools had been allowed before. In a conversation, Claude Code asks before it uses a tool for the first time.

## Before you start

Run the server once in a terminal. The first start fetches and builds it, which can take longer than a client waits:

```
uvx --from git+https://github.com/MUmairAB/ckan-reader-mcp ckan-reader-mcp --version
```

A client with a window of its own may not find `uvx`, because it does not read the settings of your terminal. Give it the full path then, which `which uvx` prints (on Windows, `where uvx`).

## Claude Code

Over stdio, Claude Code starts the server itself:

```
claude mcp add ckan-reader -- uvx --from git+https://github.com/MUmairAB/ckan-reader-mcp ckan-reader-mcp
```

This adds it for the current directory; `--scope user` adds it for all. `claude mcp get ckan-reader` says whether it is connected.

Over HTTP, start the server first and leave it running:

```
uvx --from git+https://github.com/MUmairAB/ckan-reader-mcp ckan-reader-mcp --transport http
```

```
claude mcp add --transport http ckan-reader http://127.0.0.1:8000/mcp
```
