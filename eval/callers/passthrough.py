"""Scripted callers for the passthrough baseline, one per development question.

A caller yields its calls and is sent each result as a model would see it, cut
where it was cut. What is written down here is only what a person takes from
the question: search words, the values asked about, and how to go about it.
Dataset names, table IDs and the answer are read out of the results, and a
column is used only after a result has shown it.
"""

import json
import re
from collections import Counter
from collections.abc import Callable, Generator
from typing import Any

from eval.harness.agent import RequestedCall
from eval.harness.passthrough import TOOL_NAME

type Step[T] = Generator[RequestedCall, str, T]
type Row = dict[str, Any]

TABLE_ADDRESS = re.compile(r"/datastore/dump/([0-9a-f-]{36})")
COUNCIL = "Council and Standing Committee Meeting Statistics"
LICENCES = "marriage licence statistics"
FOUNTAINS = "parks drinking water sources"
PERSONNEL = "personnel by command"
PILLARS = "street furniture information pillars wayfinding structures"
SCHOOLS = "TCDSB - Schools"


def call(action: str, **params: Any) -> RequestedCall:
    """Build a call of the baseline's one tool."""
    return RequestedCall(TOOL_NAME, {"action": action, "params": params})


def list_in(text: str, name: str) -> list[str]:
    """Return the texts of a list in a result that may be cut inside it."""
    _, _, rest = text.partition(f'"{name}": [')
    return re.findall(r'"([^"]*)"', rest.partition("]")[0])


def find_dataset(words: str) -> Step[str]:
    """Search for a dataset and return the first one's name."""
    text = yield call("package_search", q=words, fl="name,title", rows=1)
    return json.loads(text)["result"]["results"][0]["name"]


def covers(name: str, year: int) -> bool:
    """Say whether a table's name gives a span of years with this one in it."""
    years = [int(digits) for digits in re.findall(r"[0-9]{4}", name)]
    return bool(years) and min(years) <= year <= max(years)


def find_table(words: str, year: int | None = None) -> Step[str]:
    """Search for a dataset and return the ID of its first table, or of the one for a year."""
    text = yield call("package_search", q=words, fl="title,res_name,res_url", rows=1)
    # The two lists run in parallel. A cut result can end inside the second.
    resources = zip(list_in(text, "res_name"), list_in(text, "res_url"), strict=False)
    tables = [
        address.group(1)
        for name, url in resources
        if (year is None or covers(name, year)) and (address := TABLE_ADDRESS.search(url))
    ]
    return tables[0]


def look_at(table: str) -> Step[None]:
    """Read one row, which also shows the columns."""
    yield call("datastore_search", resource_id=table, limit=1)


def read(table: str, **params: Any) -> Step[list[Row]]:
    """Return rows of a table from an answer that was not cut."""
    text = yield call("datastore_search", resource_id=table, **params)
    return json.loads(text)["result"]["records"]


def count(table: str, filters: dict[str, Any]) -> Step[int]:
    """Return how many rows have the given values."""
    text = yield call("datastore_search", resource_id=table, filters=filters, limit=0)
    return json.loads(text)["result"]["total"]


def read_column(table: str, column: str, rows_a_page: int, **params: Any) -> Step[list[str]]:
    """Return a whole column, page by page, in the shortest format."""
    values: list[str] = []
    while True:
        text = yield call(
            "datastore_search",
            resource_id=table,
            fields=column,
            records_format="csv",
            limit=rows_a_page,
            offset=len(values),
            **params,
        )
        result = json.loads(text)["result"]
        page = result["records"].splitlines()
        values += page
        if len(values) >= result["total"] or not page:
            return values


def dev_01() -> Step[Any]:
    table = yield from find_table(COUNCIL, year=2011)
    yield from look_at(table)
    meeting = {"Decision Body": "Executive Committee", "Meeting Date": "2011-09-19T00:00:00"}
    (row,) = yield from read(table, filters=meeting)
    return row["No. of Agenda Items"]


def dev_02() -> Step[Any]:
    table = yield from find_table(COUNCIL, year=2018)
    yield from look_at(table)
    rows = yield from read(table, sort="No. of Communications desc", limit=2)
    return rows[0]["Decision Body"]


def dev_03() -> Step[Any]:
    table = yield from find_table(COUNCIL, year=2010)
    yield from look_at(table)
    rows = yield from read(table, sort="Total Session Hours (closed) desc", limit=2)
    return (yield from count(table, {"Decision Body": rows[0]["Decision Body"]}))


def dev_04() -> Step[Any]:
    table = yield from find_table("marriage licences")
    yield from look_at(table)
    month = {"CIVIC_CENTRE": "SC", "TIME_PERIOD": "2015-06"}
    (row,) = yield from read(table, filters=month)
    return row["MARRIAGE_LICENSES"]


def dev_05() -> Step[Any]:
    table = yield from find_table(LICENCES)
    yield from look_at(table)
    rows = yield from read(table, sort="MARRIAGE_LICENSES desc", limit=2)
    return rows[0]["TIME_PERIOD"]


def dev_06() -> Step[Any]:
    table = yield from find_table(LICENCES)
    yield from look_at(table)
    rows = yield from read(
        table, filters={"CIVIC_CENTRE": "NY"}, sort="MARRIAGE_LICENSES desc", limit=2
    )
    same_month = {"CIVIC_CENTRE": "SC", "TIME_PERIOD": rows[0]["TIME_PERIOD"]}
    (row,) = yield from read(table, filters=same_month)
    return row["MARRIAGE_LICENSES"]


def dev_07() -> Step[Any]:
    table = yield from find_table(FOUNTAINS)
    yield from look_at(table)
    fountain = {"AssetName": "Wigmore Park Playground Drinking Fountain"}
    (row,) = yield from read(table, filters=fountain, fields="AssetName,ADDRESS")
    return row["ADDRESS"]


def dev_08() -> Step[Any]:
    table = yield from find_table(FOUNTAINS)
    yield from look_at(table)
    rows = yield from read(
        table,
        filters={"TYPE": "Bottle Filling Station"},
        fields="LOCATION,PostedDate",
        sort="PostedDate",
        limit=2,
    )
    return rows[0]["LOCATION"]


def dev_09() -> Step[Any]:
    table = yield from find_table(FOUNTAINS)
    yield from look_at(table)
    (row,) = yield from read(table, q={"Comments": "leaking"}, fields="LOCATION,Comments")
    return (yield from count(table, {"LOCATION": row["LOCATION"]}))


def dev_10() -> Step[Any]:
    return (yield from read_record(PERSONNEL, r'"owner_unit": "([^"]+)"'))


def dev_11() -> Step[Any]:
    table = yield from find_table(PERSONNEL)
    yield from look_at(table)
    return (yield from count(table, {"YEAR": 2020}))


def dev_12() -> Step[Any]:
    table = yield from find_table(PERSONNEL)
    yield from look_at(table)
    rows = yield from read(table, filters={"YEAR": 2022})
    return sum(int(row["COUNT_"]) for row in rows)


def dev_13() -> Step[Any]:
    return (yield from read_record(PILLARS, r'"refresh_rate": "([^"]+)"'))


def dev_14() -> Step[Any]:
    table = yield from find_table(PILLARS)
    yield from look_at(table)
    return (yield from count(table, {"ASSETTYPE": "Info Pillar", "STATUS": "Temporarily Removed"}))


def dev_15() -> Step[Any]:
    table = yield from find_table(PILLARS)
    yield from look_at(table)
    areas = yield from read_column(table, "BIA", rows_a_page=150)
    return most_frequent([area for area in areas if area != "None"])


def dev_16() -> Step[Any]:
    return (yield from read_record(SCHOOLS, r"more complete \[(.+?) dataset\]"))


def dev_17() -> Step[Any]:
    table = yield from find_table(SCHOOLS)
    yield from look_at(table)
    return (yield from count(table, {"MUNICIPALITY": "North York", "TCDSB_LEVEL": "S"}))


def dev_18() -> Step[Any]:
    table = yield from find_table(SCHOOLS)
    yield from look_at(table)
    elementary = {"TCDSB_LEVEL": "E"}
    return most_frequent(
        (yield from read_column(table, "MUNICIPALITY", rows_a_page=200, filters=elementary))
    )


def read_record(words: str, pattern: str) -> Step[str]:
    """Find a dataset and read one thing out of its record, which is usually cut."""
    name = yield from find_dataset(words)
    record = yield call("package_show", id=name)
    found = re.search(pattern, record)
    return found.group(1) if found else "unknown"


def most_frequent(values: list[str]) -> str:
    """Return the value that stands there most often."""
    return Counter(values).most_common(1)[0][0]


CALLERS: dict[str, Callable[[], Step[Any]]] = {
    "dev-01": dev_01,
    "dev-02": dev_02,
    "dev-03": dev_03,
    "dev-04": dev_04,
    "dev-05": dev_05,
    "dev-06": dev_06,
    "dev-07": dev_07,
    "dev-08": dev_08,
    "dev-09": dev_09,
    "dev-10": dev_10,
    "dev-11": dev_11,
    "dev-12": dev_12,
    "dev-13": dev_13,
    "dev-14": dev_14,
    "dev-15": dev_15,
    "dev-16": dev_16,
    "dev-17": dev_17,
    "dev-18": dev_18,
}
