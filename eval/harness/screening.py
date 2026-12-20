"""Keep contact details and records about private people out of the published snapshot.

The portal's licence grants no right to personal information. Dataset records
carry contact fields, which are removed. Some tables list people or their
contact details, and some hold one row per person, household or home; those
tables are left out whole. Both screens were written by reading this portal's
tables, and both err on the side of leaving a table out.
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
# Matched against a column name in lower case with every run of other
# characters turned into one space, so "CONTACT_NAME" reads "contact name".
PERSONAL_COLUMN = re.compile(
    r"e ?mail|phone|\bfax\b|contact|first ?name|last ?name|surname|full ?name"
    r"|councillor|inspector|buyer|client name|artist name|owners rep|property owner"
    r"|personal website|person ?id"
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
