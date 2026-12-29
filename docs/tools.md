# Tool reference

`scripts/tool_reference.py` writes this page from the server's own listing, and a test fails when the two differ. The quoted text is what a model reads.

Every tool only reads, and is marked so (`readOnlyHint`). The mark is a hint that anyone could set; [Architecture](architecture.md#boundaries) says what enforces it and which tests show it.

The examples answer one question from [the recorded portal](frozen-portal.md): *Which of Toronto's civic centres has issued the most marriage licences?* Each result is sent as structured content and, for clients that show only text, as the same JSON in a text block.

What all results have in common:

- `notes` holds sentences the server wrote, such as what was left out. Text in the other fields, apart from `source`, is the portal's. It can say anything, even something that reads like an instruction.
- `source` says where the data comes from, under which licence, and when it was retrieved. It is shown in full in the example of `get_dataset` and left out of the others.
- `next_offset` is a number if not everything was shown, and otherwise null. Passed as `offset`, it gives the next page.

[Limits of a result](upstream.md#limits-of-a-result) has the sizes.

## `search_datasets`

> Find datasets in an open-data portal's catalogue by words. Gives the dataset_id, title and a short summary of each match, best match first, and how many tables it has that can be queried. Start here, then call get_dataset. Use few words: a dataset must contain most of them.

| Parameter | Values | Description |
|---|---|---|
| `query` (required) | string | Words to look for. |
| `limit` | integer, 1 to 10, default `5` | How many matches to show. |
| `offset` | integer, 0 or more, default `0` | How many matches to pass over. For the next page, use next_offset. |
| `portal` | string, one of `toronto`, `canada`, default `"toronto"` | The portal to ask: toronto (City of Toronto Open Data), canada (Government of Canada Open Data). |

```json
{"name": "search_datasets", "arguments": {"query": "marriage licence statistics", "limit": 1}}
```

```json
{
  "total": 8,
  "datasets": [
    {
      "dataset_id": "marriage-licence-statistics",
      "title": "Marriage Licence Statistics",
      "summary": "This dataset captures statistical information about marriage licences issued by the City of Toronto.",
      "tables": 2
    }
  ],
  "next_offset": 1,
  "notes": [
    "1 of 8 matches shown. For more, call again with offset 1, or use more specific words."
  ]
}
```

## `get_dataset`

> Read what the catalogue says about one dataset: its description, publisher, refresh rate, last refresh and licence, and the table_id and name of each table that can be queried. Questions about a dataset itself are answered here. For what is in a table, go on to describe_table.

| Parameter | Values | Description |
|---|---|---|
| `dataset_id` (required) | string | A dataset_id from search_datasets. |
| `offset` | integer, 0 or more, default `0` | How many tables to pass over. For the next page, use next_offset. |
| `portal` | string, one of `toronto`, `canada`, default `"toronto"` | The portal to ask: toronto (City of Toronto Open Data), canada (Government of Canada Open Data). |

```json
{"name": "get_dataset", "arguments": {"dataset_id": "marriage-licence-statistics"}}
```

```json
{
  "dataset_id": "marriage-licence-statistics",
  "title": "Marriage Licence Statistics",
  "description": "The dataset is created in support of the Marriage Act and the Vital Statistics Act, both of which are Provincial legislations. The dataset also supports the City's operational requirements and business functions. See readme file",
  "publisher": "City of Toronto",
  "owner_division": "City Clerk's Office",
  "owner_section": null,
  "owner_unit": null,
  "refresh_rate": "Monthly",
  "last_refreshed": "2026-12-01 07:26:06.050881",
  "is_retired": false,
  "tables": [
    {
      "table_id": "4d985c1d-9c7e-4f74-9864-73214f45eb4a",
      "name": "Marriage Licence Statistics Data"
    },
    {
      "table_id": "d7099c91-5268-410c-9664-f3bdcb832f44",
      "name": "Marriage Licence Statistics"
    }
  ],
  "next_offset": null,
  "other_files": 6,
  "notes": [],
  "source": {
    "portal": "City of Toronto Open Data",
    "dataset_id": "marriage-licence-statistics",
    "page": "https://open.toronto.ca/dataset/marriage-licence-statistics/",
    "licence": "Open Government Licence – Toronto",
    "licence_url": "https://open.toronto.ca/open-data-licence/",
    "attribution": "Contains information licensed under the Open Government Licence – Toronto.",
    "retrieved_at": "2026-12-20T14:56:48Z"
  }
}
```

## `describe_table`

> See what a table holds before you query it: its number of rows, the exact name and type of each column with the publisher's remark, and a few sample rows. query_table and aggregate_table need column names as they are given here.

| Parameter | Values | Description |
|---|---|---|
| `table_id` (required) | string | A table_id from get_dataset. |
| `offset` | integer, 0 or more, default `0` | How many columns to pass over. For the next page, use next_offset. |
| `portal` | string, one of `toronto`, `canada`, default `"toronto"` | The portal to ask: toronto (City of Toronto Open Data), canada (Government of Canada Open Data). |

```json
{"name": "describe_table", "arguments": {"table_id": "4d985c1d-9c7e-4f74-9864-73214f45eb4a"}}
```

```json
{
  "table_id": "4d985c1d-9c7e-4f74-9864-73214f45eb4a",
  "name": "Marriage Licence Statistics Data",
  "rows": 588,
  "columns": [
    {
      "name": "CIVIC_CENTRE",
      "type": "text",
      "note": null
    },
    {
      "name": "MARRIAGE_LICENSES",
      "type": "number",
      "note": null
    },
    {
      "name": "TIME_PERIOD",
      "type": "text",
      "note": null
    }
  ],
  "next_offset": null,
  "sample_rows": [
    {
      "CIVIC_CENTRE": "ET",
      "MARRIAGE_LICENSES": 80,
      "TIME_PERIOD": "2011-01"
    },
    {
      "CIVIC_CENTRE": "NY",
      "MARRIAGE_LICENSES": 136,
      "TIME_PERIOD": "2011-01"
    },
    {
      "CIVIC_CENTRE": "SC",
      "MARRIAGE_LICENSES": 159,
      "TIME_PERIOD": "2011-01"
    }
  ],
  "notes": []
}
```

## `query_table`

> Read rows of a table, or count them. filters select rows by the exact value of a column, search by words anywhere in a row, and a row must match all that is given. total in the result counts every matching row, so with limit 0 you only count. For the rows with the highest or lowest value, use sort_by. For a sum, an average or a count per value, use aggregate_table instead. notes in the result say what was left out.

| Parameter | Values | Description |
|---|---|---|
| `table_id` (required) | string | A table_id from get_dataset. |
| `filters` | object | Column names, each with the exact value its cells must have, or with a list of such values. |
| `search` | string | Whole words a row must contain, all of them. Words joined by a slash count as one word. |
| `columns` | array | The columns to show; all if not given. With fewer, more rows fit. |
| `sort_by` | string | A column to sort the rows by. |
| `descending` | boolean, default `false` | Whether sort_by puts the highest value first. |
| `limit` | integer, 0 to 50, default `10` | How many rows to show; 0 only counts. |
| `offset` | integer, 0 or more, default `0` | How many rows to pass over. For the next page, use next_offset. |
| `portal` | string, one of `toronto`, `canada`, default `"toronto"` | The portal to ask: toronto (City of Toronto Open Data), canada (Government of Canada Open Data). |

```json
{"name": "query_table", "arguments": {"table_id": "4d985c1d-9c7e-4f74-9864-73214f45eb4a", "filters": {"CIVIC_CENTRE": "TO"}, "sort_by": "MARRIAGE_LICENSES", "descending": true, "limit": 2}}
```

```json
{
  "total": 174,
  "rows": [
    {
      "CIVIC_CENTRE": "TO",
      "MARRIAGE_LICENSES": 1773,
      "TIME_PERIOD": "2021-09"
    },
    {
      "CIVIC_CENTRE": "TO",
      "MARRIAGE_LICENSES": 1706,
      "TIME_PERIOD": "2025-07"
    }
  ],
  "next_offset": 2,
  "notes": []
}
```

## `aggregate_table`

> Calculate a figure from all matching rows of a table: the count, or the sum, average, minimum or maximum of a column. With group_by you get the figure for each value of another column, highest first; count with group_by shows which values occur most often, and group_count in the result says how many different ones there are. Figures are exact. Except for a plain count, more than 100,000 matching rows are refused, so add filters for a larger table. notes in the result say which rows a figure does not cover.

| Parameter | Values | Description |
|---|---|---|
| `table_id` (required) | string | A table_id from get_dataset. |
| `operation` (required) | string, one of `count`, `sum`, `average`, `minimum`, `maximum` | What to calculate. |
| `column` | string | The column to calculate with. count can do without one; with one, it counts only the rows that have a value there. |
| `group_by` | string | A column; its values become the groups of the result. |
| `filters` | object | Column names, each with the exact value its cells must have, or with a list of such values. |
| `top` | integer, 1 to 50, default `10` | With group_by: how many groups to show. |
| `offset` | integer, 0 or more, default `0` | How many groups to pass over. For the next page, use next_offset. |
| `portal` | string, one of `toronto`, `canada`, default `"toronto"` | The portal to ask: toronto (City of Toronto Open Data), canada (Government of Canada Open Data). |

```json
{"name": "aggregate_table", "arguments": {"table_id": "4d985c1d-9c7e-4f74-9864-73214f45eb4a", "operation": "sum", "column": "MARRIAGE_LICENSES", "group_by": "CIVIC_CENTRE"}}
```

```json
{
  "operation": "sum",
  "column": "MARRIAGE_LICENSES",
  "group_by": "CIVIC_CENTRE",
  "value": null,
  "groups": [
    {
      "group": "TO",
      "value": 131016,
      "rows": 174
    },
    {
      "group": "NY",
      "value": 53278,
      "rows": 176
    },
    {
      "group": "SC",
      "value": 30512,
      "rows": 126
    },
    {
      "group": "ET",
      "value": 19624,
      "rows": 112
    }
  ],
  "group_count": 4,
  "next_offset": null,
  "rows": 588,
  "rows_used": 588,
  "notes": []
}
```

## When a call is refused

A failed call comes back as a tool error that says what to change, so that a model can correct itself. It never repeats text from the portal.

```json
{"name": "describe_table", "arguments": {"table_id": "Marriage Licence Statistics"}}
```

> Error executing tool describe_table: table_id: must be a table's ID as get_dataset gives it, 36 characters long, not a name.

```json
{"name": "query_table", "arguments": {"table_id": "4d985c1d-9c7e-4f74-9864-73214f45eb4a", "filters": {"CENTRE": "TO"}}}
```

> Error executing tool query_table: filters: filter 1: this table has no column with that name. Call describe_table and copy the name exactly.

```json
{"name": "aggregate_table", "arguments": {"table_id": "4d985c1d-9c7e-4f74-9864-73214f45eb4a", "operation": "median"}}
```

> Error executing tool aggregate_table: operation: must be one of: count, sum, average, minimum, maximum.
