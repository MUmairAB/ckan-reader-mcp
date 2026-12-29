# Clients

A client is listed here only after a question was answered in it from start to end. Others should work if they speak the Model Context Protocol, but that has not been checked.

| Client | Version | Date | System | Transport | Protocol revision | Portal |
|---|---|---|---|---|---|---|
| Claude Code | 2.1.356 | 29 December 2026 | macOS 26.7.3 | stdio | 2026-07-28 | Toronto, live |
| Claude Code | 2.1.356 | 29 December 2026 | macOS 26.7.3 | HTTP | 2026-07-28 | Toronto, recorded copy |
| VS Code with GitHub Copilot | 1.149.0 | 29 December 2026 | macOS 26.7.3 | stdio | not measured | Toronto, live |
| VS Code with GitHub Copilot | 1.149.0 | 29 December 2026 | macOS 26.7.3 | HTTP | not measured | Toronto, recorded copy |

The question was: *How many drinking water sources in Toronto's parks are open, and how many are there in all? Cite the dataset's page.* The right answer was 25 of 802 on the live portal and 30 of 802 in the copy recorded on 20 December 2026. All four checks gave it and named the dataset's page. The server was installed from this repository on GitHub with the settings below.

- **Claude Code**, with the model Claude Haiku 5.5, made four calls each time: `search_datasets`, `get_dataset`, `describe_table` and `aggregate_table`. The questions were asked with `claude -p`, and the server's tools had been allowed before. In a conversation, Claude Code asks before it uses a tool for the first time.
- **VS Code**, where Copilot chose the model `mai-code-2-flash` by itself, made seven calls each time, to the same four tools. On the live portal one of them gave the dataset's ID where a table's belongs; the server refused it, and the next call was right. VS Code asked before every call, and each was allowed by hand.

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

## VS Code with GitHub Copilot

Put a file named `.mcp.json` in the folder you open in VS Code. Over stdio, VS Code starts the server itself:

```json
{
  "mcpServers": {
    "ckan-reader": {
      "type": "stdio",
      "command": "uvx",
      "args": ["--from", "git+https://github.com/MUmairAB/ckan-reader-mcp", "ckan-reader-mcp"]
    }
  }
}
```

Over HTTP, start the server first, as for Claude Code, and leave it running:

```json
{
  "mcpServers": {
    "ckan-reader": {
      "type": "http",
      "url": "http://127.0.0.1:8000/mcp"
    }
  }
}
```

Then ask in the chat view, in agent mode. The command `MCP: List Servers` shows whether the server runs, and its output.

Two things come from VS Code's documentation, read on 29 December 2026, and were not tried here. The same settings in `~/.copilot/mcp-config.json` hold for every folder. The older file `.vscode/mcp.json`, which has `servers` in place of `mcpServers`, is to be removed in February 2027.
