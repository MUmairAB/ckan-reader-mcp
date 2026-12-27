"""Scripted callers for the designed tools, one per development question.

They follow the rules of the baseline's callers in `passthrough.py`, and start
from the same search words: what is written down here is only what a person
takes from the question. Dataset IDs, table IDs and the answer are read out of
the results, and a column is used only after a result has shown it.
"""

import json
import re
from collections.abc import Callable, Generator
from typing import Any

from eval.callers.passthrough import (
    COUNCIL,
    FOUNTAINS,
    LICENCES,
    PERSONNEL,
    PILLARS,
    SCHOOLS,
    covers,
)
from eval.harness.agent import RequestedCall

type Step[T] = Generator[RequestedCall, str, T]
type Result = dict[str, Any]


def call(tool: str, **arguments: Any) -> Step[Result]:
    """Make one call and read its result."""
    text = yield RequestedCall(tool, arguments)
    return json.loads(text)


def find_dataset(words: str) -> Step[Result]:
    """Search for a dataset and return the first match."""
    return (yield from call("search_datasets", query=words))["datasets"][0]


def read_dataset(words: str) -> Step[Result]:
    """Search for a dataset and read what the first one's record says."""
    found = yield from find_dataset(words)
    return (yield from call("get_dataset", dataset_id=found["dataset_id"]))


def find_table(words: str, year: int | None = None) -> Step[str]:
    """Find a dataset, and look at its only table, its first one or the one for a year."""
    found = yield from find_dataset(words)
    table_id = found["table_id"]
    if table_id is None:
        dataset = yield from call("get_dataset", dataset_id=found["dataset_id"])
        table_id = next(
            table["table_id"]
            for table in dataset["tables"]
            if year is None or covers(table["name"], year)
        )
    yield from call("describe_table", table_id=table_id)
    return table_id


def read(table: str, **arguments: Any) -> Step[list[Result]]:
    """Return rows of a table."""
    return (yield from call("query_table", table_id=table, **arguments))["rows"]


def count(table: str, filters: dict[str, Any]) -> Step[int]:
    """Return how many rows have the given values."""
    return (yield from call("query_table", table_id=table, filters=filters, limit=0))["total"]


def most_frequent(table: str, column: str, **arguments: Any) -> Step[str]:
    """Return the value of a column that stands in most rows."""
    result = yield from call(
        "aggregate_table", table_id=table, operation="count", group_by=column, **arguments
    )
    return next(group["group"] for group in result["groups"] if group["group"] != "None")


def dev_01() -> Step[Any]:
    table = yield from find_table(COUNCIL, year=2011)
    meeting = {"Decision Body": "Executive Committee", "Meeting Date": "2011-09-19"}
    (row,) = yield from read(table, filters=meeting)
    return row["No. of Agenda Items"]


def dev_02() -> Step[Any]:
    table = yield from find_table(COUNCIL, year=2018)
    rows = yield from read(table, sort_by="No. of Communications", descending=True, limit=2)
    return rows[0]["Decision Body"]


def dev_03() -> Step[Any]:
    table = yield from find_table(COUNCIL, year=2010)
    rows = yield from read(table, sort_by="Total Session Hours (closed)", descending=True, limit=2)
    return (yield from count(table, {"Decision Body": rows[0]["Decision Body"]}))


def dev_04() -> Step[Any]:
    table = yield from find_table("marriage licences")
    (row,) = yield from read(table, filters={"CIVIC_CENTRE": "SC", "TIME_PERIOD": "2015-06"})
    return row["MARRIAGE_LICENSES"]


def dev_05() -> Step[Any]:
    table = yield from find_table(LICENCES)
    rows = yield from read(table, sort_by="MARRIAGE_LICENSES", descending=True, limit=2)
    return rows[0]["TIME_PERIOD"]


def dev_06() -> Step[Any]:
    table = yield from find_table(LICENCES)
    rows = yield from read(
        table,
        filters={"CIVIC_CENTRE": "NY"},
        sort_by="MARRIAGE_LICENSES",
        descending=True,
        limit=2,
    )
    same_month = {"CIVIC_CENTRE": "SC", "TIME_PERIOD": rows[0]["TIME_PERIOD"]}
    (row,) = yield from read(table, filters=same_month)
    return row["MARRIAGE_LICENSES"]


def dev_07() -> Step[Any]:
    table = yield from find_table(FOUNTAINS)
    fountain = {"AssetName": "Wigmore Park Playground Drinking Fountain"}
    (row,) = yield from read(table, filters=fountain)
    return row["ADDRESS"]


def dev_08() -> Step[Any]:
    table = yield from find_table(FOUNTAINS)
    rows = yield from read(
        table, filters={"TYPE": "Bottle Filling Station"}, sort_by="PostedDate", limit=2
    )
    return rows[0]["LOCATION"]


def dev_09() -> Step[Any]:
    table = yield from find_table(FOUNTAINS)
    (row,) = yield from read(table, search="leaking")
    return (yield from count(table, {"LOCATION": row["LOCATION"]}))


def dev_10() -> Step[Any]:
    return (yield from read_dataset(PERSONNEL))["owner_unit"]


def dev_11() -> Step[Any]:
    table = yield from find_table(PERSONNEL)
    return (yield from count(table, {"YEAR": 2020}))


def dev_12() -> Step[Any]:
    table = yield from find_table(PERSONNEL)
    result = yield from call(
        "aggregate_table",
        table_id=table,
        operation="sum",
        column="COUNT_",
        filters={"YEAR": 2022},
    )
    return result["value"]


def dev_13() -> Step[Any]:
    return (yield from read_dataset(PILLARS))["refresh_rate"]


def dev_14() -> Step[Any]:
    table = yield from find_table(PILLARS)
    return (yield from count(table, {"ASSETTYPE": "Info Pillar", "STATUS": "Temporarily Removed"}))


def dev_15() -> Step[Any]:
    table = yield from find_table(PILLARS)
    return (yield from most_frequent(table, "BIA"))


def dev_16() -> Step[Any]:
    dataset = yield from read_dataset(SCHOOLS)
    found = re.search(r"more complete \[(.+?) dataset\]", dataset["description"])
    return found.group(1) if found else "unknown"


def dev_17() -> Step[Any]:
    table = yield from find_table(SCHOOLS)
    return (yield from count(table, {"MUNICIPALITY": "North York", "TCDSB_LEVEL": "S"}))


def dev_18() -> Step[Any]:
    table = yield from find_table(SCHOOLS)
    return (yield from most_frequent(table, "MUNICIPALITY", filters={"TCDSB_LEVEL": "E"}))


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
