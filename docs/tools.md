# Tool reference

`scripts/tool_reference.py` writes this page from the server's own listing, and a test fails when the two differ. The quoted text is what a model reads.

Every tool only reads, and is marked so (`readOnlyHint`). The mark is a hint that anyone could set; [Architecture](architecture.md#boundaries) says what enforces it and which tests show it.

The examples answer one question from [the recorded portal](frozen-portal.md): *How many drinking water sources in Toronto's parks are open, and of which kinds?* Each result is sent as structured content and, for clients that show only text, as the same JSON in a text block.

What all results have in common:

- `notes` holds sentences the server wrote, such as what was left out. Text in the other fields, apart from `source`, is the portal's. It can say anything, even something that reads like an instruction.
- `source` says where the data comes from, under which licence, and when it was retrieved. The dataset's ID in it is the portal's too, and so is the name of a licence that the server does not know. The example of `get_dataset` shows all of `source`; the others leave it out.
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
{"name": "search_datasets", "arguments": {"query": "parks drinking water", "limit": 2}}
```

```json
{
  "total": 12,
  "datasets": [
    {"dataset_id": "parks-drinking-fountains", "title": "Parks Drinking Water Sources", "summary": "Citywide coverage of Parks showing number of operational drinking fountains in City Parks.", "tables": 1},
    {"dataset_id": "toronto-beaches-water-quality", "title": "Toronto Beaches Water Quality", "summary": "The Beach Water Sampling Program for the City of Toronto is a co-operative effort between Toronto Public Health, Toronto Water, the Marine Police Unit, Parks and Recreation Department.", "tables": 0}
  ],
  "next_offset": 2,
  "notes": [
    "2 of 12 matches shown. For more, call again with offset 2, or use more specific words."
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
{"name": "get_dataset", "arguments": {"dataset_id": "parks-drinking-fountains"}}
```

```json
{
  "dataset_id": "parks-drinking-fountains",
  "title": "Parks Drinking Water Sources",
  "description": "This dataset includes data on drinking water sources (i.e. drinking fountains, bottle filling stations, dog fountains and combination units) operated by the City of Toronto Parks, Forestry and Recreation (PFR) division. Only drinking water sources that have been deemed as operational at the time of data validation exercise are included in this dataset. Drinking water sources have a \"turn on\" and \"turn off\" time period (turn on - May and turn off - October) and do not function throughout the entire year. The data provided is sourced from the City of Toronto Parks, Forestry and Recreation Asset…",
  "publisher": "City of Toronto",
  "owner_division": "Parks & Recreation",
  "owner_section": null,
  "owner_unit": null,
  "refresh_rate": "Daily",
  "last_refreshed": "2026-12-18 18:54:09.771651",
  "is_retired": false,
  "tables": [
    {"table_id": "446a7745-78fb-4e37-b6c8-71f9967e09eb", "name": "Parks Drinking Fountains"}
  ],
  "next_offset": null,
  "other_files": 16,
  "notes": [
    "The description was cut. The page in source has all of it."
  ],
  "source": {"portal": "City of Toronto Open Data", "dataset_id": "parks-drinking-fountains", "page": "https://open.toronto.ca/dataset/parks-drinking-fountains/", "licence": "Open Government Licence – Toronto", "licence_url": "https://open.toronto.ca/open-data-licence/", "attribution": "Contains information licensed under the Open Government Licence – Toronto.", "retrieved_at": "2026-12-20T14:56:48Z"}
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
{"name": "describe_table", "arguments": {"table_id": "446a7745-78fb-4e37-b6c8-71f9967e09eb"}}
```

```json
{
  "table_id": "446a7745-78fb-4e37-b6c8-71f9967e09eb",
  "name": "Parks Drinking Fountains",
  "rows": 802,
  "columns": [
    {"name": "ASSET_ID", "type": "integer", "note": "Parks and Recreation Unique Identifier of the asset"},
    {"name": "LOCATION", "type": "text", "note": "Name of the parent asset"},
    {"name": "ALTERNATIVE_NAME", "type": "text", "note": "Is comprised of the name of the parent asset and a descriptor of the location"},
    {"name": "TYPE", "type": "text", "note": "Ex: Washroom, Portable Toilet"},
    {"name": "ACCESSIBLE_FEATURES", "type": "text", "note": "Provides a list of accessible features, if available"},
    {"name": "HOURS", "type": "text", "note": "Hours of Operation, if outside of Park hours"},
    {"name": "LOCATION_DETAILS", "type": "text", "note": "A detailed description of where to find the asset"},
    {"name": "URL", "type": "text", "note": "A link to the webpage of the parent asset"},
    {"name": "ADDRESS", "type": "text", "note": "Street address of the park, where the drinking water source is located."},
    {"name": "PostedDate", "type": "timestamp", "note": "Date status was posted"},
    {"name": "AssetName", "type": "text", "note": "This asset's name"},
    {"name": "Reason", "type": "text", "note": "Reason for a particular status"},
    {"name": "Comments", "type": "text", "note": "Open field for comments on this asset"},
    {"name": "Status", "type": "text", "note": "* 0 = closed * 1 = open * 2 = service alert"},
    {"name": "geometry", "type": "text", "note": null}
  ],
  "next_offset": null,
  "sample_rows": [
    {"ASSET_ID": 2744, "LOCATION": "Underpass Park", "ALTERNATIVE_NAME": "Underpass Park Playground Drinking Fountain", "TYPE": "Drinking Fountain", "ACCESSIBLE_FEATURES": "None", "HOURS": "None", "LOCATION_DETAILS": "Located at the northeast corner of the playground.", "URL": "https://www.toronto.ca/explore-enjoy/parks-recreation/place…", "ADDRESS": "33 St. Lawrence St  ", "PostedDate": "2026-12-18T09:58:24", "AssetName": "Underpass Park Playground Drinking Fountain", "Reason": "Closed for the Season", "Comments": "None", "Status": "0", "geometry": "{\"type\": \"Point\", \"coordinates\": [-79.35514152, 43.65554128…"},
    {"ASSET_ID": 78241, "LOCATION": "Underpass Park", "ALTERNATIVE_NAME": "Underpass Park Basketball Court Drinking Water Station", "TYPE": "Drinking Fountain, Dog Fountain", "ACCESSIBLE_FEATURES": "None", "HOURS": "None", "LOCATION_DETAILS": "Located northwest of the basketball court.", "URL": "https://www.toronto.ca/explore-enjoy/parks-recreation/place…", "ADDRESS": "33 St. Lawrence St  ", "PostedDate": "2026-12-18T09:58:15", "AssetName": "Underpass Park Basketball Court Drinking Water Station", "Reason": "Closed for the Season", "Comments": "None", "Status": "0", "geometry": "{\"type\": \"Point\", \"coordinates\": [-79.35493337, 43.65582622…"},
    {"ASSET_ID": 132558, "LOCATION": "Riverside Common Park", "ALTERNATIVE_NAME": "Riverside Common Park Drinking Water Station", "TYPE": "Bottle Filling Station, Drinking Fountain", "ACCESSIBLE_FEATURES": "None", "HOURS": "None", "LOCATION_DETAILS": "Located east of the benches along Queen Street.", "URL": "https://www.toronto.ca/explore-enjoy/parks-recreation/place…", "ADDRESS": "657 Queen St E", "PostedDate": "2026-12-18T09:57:26", "AssetName": "Riverside Common Park Drinking Water Station", "Reason": "Closed for the Season", "Comments": "None", "Status": "0", "geometry": "{\"type\": \"Point\", \"coordinates\": [-79.35163134, 43.65836601…"}
  ],
  "notes": [
    "Some cells hold the text \"None\". It usually means that the value is missing.",
    "Values that end with … were cut."
  ]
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
{"name": "query_table", "arguments": {"table_id": "446a7745-78fb-4e37-b6c8-71f9967e09eb", "filters": {"Status": "1"}, "columns": ["LOCATION", "TYPE", "Status"], "limit": 2}}
```

```json
{
  "total": 30,
  "rows": [
    {"LOCATION": "Pottery Playground", "TYPE": "Bottle Filling Station, Drinking Fountain", "Status": "1"},
    {"LOCATION": "Cudmore Creek Park", "TYPE": "Bottle Filling Station", "Status": "1"}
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
{"name": "aggregate_table", "arguments": {"table_id": "446a7745-78fb-4e37-b6c8-71f9967e09eb", "operation": "count", "group_by": "TYPE", "filters": {"Status": "1"}}}
```

```json
{
  "operation": "count",
  "column": null,
  "group_by": "TYPE",
  "value": null,
  "groups": [
    {"group": "Drinking Fountain", "value": 17, "rows": 17},
    {"group": "Bottle Filling Station", "value": 12, "rows": 12},
    {"group": "Bottle Filling Station, Drinking Fountain", "value": 1, "rows": 1}
  ],
  "group_count": 3,
  "next_offset": null,
  "rows": 30,
  "rows_used": 30,
  "notes": []
}
```

## When a call is refused

A failed call comes back as a tool error that says what to change, so that a model can correct itself. It never repeats text from the portal.

```json
{"name": "describe_table", "arguments": {"table_id": "Parks Drinking Fountains"}}
```

> Error executing tool describe_table: table_id: must be a table's ID as get_dataset gives it, 36 characters long, not a name.

```json
{"name": "query_table", "arguments": {"table_id": "446a7745-78fb-4e37-b6c8-71f9967e09eb", "filters": {"Open": "1"}}}
```

> Error executing tool query_table: filters: filter 1: this table has no column with that name. Call describe_table and copy the name exactly.

```json
{"name": "aggregate_table", "arguments": {"table_id": "446a7745-78fb-4e37-b6c8-71f9967e09eb", "operation": "median"}}
```

> Error executing tool aggregate_table: operation: must be one of: count, sum, average, minimum, maximum.
