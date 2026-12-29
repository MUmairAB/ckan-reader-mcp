"""Scripted callers for the designed tools, one per held-out question.

They follow the rules of the callers in `passthrough.py`, and start from the
same search words as the baseline's callers in `passthrough_held_out.py`.
"""

import re
from collections.abc import Callable
from typing import Any

from eval.callers.designed import (
    Step,
    call,
    count,
    find_table,
    most_frequent,
    read,
    read_dataset,
)
from eval.callers.passthrough_held_out import (
    CALMING,
    INSTALLATIONS,
    NOT_COLLECTED,
    OUTFALLS,
    REPLACEMENTS,
    RINKS,
    SCHEDULE,
    SIGNS,
    SPACES,
    STALLS,
    STATIONS,
    WARD,
    WORKSHOPS,
    as_written,
    next_collection,
    percentage,
)


def read_description(words: str, pattern: str) -> Step[str]:
    """Find a dataset and read one thing out of its description, which may be cut."""
    dataset = yield from read_dataset(words)
    found = re.search(pattern, dataset["description"])
    return found.group(1) if found else "unknown"


def see_signs() -> Step[str]:
    """Find the table of the signs' locations, and look at it."""
    found = yield from call("search_datasets", query=SIGNS)
    name = next(each["dataset_id"] for each in found["datasets"] if "Locations" in each["title"])
    dataset = yield from call("get_dataset", dataset_id=name)
    table = dataset["tables"][0]["table_id"]
    yield from call("describe_table", table_id=table)
    return table


def held_01() -> Step[Any]:
    return (yield from read_dataset(SPACES))["owner_division"]


def held_02() -> Step[Any]:
    table = yield from find_table(SPACES)
    return (yield from count(table, {"clients": "All", "industry": "Technology"}))


def held_03() -> Step[Any]:
    table = yield from find_table(SPACES)
    result = yield from call(
        "aggregate_table", table_id=table, operation="count", group_by="clients"
    )
    return next(group["value"] for group in result["groups"] if group["group"] != "All")


def held_04() -> Step[Any]:
    return (yield from read_dataset(STATIONS))["refresh_rate"]


def held_05() -> Step[Any]:
    table = yield from find_table(STATIONS)
    return (yield from count(table, {"MUNICIPALITY": "Scarborough"}))


def held_06() -> Step[Any]:
    table = yield from find_table(STATIONS)
    return (yield from most_frequent(table, "LINEAR_NAME_FULL"))


def held_07() -> Step[Any]:
    table = yield from find_table(REPLACEMENTS)
    (row,) = yield from read(
        table,
        search="40 Moccasin Trail",
        columns=["IBMS Address", "Total Rental Homes Replaced"],
    )
    return row["Total Rental Homes Replaced"]


def held_08() -> Step[Any]:
    table = yield from find_table(REPLACEMENTS)
    rows = yield from read(
        table,
        filters={WARD: 8},
        columns=["IBMS Address", "City Council Approval Date"],
        sort_by="City Council Approval Date",
        descending=True,
        limit=2,
    )
    return rows[0]["IBMS Address"]


def held_09() -> Step[Any]:
    table = yield from find_table(REPLACEMENTS)
    (entry,) = yield from read(
        table, search="871-873 Sheppard Avenue West", columns=["IBMS Address", WARD]
    )
    return (yield from count(table, {WARD: entry[WARD]}))


def held_10() -> Step[Any]:
    table = yield from find_table("licensed cats named")
    name = {"ANIMAL_TYPE": "CAT", "Year": "2023", "ANIMAL_NAME": "PEPPER"}
    (row,) = yield from read(table, filters=name)
    return row["AnimalCnt"]


def held_11() -> Step[Any]:
    table = yield from find_table("licensed dog and cat names")
    rows = yield from read(table, sort_by="AnimalCnt", descending=True, limit=2)
    return rows[0]["Year"]


def held_12() -> Step[Any]:
    table = yield from find_table("popular name for licensed cats")
    cats = {"ANIMAL_TYPE": "CAT", "Year": "2020"}
    rows = yield from read(table, filters=cats, sort_by="AnimalCnt", descending=True, limit=2)
    dogs = {"ANIMAL_TYPE": "DOG", "Year": "2020", "ANIMAL_NAME": rows[0]["ANIMAL_NAME"]}
    (row,) = yield from read(table, filters=dogs)
    return row["AnimalCnt"]


def held_13() -> Step[Any]:
    return (yield from read_dataset(STALLS))["refresh_rate"]


def held_14() -> Step[Any]:
    table = yield from find_table(STALLS)
    return (yield from count(table, {"CP_ID_NUM": 853, "AODA_TYPE": "A"}))


def held_15() -> Step[Any]:
    table = yield from find_table(STALLS)
    return (yield from most_frequent(table, "CP_ID_NUM"))


def held_16() -> Step[Any]:
    return (yield from read_description(RINKS, r"approximately (\d+) ice pads"))


def held_17() -> Step[Any]:
    table = yield from find_table(RINKS)
    with_boards = {"Community Council Area": "Toronto and East York", "Boards (Ice Rink)": "Yes"}
    return (yield from count(table, with_boards))


def held_18() -> Step[Any]:
    table = yield from find_table(RINKS)
    return (yield from most_frequent(table, "Ward"))


def held_19() -> Step[Any]:
    table = yield from find_table(INSTALLATIONS)
    (row,) = yield from read(
        table,
        filters={"BUILDING_NAME": "F.J. Horgan PV System"},
        columns=["BUILDING_NAME", "SIZE_INSTALL"],
    )
    return row["SIZE_INSTALL"]


def held_20() -> Step[Any]:
    table = yield from find_table(INSTALLATIONS)
    rows = yield from read(
        table, columns=["BUILDING_NAME", "SIZE_INSTALL"], sort_by="SIZE_INSTALL", limit=2
    )
    return rows[0]["BUILDING_NAME"]


def held_21() -> Step[Any]:
    table = yield from find_table(INSTALLATIONS)
    (row,) = yield from read(
        table, filters={"BUILDING_NAME": "Finch Yard"}, columns=["BUILDING_NAME", "WARD"]
    )
    return (yield from count(table, {"WARD": row["WARD"]}))


def held_22() -> Step[Any]:
    table = yield from see_signs()
    (row,) = yield from read(table, filters={"sign_id": "552"}, columns=["sign_id", "address"])
    return row["address"]


def held_23() -> Step[Any]:
    table = yield from see_signs()
    rows = yield from read(
        table,
        columns=["sign_id", "start_date"],
        sort_by="start_date",
        descending=True,
        limit=2,
    )
    return rows[0]["sign_id"]


def held_24() -> Step[Any]:
    table = yield from see_signs()
    (row,) = yield from read(table, filters={"sign_id": "268"}, columns=["sign_id", "ward_no"])
    return (yield from count(table, {"ward_no": row["ward_no"], "speed_limit": "30"}))


def held_25() -> Step[Any]:
    return (yield from read_dataset(OUTFALLS))["owner_section"]


def held_26() -> Step[Any]:
    table = yield from find_table(OUTFALLS)
    return (yield from count(table, {"Sewer Outfall Flow Type": "SCSO"}))


def held_27() -> Step[Any]:
    table = yield from find_table(OUTFALLS)
    storm = yield from count(table, {"Sewer Outfall Flow Type": "Storm"})
    return percentage(storm, (yield from count(table, {})))


def held_28() -> Step[Any]:
    table = yield from find_table(SCHEDULE, year=2022)
    week = {"Calendar": "Friday1", "WeekStarting": "2022-01-14"}
    (row,) = yield from read(table, filters=week)
    return row["Recycling"]


def held_29() -> Step[Any]:
    table = yield from find_table(SCHEDULE, year=2025)
    weeks = yield from read(
        table,
        filters={"Calendar": "Friday1"},
        columns=["WeekStarting", "YardWaste"],
        sort_by="WeekStarting",
        descending=True,
        limit=50,
    )
    return next(week["WeekStarting"] for week in weeks if week["YardWaste"] != NOT_COLLECTED)


def held_30() -> Step[Any]:
    table = yield from find_table(SCHEDULE, year=2021)
    (entry,) = yield from read(table, filters={"Garbage": "S"})
    weeks = yield from read(
        table,
        filters={"Calendar": entry["Calendar"]},
        columns=["WeekStarting", "Garbage"],
        sort_by="WeekStarting",
        limit=50,
    )
    return next_collection(weeks, entry["WeekStarting"])


def held_31() -> Step[Any]:
    # The description is cut before it names the map, and no other result has the rest.
    return (yield from read_description(CALMING, r"displayed on the public \[(.+?)\]"))


def held_32() -> Step[Any]:
    table = yield from find_table(CALMING)
    wanted = {"district": "Etobicoke", "roadType": "local"}
    rows = yield from read(table, search=" ".join(wanted.values()), limit=3)
    return (yield from count(table, as_written(rows, wanted)))


def held_33() -> Step[Any]:
    table = yield from find_table(CALMING)
    result = yield from call(
        "aggregate_table", table_id=table, operation="sum", column="numSpeedHumps"
    )
    return result["value"]


def held_34() -> Step[Any]:
    table = yield from find_table(WORKSHOPS)
    idea = {"Title": "Dynamic traffic lights for cycling"}
    (row,) = yield from read(table, filters=idea, columns=["Title", "# of Raters"])
    return row["# of Raters"]


def held_35() -> Step[Any]:
    table = yield from find_table(WORKSHOPS)
    rows = yield from read(
        table,
        columns=["Title", "# of Comments"],
        sort_by="# of Comments",
        descending=True,
        limit=2,
    )
    return rows[0]["Title"]


def held_36() -> Step[Any]:
    table = yield from find_table(WORKSHOPS)
    rows = yield from read(
        table,
        columns=["Workshop #", "# of Raters"],
        sort_by="# of Raters",
        descending=True,
        limit=2,
    )
    return (yield from count(table, {"Workshop #": rows[0]["Workshop #"]}))


CALLERS: dict[str, Callable[[], Step[Any]]] = {
    "held-01": held_01,
    "held-02": held_02,
    "held-03": held_03,
    "held-04": held_04,
    "held-05": held_05,
    "held-06": held_06,
    "held-07": held_07,
    "held-08": held_08,
    "held-09": held_09,
    "held-10": held_10,
    "held-11": held_11,
    "held-12": held_12,
    "held-13": held_13,
    "held-14": held_14,
    "held-15": held_15,
    "held-16": held_16,
    "held-17": held_17,
    "held-18": held_18,
    "held-19": held_19,
    "held-20": held_20,
    "held-21": held_21,
    "held-22": held_22,
    "held-23": held_23,
    "held-24": held_24,
    "held-25": held_25,
    "held-26": held_26,
    "held-27": held_27,
    "held-28": held_28,
    "held-29": held_29,
    "held-30": held_30,
    "held-31": held_31,
    "held-32": held_32,
    "held-33": held_33,
    "held-34": held_34,
    "held-35": held_35,
    "held-36": held_36,
}
