"""Reference scripts for the development questions."""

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
    picked,
    said_in,
    the_row,
    total,
    where,
)


def agenda_items_of_an_executive_committee_meeting(source: Source) -> Reference:
    meeting = {"Decision Body": "Executive Committee", "Meeting Date": "2011-09-19T00:00:00"}
    return cell(the_row(source.rows, meeting), "No. of Agenda Items")


def body_whose_meeting_drew_most_communications(source: Source) -> Reference:
    return cell(highest(source.rows, "No. of Communications"), "Decision Body")


def meetings_of_the_body_with_the_longest_closed_session(source: Source) -> Reference:
    longest = highest(source.rows, "Total Session Hours (closed)")
    return number_of(where(source.rows, {"Decision Body": longest["Decision Body"]}))


def licences_issued_in_scarborough_in_a_month(source: Source) -> Reference:
    month = {"CIVIC_CENTRE": "SC", "TIME_PERIOD": "2015-06"}
    return cell(the_row(source.rows, month), "MARRIAGE_LICENSES")


def month_with_most_licences_at_one_centre(source: Source) -> Reference:
    return cell(highest(source.rows, "MARRIAGE_LICENSES"), "TIME_PERIOD")


def scarborough_licences_in_north_yorks_busiest_month(source: Source) -> Reference:
    busiest = highest(where(source.rows, {"CIVIC_CENTRE": "NY"}), "MARRIAGE_LICENSES")
    same_month = {"CIVIC_CENTRE": "SC", "TIME_PERIOD": busiest["TIME_PERIOD"]}
    row = the_row(source.rows, same_month)
    return Reference(row["MARRIAGE_LICENSES"], ids([busiest, row]))


def address_of_a_drinking_fountain(source: Source) -> Reference:
    fountain = {"AssetName": "Wigmore Park Playground Drinking Fountain"}
    return cell(the_row(source.rows, fountain), "ADDRESS")


def park_of_the_bottle_filling_station_posted_longest_ago(source: Source) -> Reference:
    stations = where(source.rows, {"TYPE": "Bottle Filling Station"})
    return cell(lowest(stations, "PostedDate"), "LOCATION")


def sources_in_the_park_with_the_leaking_fountain(source: Source) -> Reference:
    (leaking,) = picked(
        source.rows,
        'whose Comments contain the word "leaking"',
        ("Comments",),
        lambda row: "leaking" in row["Comments"],
    )
    return number_of(where(source.rows, {"LOCATION": leaking["LOCATION"]}))


def unit_that_owns_the_personnel_dataset(source: Source) -> Reference:
    return field(source, "owner_unit")


def entries_for_a_year(source: Source) -> Reference:
    return number_of(where(source.rows, {"YEAR": 2020}))


def personnel_across_all_commands_in_a_year(source: Source) -> Reference:
    rows = where(source.rows, {"YEAR": 2022})
    return Reference(total(rows, "COUNT_"), ids(rows))


def refresh_rate_of_the_information_pillar_dataset(source: Source) -> Reference:
    return field(source, "refresh_rate")


def information_pillars_temporarily_removed(source: Source) -> Reference:
    conditions = {"ASSETTYPE": "Info Pillar", "STATUS": "Temporarily Removed"}
    return number_of(where(source.rows, conditions))


def business_area_with_most_structures(source: Source) -> Reference:
    area, _ = most_frequent(source.rows, "BIA")
    return Reference(area, ids(where(source.rows, {"BIA": area})))


def dataset_that_replaces_the_retired_one(source: Source) -> Reference:
    return said_in(source.dataset["notes"], r"other, more complete \[(.+?) dataset\]")


def secondary_schools_in_north_york(source: Source) -> Reference:
    conditions = {"MUNICIPALITY": "North York", "TCDSB_LEVEL": "S"}
    return number_of(where(source.rows, conditions))


def municipality_with_most_elementary_schools(source: Source) -> Reference:
    schools = where(source.rows, {"TCDSB_LEVEL": "E"})
    municipality, _ = most_frequent(schools, "MUNICIPALITY")
    return Reference(municipality, ids(where(schools, {"MUNICIPALITY": municipality})))


REFERENCES: dict[str, Script] = {
    "dev-01": agenda_items_of_an_executive_committee_meeting,
    "dev-02": body_whose_meeting_drew_most_communications,
    "dev-03": meetings_of_the_body_with_the_longest_closed_session,
    "dev-04": licences_issued_in_scarborough_in_a_month,
    "dev-05": month_with_most_licences_at_one_centre,
    "dev-06": scarborough_licences_in_north_yorks_busiest_month,
    "dev-07": address_of_a_drinking_fountain,
    "dev-08": park_of_the_bottle_filling_station_posted_longest_ago,
    "dev-09": sources_in_the_park_with_the_leaking_fountain,
    "dev-10": unit_that_owns_the_personnel_dataset,
    "dev-11": entries_for_a_year,
    "dev-12": personnel_across_all_commands_in_a_year,
    "dev-13": refresh_rate_of_the_information_pillar_dataset,
    "dev-14": information_pillars_temporarily_removed,
    "dev-15": business_area_with_most_structures,
    "dev-16": dataset_that_replaces_the_retired_one,
    "dev-17": secondary_schools_in_north_york,
    "dev-18": municipality_with_most_elementary_schools,
}
