"""Reference scripts for the held-out questions."""

from eval.questions.references.reading import (
    Reference,
    Script,
    Source,
    cell,
    field,
    highest,
    ids,
    lowest,
    most_frequent,
    number_of,
    percentage,
    picked,
    said_in,
    the_row,
    total,
    where,
)


def division_that_publishes_the_coworking_dataset(source: Source) -> Reference:
    return field(source, "owner_division")


def spaces_for_all_clients_in_technology(source: Source) -> Reference:
    return number_of(where(source.rows, {"clients": "All", "industry": "Technology"}))


def spaces_in_the_largest_client_group_after_all(source: Source) -> Reference:
    others = picked(
        source.rows,
        'whose clients entry is not "All"',
        ("clients",),
        lambda row: row["clients"] != "All",
    )
    group, _ = most_frequent(others, "clients")
    return number_of(where(source.rows, {"clients": group}))


def refresh_rate_of_the_ambulance_dataset(source: Source) -> Reference:
    return field(source, "refresh_rate")


def ambulance_stations_in_scarborough(source: Source) -> Reference:
    return number_of(where(source.rows, {"MUNICIPALITY": "Scarborough"}))


def street_with_most_ambulance_stations(source: Source) -> Reference:
    street, _ = most_frequent(source.rows, "LINEAR_NAME_FULL")
    return Reference(street, ids(where(source.rows, {"LINEAR_NAME_FULL": street})))


def homes_replaced_by_a_project(source: Source) -> Reference:
    (project,) = picked(
        source.rows,
        'whose IBMS Address is "40 MOCCASIN TRL", with or without spaces around it',
        ("IBMS Address",),
        lambda row: row["IBMS Address"].strip() == "40 MOCCASIN TRL",
    )
    return Reference(int(project["Total Rental Homes Replaced"]), ids([project]))


def latest_approval_in_a_ward(source: Source) -> Reference:
    ward = where(source.rows, {"(Post 2018) Ward": 8})
    return cell(highest(ward, "City Council Approval Date"), "IBMS Address")


def entries_in_the_ward_of_an_entry(source: Source) -> Reference:
    (project,) = picked(
        source.rows,
        'whose IBMS Address is "871-873 SHEPPARD AVE W", with or without spaces around it',
        ("IBMS Address",),
        lambda row: row["IBMS Address"].strip() == "871-873 SHEPPARD AVE W",
    )
    return number_of(where(source.rows, {"(Post 2018) Ward": project["(Post 2018) Ward"]}))


def cats_with_a_name_in_a_year(source: Source) -> Reference:
    name = {"ANIMAL_TYPE": "CAT", "Year": "2023", "ANIMAL_NAME": "PEPPER"}
    return cell(the_row(source.rows, name), "AnimalCnt")


def year_of_the_highest_count_of_a_name(source: Source) -> Reference:
    row = highest(source.rows, "AnimalCnt")
    return Reference(int(row["Year"]), ids([row]))


def dogs_with_the_most_popular_cat_name(source: Source) -> Reference:
    cats = where(source.rows, {"ANIMAL_TYPE": "CAT", "Year": "2020"})
    cat = highest(cats, "AnimalCnt")
    same_name = {"ANIMAL_TYPE": "DOG", "Year": "2020", "ANIMAL_NAME": cat["ANIMAL_NAME"]}
    dog = the_row(source.rows, same_name)
    return Reference(dog["AnimalCnt"], ids([cat, dog]))


def refresh_rate_of_the_accessible_stall_dataset(source: Source) -> Reference:
    return field(source, "refresh_rate")


def type_a_stalls_at_a_car_park(source: Source) -> Reference:
    return number_of(where(source.rows, {"CP_ID_TEXT": "853", "AODA_TYPE": "A"}))


def car_park_with_most_accessible_stalls(source: Source) -> Reference:
    car_park, _ = most_frequent(source.rows, "CP_ID_NUM")
    return Reference(car_park, ids(where(source.rows, {"CP_ID_NUM": car_park})))


def rinks_and_trails_the_description_counts(source: Source) -> Reference:
    counted = said_in(source.dataset["notes"], r"approximately (\d+) ice pads and skating trails")
    return Reference(int(counted.value))


def rinks_with_boards_in_an_area(source: Source) -> Reference:
    conditions = {"Community Council Area": "Toronto and East York", "Boards (Ice Rink)": "Yes"}
    return number_of(where(source.rows, conditions))


def ward_with_most_rinks_and_trails(source: Source) -> Reference:
    ward, _ = most_frequent(source.rows, "Ward")
    return Reference(int(ward), ids(where(source.rows, {"Ward": ward})))


def size_of_an_installation(source: Source) -> Reference:
    return cell(the_row(source.rows, {"BUILDING_NAME": "F.J. Horgan PV System"}), "SIZE_INSTALL")


def building_with_the_smallest_installation(source: Source) -> Reference:
    return cell(lowest(source.rows, "SIZE_INSTALL"), "BUILDING_NAME")


def installations_in_the_ward_of_a_building(source: Source) -> Reference:
    building = the_row(source.rows, {"BUILDING_NAME": "Finch Yard"})
    return number_of(where(source.rows, {"WARD": building["WARD"]}))


def address_of_a_speed_sign(source: Source) -> Reference:
    return cell(the_row(source.rows, {"sign_id": "552"}), "address")


def speed_sign_started_last(source: Source) -> Reference:
    sign = highest(source.rows, "start_date")
    return Reference(int(sign["sign_id"]), ids([sign]))


def signs_with_a_limit_of_30_in_the_ward_of_a_sign(source: Source) -> Reference:
    sign = the_row(source.rows, {"sign_id": "268"})
    return number_of(where(source.rows, {"ward_no": sign["ward_no"], "speed_limit": "30"}))


def section_that_owns_the_outfall_dataset(source: Source) -> Reference:
    return field(source, "owner_section")


def outfalls_of_a_flow_type(source: Source) -> Reference:
    return number_of(where(source.rows, {"Sewer Outfall Flow Type": "SCSO"}))


def share_of_storm_outfalls(source: Source) -> Reference:
    storm = where(source.rows, {"Sewer Outfall Flow Type": "Storm"})
    share = percentage(
        len(storm), len(source.rows), "Took the rows kept as a percentage of all rows of the table"
    )
    return Reference(round(share, 2), ids(source.rows))


def recycling_day_in_a_week(source: Source) -> Reference:
    week = {"Calendar": "Friday1", "WeekStarting": "2022-01-14T00:00:00"}
    return cell(the_row(source.rows, week), "Recycling")


def last_yard_waste_week(source: Source) -> Reference:
    weeks = where(source.rows, {"Calendar": "Friday1", "YardWaste": "F"})
    return cell(highest(weeks, "WeekStarting"), "WeekStarting")


def garbage_week_after_the_saturday_one(source: Source) -> Reference:
    saturday = the_row(source.rows, {"Garbage": "S"})
    later = picked(
        where(source.rows, {"Calendar": saturday["Calendar"]}),
        f"whose WeekStarting is after {saturday['WeekStarting']}",
        ("WeekStarting",),
        lambda row: row["WeekStarting"] > saturday["WeekStarting"],
    )
    collected = picked(
        later, 'whose Garbage is not "0"', ("Garbage",), lambda row: row["Garbage"] != "0"
    )
    following = lowest(collected, "WeekStarting")
    # Not needed for the answer: it shows a reader what was passed over.
    picked(
        later,
        f"whose WeekStarting is before {following['WeekStarting']}, to show what was passed over",
        ("WeekStarting", "Garbage"),
        lambda row: row["WeekStarting"] < following["WeekStarting"],
    )
    return Reference(following["WeekStarting"].partition("T")[0], ids([saturday, following]))


def map_that_shows_the_spatial_version(source: Source) -> Reference:
    return said_in(source.dataset["notes"], r"displayed on the public \[(.+?)\]")


def local_roads_in_etobicoke(source: Source) -> Reference:
    return number_of(where(source.rows, {"district": "ETOBICOKE", "roadType": "Local"}))


def speed_humps_in_total(source: Source) -> Reference:
    return Reference(total(source.rows, "numSpeedHumps"), ids(source.rows))


def raters_of_an_idea(source: Source) -> Reference:
    return cell(
        the_row(source.rows, {"Title": "Dynamic traffic lights for cycling"}), "# of Raters"
    )


def idea_with_most_comments(source: Source) -> Reference:
    return cell(highest(source.rows, "# of Comments"), "Title")


def ideas_from_the_workshop_of_the_most_rated_one(source: Source) -> Reference:
    most_rated = highest(source.rows, "# of Raters")
    return number_of(where(source.rows, {"Workshop #": most_rated["Workshop #"]}))


REFERENCES: dict[str, Script] = {
    "held-01": division_that_publishes_the_coworking_dataset,
    "held-02": spaces_for_all_clients_in_technology,
    "held-03": spaces_in_the_largest_client_group_after_all,
    "held-04": refresh_rate_of_the_ambulance_dataset,
    "held-05": ambulance_stations_in_scarborough,
    "held-06": street_with_most_ambulance_stations,
    "held-07": homes_replaced_by_a_project,
    "held-08": latest_approval_in_a_ward,
    "held-09": entries_in_the_ward_of_an_entry,
    "held-10": cats_with_a_name_in_a_year,
    "held-11": year_of_the_highest_count_of_a_name,
    "held-12": dogs_with_the_most_popular_cat_name,
    "held-13": refresh_rate_of_the_accessible_stall_dataset,
    "held-14": type_a_stalls_at_a_car_park,
    "held-15": car_park_with_most_accessible_stalls,
    "held-16": rinks_and_trails_the_description_counts,
    "held-17": rinks_with_boards_in_an_area,
    "held-18": ward_with_most_rinks_and_trails,
    "held-19": size_of_an_installation,
    "held-20": building_with_the_smallest_installation,
    "held-21": installations_in_the_ward_of_a_building,
    "held-22": address_of_a_speed_sign,
    "held-23": speed_sign_started_last,
    "held-24": signs_with_a_limit_of_30_in_the_ward_of_a_sign,
    "held-25": section_that_owns_the_outfall_dataset,
    "held-26": outfalls_of_a_flow_type,
    "held-27": share_of_storm_outfalls,
    "held-28": recycling_day_in_a_week,
    "held-29": last_yard_waste_week,
    "held-30": garbage_week_after_the_saturday_one,
    "held-31": map_that_shows_the_spatial_version,
    "held-32": local_roads_in_etobicoke,
    "held-33": speed_humps_in_total,
    "held-34": raters_of_an_idea,
    "held-35": idea_with_most_comments,
    "held-36": ideas_from_the_workshop_of_the_most_rated_one,
}
