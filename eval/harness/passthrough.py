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
EXAMPLE = (
    '{"action": "datastore_search", "params": {"resource_id": "ID of the table", '
    '"filters": {"COLUMN": "value"}, "fields": "COLUMN,OTHER COLUMN"}}'
)
DESCRIPTION = f"""\
Call one read action of the portal's CKAN API and get its raw JSON answer.

To answer a question, usually: find the dataset and its tables with package_search and fl, look at \
one row of a table with datastore_search to learn the column names, then ask datastore_search for \
the rows you need.

A whole call looks like this, with action beside params and not inside it:
{EXAMPLE}

Actions and their parameters:
- package_search finds datasets. q: words, most of which a dataset must contain, so use few. fq: \
a filter such as title:parks. rows and start: page size and offset. sort: such as \
"metadata_modified desc". fl: only these fields, such as "name,title,notes,res_name,res_url". \
facet.field: a list of fields to count values of.
- package_show gives one dataset's whole record, with its description, publisher, refresh rate \
and resources. id: the dataset's name or ID.
- datastore_search reads rows of a table. resource_id: the table, needed in every call. filters: \
an object from column name to exact value, or to a list of values. q: an object from column name \
to words, as one text and not a list, which finds the rows that have all these words, in any form, \
in that column. q can also be plain text, looked for in whole rows, but that misses many words the \
rows contain. fields: only these columns. sort: such as "COLUMN desc nulls last"; without "nulls \
last", desc puts empty values first. limit and offset: page size (100 if not given) and offset. \
distinct: true to drop repeated rows, but only within the page returned. records_format: objects, \
lists or csv; csv is the shortest. "total" in the answer is the number of all matching rows, also \
with limit 0, or with distinct the number of all different ones.
- datastore_info describes a table's columns. id: the table.
- resource_show gives one resource's record. id: the resource.
- package_list gives the names of all datasets. limit and offset.

A table is a resource whose record says "datastore_active": true, and its ID is the resource's \
"id". A "datastore_resource_id" may name a table that no longer exists. In res_url, the address of \
a table usually ends in /datastore/dump/ and the ID, but some of these tables cannot be read; for \
those the answer is "Page not found".

Answers are cut at {RESULT_CHARACTERS:,} characters, and whole records are often longer. Ask for \
few rows and only the fields you need."""
ARGUMENTS = ("action", "params")
MISPLACED = (
    "Not run: the tool takes action and params only, and every parameter of the action goes "
    "inside params. Found outside it:"
)
NO_ACTION = f"Not run: action is needed, beside params and not inside it, as in {EXAMPLE}"
NOT_AN_OBJECT = f"Not run: params must be an object of names and values, as in {EXAMPLE}"
# Parameters that take several names, which the API expects with commas between them.
NAME_LISTS = frozenset({"fields", "fl", "sort"})


def query_text(name: str, value: Any) -> str:
    """Write a parameter the way it stands in the address of a GET request."""
    if isinstance(value, str):
        return value
    if name in NAME_LISTS and isinstance(value, list):
        return ",".join(str(item) for item in value)
    return json.dumps(value, ensure_ascii=False)


def cut(text: str) -> str:
    """Cut a text to the size allowed, and say so at its end."""
    if len(text) <= RESULT_CHARACTERS:
        return text
    notice = (
        f"\n[Cut here. The whole answer has {len(text):,} characters; "
        f"at most {RESULT_CHARACTERS:,} are shown. Ask for fewer rows or fields.]"
    )
    return text[: RESULT_CHARACTERS - len(notice)] + notice


def _is_object(params: Any) -> bool:
    """Say whether the SDK can take this for the parameters: it also reads an object in a text."""
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except ValueError:
            return False
    return params is None or isinstance(params, dict)


class _PassthroughServer(MCPServer):
    """A server that says what is wrong with a call, as the designed server does.

    The SDK drops arguments that the tool does not have without a word. A model
    that writes the portal's parameters beside `params` would then get the
    answer to another question. What the SDK says of an argument that is missing
    or of the wrong kind does not tell a model how to put it right.
    """

    async def call_tool(
        self, name: str, arguments: dict[str, Any], context: Context[Any, Any] | None = None
    ) -> CallToolResult | InputRequiredResult:
        """Call the tool if its arguments are the ones it has."""
        if name != TOOL_NAME:
            raise unknown_tool(name, [TOOL_NAME])
        misplaced = [argument for argument in arguments if argument not in ARGUMENTS]
        if misplaced:
            raise ToolError(f"{MISPLACED} {', '.join(misplaced)}")
        if not isinstance(arguments.get("action"), str):
            raise ToolError(NO_ACTION)
        if not _is_object(arguments.get("params")):
            raise ToolError(NOT_AN_OBJECT)
        return await super().call_tool(name, arguments, context)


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
        text = cut(f"HTTP {reply.status}\n{body}" if is_error else body)
        return CallToolResult(content=[TextContent(type="text", text=text)], is_error=is_error)

    return server
