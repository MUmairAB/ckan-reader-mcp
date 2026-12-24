"""Keep contact details and records about private people out of the published snapshot.

The portal's licence grants no right to personal information. Dataset records
carry contact fields, which are removed. Some tables list people or their
contact details, and some hold one row per person, household or home; those
tables are left out whole. A few tables are useful without the columns that
point to a person or a household; those columns are left out instead. All three
screens were written by reading this portal's tables.
"""

import re
from typing import Any

CONTACT_FIELDS = (
    "author",
    "author_email",
    "maintainer",
    "maintainer_email",
    "owner_email",
    "creator_user_id",
)
EMAIL_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
EMAIL_PLACEHOLDER = "[email address removed]"
# A North American number with its three parts set apart by spaces, dashes, dots,
# slashes or brackets. One without separators looks like any other ten digits.
BETWEEN_PARTS = r"[\s().\-\u2010-\u2015/]{1,3}"
PHONE_NUMBER = re.compile(
    rf"(?<!\d)[2-9]\d{{2}}{BETWEEN_PARTS}[2-9]\d{{2}}{BETWEEN_PARTS}\d{{4}}(?!\d)"
)
# Matched against a column name in lower case with every run of other
# characters turned into one space, so "CONTACT_NAME" reads "contact name".
PERSONAL_COLUMN = re.compile(
    r"e ?mail|phone|\bfax\b|contact|first ?name|last ?name|surname|full ?name"
    r"|councillor|counsellor|supplier|inspector|buyer|client name|artist name|owners rep"
    r"|property owner|personal website|person ?id"
)
SEPARATORS = re.compile(r"[^a-z0-9]+")
# Datasets whose tables passed the column screen but, on reading their rows,
# record an identifiable private person or household: a home address with what
# was applied for or built there, a pet owner's postal code, a named
# contributor, or the death of one person.
PRIVATE_RECORD_DATASETS = frozenset(
    {
        "building-permits-green-roofs",
        "building-permits-solar-hot-water-heaters",
        "dogs-issued-dangerous-dog-orders",
        "local-appeals-body-appeals",
        "multi-tenant-house-licences",
        "open-data-gallery-projects",
        "police-annual-statistical-report-homicide",
        "polls-conducted-by-the-city",
        "properties-requiring-a-cultural-heritage-evaluation-report-under-opa-720",
    }
)

# Columns left out of a table that is otherwise kept, by dataset: suppliers, some
# of whom are private persons; ward councillors; and what places a subsidized
# household in one of the many buildings with a single home.
WITHHELD_COLUMNS = {
    "tobids-non-competitive-contracts": ("Supplier Name", "Supplier Address"),
    "toronto-community-housing-data": ("PSTL_CODE", "MRKT_UNIT", "RGI_UNITS", "geometry"),
    "traffic-control-devices": (
        "WARD_1_COUNSELLOR",
        "WARD_2_COUNSELLOR",
        "WARD_3_COUNSELLOR",
        "WARD_4_COUNSELLOR",
        "WARD_COUNSELLORS",
    ),
}


def published_fields(dataset: str, fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the columns of a dataset's table that may be published."""
    withheld = WITHHELD_COLUMNS.get(dataset, ())
    return [field for field in fields if field.get("id") not in withheld]


def mask_email_addresses(value: Any) -> Any:
    """Return a copy of a JSON value with every e-mail address in its strings masked."""
    if isinstance(value, str):
        return EMAIL_ADDRESS.sub(EMAIL_PLACEHOLDER, value)
    if isinstance(value, list):
        return [mask_email_addresses(item) for item in value]
    if isinstance(value, dict):
        return {key: mask_email_addresses(item) for key, item in value.items()}
    return value


def holds_email_address(records: list[list[Any]]) -> bool:
    """Say whether any cell of a table's rows contains an e-mail address."""
    return any(
        isinstance(cell, str) and EMAIL_ADDRESS.search(cell)
        for record in records
        for cell in record
    )


def personal_column(fields: list[dict[str, Any]]) -> str | None:
    """Return the first column whose name suggests contact details or a named person."""
    for field in fields:
        name = str(field.get("id", ""))
        # "firstName" and "PersonID" are split at the capital before lowering.
        spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).lower()
        if PERSONAL_COLUMN.search(SEPARATORS.sub(" ", spaced)):
            return name
    return None
