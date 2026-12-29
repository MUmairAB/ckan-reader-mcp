"""Write the tool reference from what the server tells its clients.

Usage: python -m scripts.tool_reference

The descriptions and parameters come from the server's own listing, and the
examples are real calls answered from the recorded portal, so neither can say
anything else than the server does. The introduction is written by hand. A test
compares `docs/tools.md` with what this command writes.
"""

import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import anyio
from mcp import Client
from mcp.types import CallToolResult, TextContent, Tool

from ckan_reader_mcp.config import BUILT_IN_PORTALS
from ckan_reader_mcp.portals import live_clients, snapshot_clients
from ckan_reader_mcp.server import build_server

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PAGE = PROJECT_ROOT / "docs" / "tools.md"
SNAPSHOT = PROJECT_ROOT / "eval" / "snapshot" / "toronto"

QUESTION = "How many drinking water sources in Toronto's parks are open, and of which kinds?"
DATASET = "parks-drinking-fountains"
TABLE = "446a7745-78fb-4e37-b6c8-71f9967e09eb"
# One call of each tool, in the order a model needs them for the question.
EXAMPLES: Mapping[str, dict[str, Any]] = {
    "search_datasets": {"query": "parks drinking water", "limit": 2},
    "get_dataset": {"dataset_id": DATASET},
    "describe_table": {"table_id": TABLE},
    "query_table": {
        "table_id": TABLE,
        "filters": {"Status": "1"},
        "columns": ["LOCATION", "TYPE", "Status"],
        "limit": 2,
    },
    "aggregate_table": {
        "table_id": TABLE,
        "operation": "count",
        "group_by": "TYPE",
        "filters": {"Status": "1"},
    },
}
# Calls that are refused, to show what a model is told.
REFUSED: tuple[tuple[str, dict[str, Any]], ...] = (
    ("describe_table", {"table_id": "Parks Drinking Fountains"}),
    ("query_table", {"table_id": TABLE, "filters": {"Open": "1"}}),
    ("aggregate_table", {"table_id": TABLE, "operation": "median"}),
)

INTRODUCTION = f"""\
# Tool reference

`scripts/tool_reference.py` writes this page from the server's own listing, and a test fails when \
the two differ. The quoted text is what a model reads.

Every tool only reads, and is marked so (`readOnlyHint`). The mark is a hint that anyone could \
set; [Architecture](architecture.md#boundaries) says what enforces it and which tests show it.

The examples answer one question from [the recorded portal](frozen-portal.md): *{QUESTION}* Each \
result is sent as structured content and, for clients that show only text, as the same JSON in a \
text block.

What all results have in common:

- `notes` holds sentences the server wrote, such as what was left out. Text in the other fields, \
apart from `source`, is the portal's. It can say anything, even something that reads like an \
instruction.
- `source` says where the data comes from, under which licence, and when it was retrieved. The \
dataset's ID in it is the portal's too, and so is the name of a licence that the server does not \
know. The example of `get_dataset` shows all of `source`; the others leave it out.
- `next_offset` is a number if not everything was shown, and otherwise null. Passed as `offset`, \
it gives the next page.

[Limits of a result](upstream.md#limits-of-a-result) has the sizes."""


def bounds(schema: Mapping[str, Any]) -> str:
    """Say which values a parameter takes and what it is if it is not given."""
    said = [schema["type"]]
    if "enum" in schema:
        said.append("one of " + ", ".join(f"`{choice}`" for choice in schema["enum"]))
    if "minimum" in schema:
        most = f" to {schema['maximum']}" if "maximum" in schema else " or more"
        said.append(f"{schema['minimum']}{most}")
    if "default" in schema:
        said.append(f"default `{json.dumps(schema['default'])}`")
    return ", ".join(said)


def parameters(tool: Tool) -> str:
    """Return a table of what a tool takes."""
    required = tool.input_schema.get("required", [])
    rows = [
        f"| `{name}`{' (required)' if name in required else ''} | {bounds(schema)} "
        f"| {schema['description']} |"
        for name, schema in tool.input_schema["properties"].items()
    ]
    return "\n".join(["| Parameter | Values | Description |", "|---|---|---|", *rows])


def text_of(result: CallToolResult) -> str:
    """Return the text block of a result."""
    (block,) = result.content
    if not isinstance(block, TextContent):
        raise TypeError("a tool answered with something else than text")
    return block.text


def as_lines(answer: Mapping[str, Any]) -> str:
    """Write a result with one field, and one item of a list, to a line."""
    fields = []
    for name, value in answer.items():
        shown = json.dumps(value, ensure_ascii=False)
        if isinstance(value, list) and value:
            items = ",\n".join(f"    {json.dumps(item, ensure_ascii=False)}" for item in value)
            shown = f"[\n{items}\n  ]"
        fields.append(f'  "{name}": {shown}')
    return "{\n" + ",\n".join(fields) + "\n}"


def as_code(name: str, arguments: Mapping[str, Any]) -> str:
    """Write a call the way a client sends it."""
    return json.dumps({"name": name, "arguments": arguments}, ensure_ascii=False)


def example(tool: Tool, result: CallToolResult) -> str:
    """Show a call and what comes back."""
    answer = json.loads(text_of(result))
    if tool.name != "get_dataset":
        del answer["source"]
    return (
        f"```json\n{as_code(tool.name, EXAMPLES[tool.name])}\n```\n\n"
        f"```json\n{as_lines(answer)}\n```"
    )


async def reference() -> str:
    """Return the whole page as Markdown."""
    async with live_clients(BUILT_IN_PORTALS) as clients, Client(build_server(clients)) as client:
        listed = (await client.list_tools()).tools
    sections = [INTRODUCTION]
    async with Client(build_server(snapshot_clients(SNAPSHOT))) as recorded:
        for tool in listed:
            result = await recorded.call_tool(tool.name, EXAMPLES[tool.name])
            sections += [
                f"## `{tool.name}`",
                f"> {tool.description}",
                parameters(tool),
                example(tool, result),
            ]
        refusals = [
            f"```json\n{as_code(name, arguments)}\n```\n\n"
            f"> {text_of(await recorded.call_tool(name, arguments))}"
            for name, arguments in REFUSED
        ]
    sections += [
        "## When a call is refused",
        "A failed call comes back as a tool error that says what to change, so that a model can "
        "correct itself. It never repeats text from the portal.",
        *refusals,
    ]
    return "\n\n".join(sections) + "\n"


def main() -> int:
    """Write the page."""
    PAGE.write_text(anyio.run(reference), encoding="utf-8", newline="\n")
    print(f"written to {PAGE.relative_to(PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
