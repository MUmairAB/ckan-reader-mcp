"""Reference scripts for the reserve questions."""

from eval.questions.references.reading import (
    NO_VALUE,
    Reference,
    Script,
    Source,
    cell,
    field,
    highest,
    ids,
    number_of,
    said_in,
    the_row,
    where,
)


def division_that_publishes_the_project_pipeline(source: Source) -> Reference:
    return field(source, "owner_division")


def smallest_projects_sourced_by_tender(source: Source) -> Reference:
    conditions = {"Sourcing Type": "RFT", "Estimated Range": "Up to $5M"}
    return number_of(where(source.rows, conditions))


def average_term_of_the_largest_projects(source: Source) -> Reference:
    rows = where(source.rows, {"Estimated Range": "Over $50M"})
    months = [int(row["Estimated Contract Term (Months)"]) for row in rows]
    return Reference(round(sum(months) / len(months), 2), ids(rows))


def dataset_with_the_branch_addresses(source: Source) -> Reference:
    notes = " ".join(source.dataset["notes"].split())
    return said_in(notes, r"available through the (.+?) dataset")


def study_rooms_at_the_reference_library(source: Source) -> Reference:
    conditions = {"Type": "Study Pod or Study Room", "Branch Code": "TRL"}
    return number_of(where(source.rows, conditions))


def seats_in_all_library_theatres(source: Source) -> Reference:
    rows = where(source.rows, {"Type": "Theatres"})
    return Reference(sum(int(row["MaxCapacity"]) for row in rows), ids(rows))


def library_operating_cost_per_person(source: Source) -> Reference:
    measure = {"Measure Name": "Library Operating Cost per Capita"}
    return cell(the_row(source.rows, measure), "Result")


def library_community_measure_with_the_highest_result(source: Source) -> Reference:
    conditions = {"Program Area": "Libraries", "Measure Category": "Community Impact"}
    return cell(highest(where(source.rows, conditions), "Result"), "Measure Name")


def measures_in_the_area_of_the_highest_service_result(source: Source) -> Reference:
    top = highest(where(source.rows, {"Measure Category": "Customer Service"}), "Result")
    return number_of(where(source.rows, {"Program Area": top["Program Area"]}))


def day_a_red_light_camera_was_activated(source: Source) -> Reference:
    camera = the_row(source.rows, {"NAME": "Church St And Carlton St"})
    return Reference(camera["ACTIVATION_DATE"].partition("T")[0], ids([camera]))


def red_light_camera_activated_last(source: Source) -> Reference:
    return cell(highest(source.rows, "ACTIVATION_DATE"), "NAME")


def cameras_in_the_district_of_a_camera(source: Source) -> Reference:
    camera = the_row(source.rows, {"NAME": "Black Creek Dr And Trethewey Dr"})
    return number_of(where(source.rows, {"DISTRICT": camera["DISTRICT"]}))


def year_a_development_was_built(source: Source) -> Reference:
    return cell(the_row(source.rows, {"DEV_NAME": "River Street (110)"}), "YR_BUILT")


def development_with_the_tallest_building(source: Source) -> Reference:
    return cell(highest(source.rows, "FLR_ABV_GR"), "DEV_NAME")


def buildings_in_the_police_division_of_the_largest(source: Source) -> Reference:
    largest = highest(source.rows, "TTL_RES_UNIT")
    return number_of(where(source.rows, {"POLICE_DIV": largest["POLICE_DIV"]}))


def section_that_owns_the_transit_community_dataset(source: Source) -> Reference:
    return field(source, "owner_section")


def approved_sites_on_the_ontario_line(source: Source) -> Reference:
    conditions = {"ACTIVE": "Zoning Approved", "TRANSIT_LINE": "Ontario Line"}
    return number_of(where(source.rows, conditions))


def transit_lines_with_sites(source: Source) -> Reference:
    # The dataset's other table has the same column under a shortened name.
    column = next(name for name in source.rows[0] if name.startswith("TRANSIT_LI"))
    lines = {row[column] for row in source.rows if row[column] not in NO_VALUE}
    return Reference(len(lines), ids(source.rows))


REFERENCES: dict[str, Script] = {
    "res-01": division_that_publishes_the_project_pipeline,
    "res-02": smallest_projects_sourced_by_tender,
    "res-03": average_term_of_the_largest_projects,
    "res-04": dataset_with_the_branch_addresses,
    "res-05": study_rooms_at_the_reference_library,
    "res-06": seats_in_all_library_theatres,
    "res-07": library_operating_cost_per_person,
    "res-08": library_community_measure_with_the_highest_result,
    "res-09": measures_in_the_area_of_the_highest_service_result,
    "res-10": day_a_red_light_camera_was_activated,
    "res-11": red_light_camera_activated_last,
    "res-12": cameras_in_the_district_of_a_camera,
    "res-13": year_a_development_was_built,
    "res-14": development_with_the_tallest_building,
    "res-15": buildings_in_the_police_division_of_the_largest,
    "res-16": section_that_owns_the_transit_community_dataset,
    "res-17": approved_sites_on_the_ontario_line,
    "res-18": transit_lines_with_sites,
}
