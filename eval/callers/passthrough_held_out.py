"""Scripted callers for the passthrough baseline, one per held-out question.

They follow the rules of the callers in `passthrough.py`: what is written down
here is only what a person takes from the question, and everything else is read
out of the results.
"""

import json
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from eval.callers.passthrough import (
    Row,
    Step,
    call,
    count,
    find_dataset,
    find_table,
    look_at,
    most_frequent,
    read,
    read_column,
    read_record,
)

SPACES = "accelerators, incubators and coworking spaces"
STATIONS = "ambulance station locations"
REPLACEMENTS = "demolition and replacement of rental housing units"
STALLS = "accessible stalls off-street surface parking lots"
RINKS = "outdoor artificial ice rinks"
INSTALLATIONS = "renewable energy installations"
SIGNS = "School Safety Zone Watch Your Speed Program"
OUTFALLS = "sewer outfalls"
SCHEDULE = "solid waste collection schedule"
CALMING = "traffic calming database"
WORKSHOPS = "Transportation Innovation Zones stakeholder workshops"

WARD = "(Post 2018) Ward"
NOT_COLLECTED = "0"


def see_table(words: str, year: int | None = None) -> Step[str]:
    """Find a dataset's first table, or the one for a year, and read one row of it."""
    table = yield from find_table(words, year)
    yield from look_at(table)
    return table


def see_signs() -> Step[str]:
    """Find the table of the signs' locations, and read one row of it."""
    text = yield call("package_search", q=SIGNS, fl="name,title", rows=5)
    found = json.loads(text)["result"]["results"]
    name = next(dataset["name"] for dataset in found if "Locations" in dataset["title"])
    files = yield call("package_search", fq=f"name:{name}", fl="res_url")
    # The list is cut before the table's address. The files named like the dataset
    # are made from the table, and the record of such a file gives the table's ID.
    file = re.findall(rf"/resource/([0-9a-f-]{{36}})/download/{name}", files)[0]
    record = yield call("resource_show", id=file)
    table = json.loads(record)["result"]["datastore_resource_id"]
    yield from look_at(table)
    return table


def as_written(rows: Sequence[Row], wanted: Mapping[str, str]) -> dict[str, Any]:
    """Return the wanted values in the upper and lower case of a row that has them all.

    If no row has them, they come back as they are.
    """
    return next(
        (
            {column: row[column] for column in wanted}
            for row in rows
            if all(str(row[column]).lower() == text.lower() for column, text in wanted.items())
        ),
        dict(wanted),
    )


def percentage(part: int, whole: int) -> str:
    """Return a share in percent, with one decimal."""
    return f"{100 * part / whole:.1f}"


def held_01() -> Step[Any]:
    return (yield from read_record(SPACES, r'"owner_division": "([^"]+)"'))


def held_02() -> Step[Any]:
    table = yield from see_table(SPACES)
    return (yield from count(table, {"clients": "All", "industry": "Technology"}))


def held_03() -> Step[Any]:
    table = yield from see_table(SPACES)
    clients = yield from read_column(table, "clients", rows_a_page=200)
    others = [entry for entry in clients if entry != "All"]
    return others.count(most_frequent(others))


def held_04() -> Step[Any]:
    return (yield from read_record(STATIONS, r'"refresh_rate": "([^"]+)"'))


def held_05() -> Step[Any]:
    table = yield from see_table(STATIONS)
    return (yield from count(table, {"MUNICIPALITY": "Scarborough"}))


def held_06() -> Step[Any]:
    table = yield from see_table(STATIONS)
    return most_frequent((yield from read_column(table, "LINEAR_NAME_FULL", rows_a_page=200)))


def held_07() -> Step[Any]:
    table = yield from see_table(REPLACEMENTS)
    (row,) = yield from read(
        table,
        q="40 Moccasin Trail",
        language="simple",
        fields="IBMS Address,Total Rental Homes Replaced",
    )
    return row["Total Rental Homes Replaced"]


def held_08() -> Step[Any]:
    table = yield from see_table(REPLACEMENTS)
    rows = yield from read(
        table,
        filters={WARD: 8},
        fields="IBMS Address,City Council Approval Date",
        sort="City Council Approval Date desc nulls last",
        limit=2,
    )
    return rows[0]["IBMS Address"]


def held_09() -> Step[Any]:
    table = yield from see_table(REPLACEMENTS)
    (entry,) = yield from read(
        table,
        q="871-873 Sheppard Avenue West",
        language="simple",
        fields=f"IBMS Address,{WARD}",
    )
    # Even with limit 0, the notes on all columns of this table fill the answer.
    return len((yield from read(table, filters={WARD: entry[WARD]}, fields=WARD)))


def held_10() -> Step[Any]:
    table = yield from see_table("licensed cats named")
    name = {"ANIMAL_TYPE": "CAT", "Year": "2023", "ANIMAL_NAME": "PEPPER"}
    (row,) = yield from read(table, filters=name)
    return row["AnimalCnt"]


def held_11() -> Step[Any]:
    table = yield from see_table("licensed dog and cat names")
    rows = yield from read(table, sort="AnimalCnt desc nulls last", limit=2)
    return rows[0]["Year"]


def held_12() -> Step[Any]:
    table = yield from see_table("popular name for licensed cats")
    cats = {"ANIMAL_TYPE": "CAT", "Year": "2020"}
    rows = yield from read(table, filters=cats, sort="AnimalCnt desc nulls last", limit=2)
    dogs = {"ANIMAL_TYPE": "DOG", "Year": "2020", "ANIMAL_NAME": rows[0]["ANIMAL_NAME"]}
    (row,) = yield from read(table, filters=dogs)
    return row["AnimalCnt"]


def held_13() -> Step[Any]:
    return (yield from read_record(STALLS, r'"refresh_rate": "([^"]+)"'))


def held_14() -> Step[Any]:
    table = yield from see_table(STALLS)
    return (yield from count(table, {"CP_ID_NUM": 853, "AODA_TYPE": "A"}))


def held_15() -> Step[Any]:
    table = yield from see_table(STALLS)
    car_parks = yield from read_column(table, "CP_ID_NUM", rows_a_page=500)
    return most_frequent([number for number in car_parks if number])


def held_16() -> Step[Any]:
    return (yield from read_record(RINKS, r"approximately (\d+) ice pads"))


def held_17() -> Step[Any]:
    table = yield from see_table(RINKS)
    with_boards = {"Community Council Area": "Toronto and East York", "Boards (Ice Rink)": "Yes"}
    return (yield from count(table, with_boards))


def held_18() -> Step[Any]:
    table = yield from see_table(RINKS)
    return most_frequent((yield from read_column(table, "Ward", rows_a_page=200)))


def held_19() -> Step[Any]:
    table = yield from see_table(INSTALLATIONS)
    (row,) = yield from read(
        table,
        filters={"BUILDING_NAME": "F.J. Horgan PV System"},
        fields="BUILDING_NAME,SIZE_INSTALL",
    )
    return row["SIZE_INSTALL"]


def held_20() -> Step[Any]:
    table = yield from see_table(INSTALLATIONS)
    rows = yield from read(table, fields="BUILDING_NAME,SIZE_INSTALL", sort="SIZE_INSTALL", limit=2)
    return rows[0]["BUILDING_NAME"]


def held_21() -> Step[Any]:
    table = yield from see_table(INSTALLATIONS)
    (row,) = yield from read(
        table, filters={"BUILDING_NAME": "Finch Yard"}, fields="BUILDING_NAME,WARD"
    )
    return (yield from count(table, {"WARD": row["WARD"]}))


def held_22() -> Step[Any]:
    table = yield from see_signs()
    (row,) = yield from read(table, filters={"sign_id": "552"}, fields="sign_id,address")
    return row["address"]


def held_23() -> Step[Any]:
    table = yield from see_signs()
    rows = yield from read(
        table, fields="sign_id,start_date", sort="start_date desc nulls last", limit=2
    )
    return rows[0]["sign_id"]


def held_24() -> Step[Any]:
    table = yield from see_signs()
    (row,) = yield from read(table, filters={"sign_id": "268"}, fields="sign_id,ward_no")
    return (yield from count(table, {"ward_no": row["ward_no"], "speed_limit": "30"}))


def held_25() -> Step[Any]:
    name = yield from find_dataset(OUTFALLS)
    yield call("package_show", id=name)
    # The record is cut before the section. That of a similar dataset shows what
    # the field is called, and a search can list the values of a field.
    yield call("package_search", q="sewer", rows=1)
    field = "owner_section"
    text = yield call("package_search", fq=f"name:{name}", rows=0, **{"facet.field": [field]})
    (section,) = json.loads(text)["result"]["facets"][field]
    return section


def held_26() -> Step[Any]:
    table = yield from see_table(OUTFALLS)
    return (yield from count(table, {"Sewer Outfall Flow Type": "SCSO"}))


def held_27() -> Step[Any]:
    table = yield from see_table(OUTFALLS)
    storm = yield from count(table, {"Sewer Outfall Flow Type": "Storm"})
    return percentage(storm, (yield from count(table, {})))


def held_28() -> Step[Any]:
    table = yield from see_table(SCHEDULE, year=2022)
    week = {"Calendar": "Friday1", "WeekStarting": "2022-01-14T00:00:00"}
    (row,) = yield from read(table, filters=week)
    return row["Recycling"]


def held_29() -> Step[Any]:
    table = yield from see_table(SCHEDULE, year=2025)
    weeks = yield from read(
        table,
        filters={"Calendar": "Friday1"},
        fields="WeekStarting,YardWaste",
        sort="WeekStarting desc nulls last",
        limit=50,
    )
    return next(week["WeekStarting"] for week in weeks if week["YardWaste"] != NOT_COLLECTED)


def held_30() -> Step[Any]:
    table = yield from see_table(SCHEDULE, year=2021)
    (entry,) = yield from read(table, filters={"Garbage": "S"})
    weeks = yield from read(
        table,
        filters={"Calendar": entry["Calendar"]},
        fields="WeekStarting,Garbage",
        sort="WeekStarting",
        limit=50,
    )
    return next_collection(weeks, entry["WeekStarting"])


def next_collection(weeks: Sequence[Row], start: str) -> str:
    """Return the day on which the first week with garbage after another one starts."""
    return next(
        week["WeekStarting"].partition("T")[0]
        for week in weeks
        if week["WeekStarting"] > start and week["Garbage"] != NOT_COLLECTED
    )


def held_31() -> Step[Any]:
    return (yield from read_record(CALMING, r"displayed on the public \[(.+?)\]"))


def held_32() -> Step[Any]:
    table = yield from see_table(CALMING)
    wanted = {"district": "Etobicoke", "roadType": "local"}
    rows = yield from read(table, q=wanted, fields="district,roadType", limit=3)
    return (yield from count(table, as_written(rows, wanted)))


def held_33() -> Step[Any]:
    table = yield from see_table(CALMING)
    return sum(map(int, (yield from read_column(table, "numSpeedHumps", rows_a_page=700))))


def held_34() -> Step[Any]:
    table = yield from see_table(WORKSHOPS)
    idea = {"Title": "Dynamic traffic lights for cycling"}
    (row,) = yield from read(table, filters=idea, fields="Title,# of Raters")
    return row["# of Raters"]


def held_35() -> Step[Any]:
    table = yield from see_table(WORKSHOPS)
    rows = yield from read(
        table, fields="Title,# of Comments", sort="# of Comments desc nulls last", limit=2
    )
    return rows[0]["Title"]


def held_36() -> Step[Any]:
    table = yield from see_table(WORKSHOPS)
    rows = yield from read(
        table, fields="Workshop #,# of Raters", sort="# of Raters desc nulls last", limit=2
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
