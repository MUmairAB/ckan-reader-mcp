"""The five tools: their names, what a model is told about them, and how a call is answered.

The work is done by the functions in `catalog.py`, `tables.py` and
`aggregate.py`, which also check the values of arguments. So parameters are
taken as they come here. The schema a client sees states their types and
bounds, but the SDK does not enforce it: its own messages are long, and end in
a link to the validation library.
"""

from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Annotated, Any, Concatenate

import anyio
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ckan_reader_mcp import aggregate, arguments, catalog, tables
from ckan_reader_mcp.errors import PortalTimeoutError, ReaderError
from ckan_reader_mcp.portals import Clients
from ckan_reader_mcp.results import (
    Aggregate,
    DatasetDetail,
    DatasetSearch,
    RowResult,
    TableDescription,
)
from ckan_reader_mcp.upstream.ckan import CkanClient

# For one call, with every request it leads to.
CALL_SECONDS = 90.0
# Of the name of a tool or an argument, for repeating it in a message.
LONGEST_NAME = 40
# Of a whole number that is taken for a text, in bits. No ID or word is that long.
LARGEST_NUMBER = 64
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=True)

SEARCH_DATASETS = """\
Find datasets in an open-data portal's catalogue by words. Gives the dataset_id, title and a short \
summary of each match, best match first, and how many tables it has that can be queried, with the \
table_id if there is only one. Start here. Then call describe_table with that table_id, or \
get_dataset. Use few words: a dataset must contain most of them."""
GET_DATASET = """\
Read what the catalogue says about one dataset: its description, publisher, refresh rate, last \
refresh and licence, and the table_id and name of each table that can be queried. Questions about \
a dataset itself are answered here. For what is in a table, go on to describe_table."""
DESCRIBE_TABLE = """\
See what a table holds before you query it: its number of rows, the exact name and type of each \
column with the publisher's remark, and a few sample rows. query_table and aggregate_table need \
column names as they are given here."""
QUERY_TABLE = """\
Read rows of a table, or count them. filters select rows by the exact value of a column, search by \
words anywhere in a row, and a row must match all that is given. total in the result counts every \
matching row, so with limit 0 you only count. For the rows with the highest or lowest value, use \
sort_by. For a sum, an average or a count per value, use aggregate_table instead. notes in the \
result say what was left out."""
AGGREGATE_TABLE = f"""\
Calculate a figure from all matching rows of a table: the count, or the sum, average, minimum or \
maximum of a column. With group_by you get the figure for each value of another column, highest \
first; count with group_by shows which values occur most often, and group_count in the result says \
how many different ones there are. Figures are exact. Except for a plain count, more than \
{aggregate.SCAN_ROWS:,} matching rows are refused, so add filters for a larger table. notes in the \
result say which rows a figure does not cover."""


def _parameter(kind: str, description: str, **bounds: Any) -> Any:
    """Describe a parameter to clients without having the SDK check it.

    The whole schema is replaced, so that it is short and refers to nothing
    outside itself. An optional parameter without a default value would
    otherwise name null as one.
    """

    def restate(schema: dict[str, Any]) -> None:
        default = schema.get("default")
        schema.clear()
        schema.update(type=kind, description=description, **bounds)
        if default is not None:
            schema["default"] = default

    return Field(json_schema_extra=restate)


# The SDK reads a string sent for an `Any` parameter as JSON if it can. For
# these it takes the text itself, so that `null` can be looked for.
Text = str | None

DATASET_ID = _parameter("string", "A dataset_id from search_datasets.")
TABLE_ID = _parameter("string", "A table_id from search_datasets or get_dataset.")
FILTERS = _parameter(
    "object",
    "Column names, each with the exact value its cells must have, or with a list of such values.",
)


def _offset(items: str) -> Any:
    """Describe the parameter that turns to the next page of a list."""
    return _parameter(
        "integer", f"How many {items} to pass over. For the next page, use next_offset.", minimum=0
    )


def add_tools(server: MCPServer, clients: Clients) -> None:
    """Give a server the five tools over its portals, the first of which is the default."""
    default_portal = next(iter(clients))
    portal_choice = _parameter(
        "string",
        "The portal to ask: "
        + ", ".join(f"{key} ({client.settings.title})" for key, client in clients.items())
        + ".",
        enum=list(clients),
    )

    async def answer[**Given, Result](
        portal: Any,
        function: Callable[Concatenate[CkanClient, Given], Awaitable[Result]],
        *given: Given.args,
        **named: Given.kwargs,
    ) -> Result:
        """Call a function with a portal's client; what went wrong is told in its own words."""
        try:
            client = clients[arguments.one_of("portal", portal, list(clients))]
            with anyio.fail_after(CALL_SECONDS):
                return await function(client, *given, **named)
        except ReaderError as error:
            raise ToolError(str(error)) from None
        except TimeoutError:
            raise ToolError(str(PortalTimeoutError())) from None

    @server.tool(title="Search datasets", description=SEARCH_DATASETS, annotations=READ_ONLY)
    async def search_datasets(
        query: Annotated[Text, _parameter("string", "Words to look for.")],
        limit: Annotated[
            Any,
            _parameter(
                "integer", "How many matches to show.", minimum=1, maximum=catalog.MOST_DATASETS
            ),
        ] = catalog.DEFAULT_DATASETS,
        offset: Annotated[Any, _offset("matches")] = 0,
        portal: Annotated[Text, portal_choice] = default_portal,
    ) -> DatasetSearch:
        return await answer(portal, catalog.search_datasets, query, limit, offset)

    @server.tool(title="Get dataset", description=GET_DATASET, annotations=READ_ONLY)
    async def get_dataset(
        dataset_id: Annotated[Text, DATASET_ID],
        offset: Annotated[Any, _offset("tables")] = 0,
        portal: Annotated[Text, portal_choice] = default_portal,
    ) -> DatasetDetail:
        return await answer(portal, catalog.get_dataset, dataset_id, offset)

    @server.tool(title="Describe table", description=DESCRIBE_TABLE, annotations=READ_ONLY)
    async def describe_table(
        table_id: Annotated[Text, TABLE_ID],
        offset: Annotated[Any, _offset("columns")] = 0,
        portal: Annotated[Text, portal_choice] = default_portal,
    ) -> TableDescription:
        return await answer(portal, tables.describe_table, table_id, offset)

    @server.tool(title="Query table", description=QUERY_TABLE, annotations=READ_ONLY)
    async def query_table(
        table_id: Annotated[Text, TABLE_ID],
        filters: Annotated[Any, FILTERS] = None,
        search: Annotated[
            Text,
            _parameter(
                "string",
                "Whole words a row must contain, all of them. Words joined by a slash count as "
                "one word.",
            ),
        ] = None,
        columns: Annotated[
            Any,
            _parameter(
                "array",
                "The columns to show; all if not given. With fewer, more rows fit.",
                items={"type": "string"},
            ),
        ] = None,
        sort_by: Annotated[Text, _parameter("string", "A column to sort the rows by.")] = None,
        descending: Annotated[
            Any, _parameter("boolean", "Whether sort_by puts the highest value first.")
        ] = False,
        limit: Annotated[
            Any,
            _parameter(
                "integer",
                "How many rows to show; 0 only counts.",
                minimum=0,
                maximum=tables.MOST_ROWS,
            ),
        ] = tables.DEFAULT_ROWS,
        offset: Annotated[Any, _offset("rows")] = 0,
        portal: Annotated[Text, portal_choice] = default_portal,
    ) -> RowResult:
        return await answer(
            portal,
            tables.query_table,
            table_id,
            filters=filters,
            search=search,
            columns=columns,
            sort_by=sort_by,
            descending=descending,
            limit=limit,
            offset=offset,
        )

    @server.tool(title="Aggregate table", description=AGGREGATE_TABLE, annotations=READ_ONLY)
    async def aggregate_table(
        table_id: Annotated[Text, TABLE_ID],
        operation: Annotated[
            Text, _parameter("string", "What to calculate.", enum=list(aggregate.OPERATIONS))
        ],
        column: Annotated[
            Text,
            _parameter(
                "string",
                "The column to calculate with. count can do without one; with one, it counts only "
                "the rows that have a value there.",
            ),
        ] = None,
        group_by: Annotated[
            Text, _parameter("string", "A column; its values become the groups of the result.")
        ] = None,
        filters: Annotated[Any, FILTERS] = None,
        top: Annotated[
            Any,
            _parameter(
                "integer",
                "With group_by: how many groups to show.",
                minimum=1,
                maximum=aggregate.MOST_GROUPS,
            ),
        ] = aggregate.DEFAULT_GROUPS,
        offset: Annotated[Any, _offset("groups")] = 0,
        portal: Annotated[Text, portal_choice] = default_portal,
    ) -> Aggregate:
        return await answer(
            portal,
            aggregate.aggregate_table,
            table_id,
            operation,
            column=column,
            group_by=group_by,
            filters=filters,
            top=top,
            offset=offset,
        )


def _can_be_repeated(name: str) -> bool:
    """Say whether a message may repeat a name that a client made up.

    One that is no name could be any text, of any length.
    """
    return name.isidentifier() and len(name) <= LONGEST_NAME


def unknown_tool(name: str, tools: Iterable[str]) -> ToolError:
    """Return the refusal of a call to a tool the server does not have."""
    shown = f": {name}" if _can_be_repeated(name) else ""
    return ToolError(f"Unknown tool{shown}. This server has: {', '.join(tools)}.")


def usable_arguments(schema: Mapping[str, Any], given: Mapping[str, Any]) -> dict[str, Any]:
    """Return a call's arguments as its tool takes them, or refuse them.

    The SDK would drop an unknown argument without a word, and the model would
    take the answer for one to its question. An argument that is null counts as
    not given. A whole number sent for a text is taken as its digits.
    """
    known = schema["properties"]
    for name in given:
        if name not in known:
            shown = name if _can_be_repeated(name) else "one argument"
            raise ToolError(
                f"{shown}: this tool has no argument with that name. It takes {', '.join(known)}."
            )
    present = {name: value for name, value in given.items() if value is not None}
    for name in schema.get("required", ()):
        if name not in present:
            choices = known[name].get("enum")
            allowed = f" It must be one of: {', '.join(choices)}." if choices else ""
            raise ToolError(f"{name}: is needed. {known[name]['description']}{allowed}")
    for name, value in present.items():
        if known[name]["type"] == "string" and not isinstance(value, str):
            if type(value) is not int or value.bit_length() > LARGEST_NUMBER:
                raise ToolError(f"{name}: must be text.")
            present[name] = str(value)
    return present
