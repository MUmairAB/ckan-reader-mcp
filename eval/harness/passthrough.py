"""The baseline the designed tools are compared with: the portal's API as one tool.

It does what a thin server over an API does. The model names an action and its
parameters and gets the portal's raw JSON back, cut at the size every
condition is held to. The description is written with the same care as those of
the designed tools, and says what a model needs to know to get far with it.

Nothing here is part of the published server. The portal behind it is the
frozen one, which answers read actions only.
"""

import json
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, InputRequiredResult, TextContent, ToolAnnotations
from pydantic import Field

from ckan_reader_mcp.tools import unknown_tool
from ckan_reader_mcp.upstream.portal import Portal
from eval.harness.agent import RESULT_CHARACTERS

TOOL_NAME = "ckan_api"
FIND_TABLES = (
    '{"action": "package_search", "params": {"q": "SEARCH WORDS", '
    '"fl": "name,title,res_name,res_url", "rows": 3}}'
)
LOOK_AT_A_ROW = (
    '{"action": "datastore_search", "params": {"resource_id": "ID of the table", "limit": 1}}'
)
EXAMPLE = (
    '{"action": "datastore_search", "params": {"resource_id": "ID of the table", '
    '"filters": {"COLUMN": "value"}, "fields": "COLUMN,OTHER COLUMN"}}'
)
DESCRIPTION = f"""\
Call one read action of the portal's CKAN API and get its raw JSON answer.

To answer a question, usually find the dataset and the addresses of its tables:
{FIND_TABLES}
then look at one row of a table to learn the column names:
{LOOK_AT_A_ROW}
and then ask for the rows you need:
{EXAMPLE}
Each of these is a whole call, with action beside params and not inside it.

Actions and their parameters:
- package_search finds datasets. q: words, most of which a dataset must contain, so use few, and \
no colon, which would make the word before it the name of a field. fq: \
a filter such as title:parks. rows and start: page size and offset. sort: such as \
"metadata_modified desc". fl: only these fields, such as "name,title,notes,res_name,res_url"; \
without it whole records come, which are often cut before they show a table. facet.field: a list \
of fields to count values of.
- package_show gives one dataset's whole record, with its description, publisher, refresh rate \
and resources. id: the dataset's name or ID.
- datastore_search reads rows of a table. resource_id: the table, needed in every call. filters: \
an object from column name to exact value, upper and lower case included, or to a list of values. \
q: words that a row must all have. As plain text it looks in whole rows; always give language: \
"simple" with that, or it misses many words the rows contain. As an object from column name to \
words, as one text and not a list, it looks in that column, and also finds other forms of the \
words, such as the plural. Without language: "simple", common words such as no, other or all and \
some single letters are ignored, and a search for them alone finds nothing; with it, only the \
words as written are found. fields: only these columns. sort: such as "COLUMN desc nulls last"; \
without "nulls last", desc puts empty values first. A column of type text sorts as text even if it \
holds numbers, so the largest number does not come first. limit and offset: page size (100 if not \
given) and offset. distinct: true to drop repeated rows, but only within the page returned. \
records_format: objects, lists or csv; csv is usually the shortest, but has no header, and its \
values stand in the order of fields. "total" is the number of all matching rows, or with distinct \
the number of all different ones. It stands at the end and is lost when the answer is cut, so ask \
for a count with limit 0.
- datastore_info describes a table's columns. id: the table.
- resource_show gives one resource's record. id: the resource.
- package_list gives the names of all datasets. limit and offset.

In res_url, the address of a table usually ends in /datastore/dump/ and the table's ID. In a whole \
record, a table is a resource with "datastore_active": true, and its ID is the resource's "id"; a \
"datastore_resource_id" may name a table that no longer exists. For a table, "Page not found" \
means that none has this ID or that it cannot be read. Asking again does not help: look in res_url \
for another table of the dataset.

Answers are cut at {RESULT_CHARACTERS:,} characters, and whole records are often longer. Ask for \
few rows and only the fields you need."""
GIVEN_TWICE = "Not run: given both inside params and beside it, with different values:"
NO_ACTION = f"Not run: action is needed, beside params and not inside it, as in {EXAMPLE}"
NOT_AN_OBJECT = f"Not run: params must be an object of names and values, as in {EXAMPLE}"
# What to do about an answer that was cut, by action.
SHORTER = {
    "datastore_search": "Ask for fewer rows or fields. For the total, ask with limit 0.",
    "package_search": "Ask for fewer rows, or for only the fields you need with fl.",
    "package_show": "For the tables of this dataset, call package_search with "
    '{"fq": "name:NAME OF THE DATASET", "fl": "name,title,res_name,res_url"}.',
}
# Parameters that take several names, which the API expects with commas between them.
NAME_LISTS = frozenset({"fields", "fl", "sort"})


def query_text(name: str, value: Any) -> str:
    """Write a parameter the way it stands in the address of a GET request."""
    if isinstance(value, str):
        return value
    if name in NAME_LISTS and isinstance(value, list):
        return ",".join(str(item) for item in value)
    return json.dumps(value, ensure_ascii=False)


def cut(text: str, action: str) -> str:
    """Cut a text to the size allowed, and say at its end how to get what is missing."""
    if len(text) <= RESULT_CHARACTERS:
        return text
    advice = SHORTER.get(action, "Ask for less.")
    notice = (
        f"\n[Cut here. The whole answer has {len(text):,} characters; "
        f"at most {RESULT_CHARACTERS:,} are shown. {advice}]"
    )
    return text[: RESULT_CHARACTERS - len(notice)] + notice


def in_place(arguments: dict[str, Any]) -> dict[str, Any]:
    """Return a call's arguments where the tool takes them, if they can be read in one way only.

    A model often writes the action inside `params`, a parameter beside it, or a
    whole call inside it. No action has a parameter of the name action or params,
    so it is clear what is meant. The object may also come as JSON text, as the
    SDK allows.
    """
    given: dict[str, Any] = {}
    level: Any = arguments
    while level is not None:
        if not isinstance(level, dict):
            raise ToolError(NOT_AN_OBJECT)
        here = {
            name: value for name, value in level.items() if name != "params" and value is not None
        }
        if twice := [name for name, value in here.items() if given.get(name, value) != value]:
            raise ToolError(f"{GIVEN_TWICE} {', '.join(twice)}")
        given = here | given
        level = level.get("params")
        if isinstance(level, str):
            try:
                level = json.loads(level)
            except ValueError:
                raise ToolError(NOT_AN_OBJECT) from None
    action = given.pop("action", None)
    if not isinstance(action, str):
        raise ToolError(NO_ACTION)
    return {"action": action, "params": given}


class _PassthroughServer(MCPServer):
    """A server that takes a call whose meaning is clear, and says what is wrong with any other.

    The SDK drops arguments that the tool does not have without a word. A model
    that writes the portal's parameters beside `params` would then get the
    answer to another question. What the SDK says of an argument that is missing
    or of the wrong kind does not tell a model how to put it right.
    """

    async def call_tool(
        self, name: str, arguments: dict[str, Any], context: Context[Any, Any] | None = None
    ) -> CallToolResult | InputRequiredResult:
        """Call the tool with its arguments put in their places."""
        if name != TOOL_NAME:
            raise unknown_tool(name, [TOOL_NAME])
        return await super().call_tool(name, in_place(arguments), context)


def build_passthrough_server(portal: Portal) -> MCPServer:
    """Create the baseline server over a portal."""
    server = _PassthroughServer("ckan-passthrough", log_level=None)

    @server.tool(
        name=TOOL_NAME,
        description=DESCRIPTION,
        annotations=ToolAnnotations(read_only_hint=True),
        structured_output=False,
    )
    async def ckan_api(
        action: Annotated[str, Field(description="The action, such as package_search.")],
        params: Annotated[
            dict[str, Any] | None, Field(description="The action's parameters by name.")
        ] = None,
    ) -> CallToolResult:
        sent = {
            name: query_text(name, value)
            for name, value in (params or {}).items()
            if value is not None
        }
        reply = await portal.get(action, sent)
        body = reply.body.decode()
        is_error = reply.status != 200
        text = cut(f"HTTP {reply.status}\n{body}" if is_error else body, action)
        return CallToolResult(content=[TextContent(type="text", text=text)], is_error=is_error)

    return server
