"""Contact details and named individuals are kept out of what is published."""

import pytest

from eval.harness.screening import (
    EMAIL_PLACEHOLDER,
    PHONE_NUMBER,
    holds_email_address,
    mask_email_addresses,
    personal_column,
    published_fields,
)


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("mail a.b-c+d@city.example.org now", f"mail {EMAIL_PLACEHOLDER} now"),
        ("two: a@b.ca, c@d.co.uk.", f"two: {EMAIL_PLACEHOLDER}, {EMAIL_PLACEHOLDER}."),
        ("no address @ here, 5@home", "no address @ here, 5@home"),
    ],
)
def test_email_addresses_are_masked_in_text(text: str, masked: str) -> None:
    assert mask_email_addresses(text) == masked


def test_masking_reaches_nested_values_and_leaves_other_types_alone() -> None:
    value = {"a": ["x@y.org", 3, None, {"b": "see x@y.org"}], "c": True}

    assert mask_email_addresses(value) == {
        "a": [EMAIL_PLACEHOLDER, 3, None, {"b": f"see {EMAIL_PLACEHOLDER}"}],
        "c": True,
    }


@pytest.mark.parametrize(
    ("text", "is_found"),
    [
        ("416-555-0123", True),
        ("(416) 555-0123", True),
        ("(416)555.0123", True),
        ("+1 416 555 0123 ext. 4", True),
        ("Tel:1-800-555-0123", True),
        ("(416)-555-0123", True),
        ("416 - 555 - 0123", True),
        ("416/555-0123", True),
        ("416\u00a0555\u20110123 or 416\u2013555\u20130123", True),
        ("416-555-01234", False),
        ("416, 555, 0123", False),
        ('"notes": "Call\\n416.555.0123"', True),
        ("4165550123", False),
        ("aaaaaaaa-4165-4555-8012-aaaaaaaaaaaa", False),
        ("2015-02-10T00:00:00", False),
        ("-79.4165550, 43.6555012", False),
        ("1416-555-01234", False),
        ("116-555-0123", False),
    ],
)
def test_a_phone_number_is_recognized_by_its_parts(text: str, is_found: bool) -> None:
    assert (PHONE_NUMBER.search(text) is not None) == is_found


def test_an_email_address_in_any_cell_is_found() -> None:
    assert holds_email_address([[1, "Front desk", None], [2, "ask desk@example.org", 4.5]])
    assert not holds_email_address([[1, "Front desk", None], [2, "open 9@5", 4.5]])
    assert not holds_email_address([])


@pytest.mark.parametrize(
    "name",
    [
        "EMAIL",
        "E-mail",
        "email1",
        "CONTACT_EMAIL",
        "OFFICE_PHONE",
        "Telephone",
        "phoneAltExt",
        "Fax",
        "FTH_FAX",
        "CONTACT_NAME",
        "Contact - Last Name",
        "First Name",
        "firstName",
        "LastName",
        "FTH_LAST_NAME",
        "Surname",
        "PC_FULL_NAME",
        "consultant_fullname",
        "Councillor",
        "WARD_COUNCILLOR",
        "WARD_1_COUNSELLOR",
        "Supplier Name",
        "PUBLIC_HEALTH_INSPECTOR",
        "Buyer Name",
        "Client Name",
        "Artist Name",
        "owners_rep1_name",
        "Registered Property Owner",
        "Personal Website",
        "PersonID",
    ],
)
def test_a_column_that_suggests_a_person_or_contact_details_is_named(name: str) -> None:
    fields = [{"id": "_id", "type": "int"}, {"id": name, "type": "text"}]

    assert personal_column(fields) == name


@pytest.mark.parametrize(
    "name",
    [
        "_id",
        "NAME",
        "AREA_NAME",
        "Establishment Name",
        "ANIMAL_NAME",
        "OPERATOR_NAME",
        "Persons_Rescued",
        "EMPLOYEE_COUNT",
        "Expenses using personal funds",
        "SYSTEM_OWNERSHIP",
        "Owner",
        "FAXED",
        "geometry",
    ],
)
def test_other_columns_pass_the_screen(name: str) -> None:
    assert personal_column([{"id": name, "type": "text"}]) is None


def test_withheld_columns_are_left_out_of_their_own_dataset_only() -> None:
    fields = [{"id": name, "type": "text"} for name in ("_id", "BLD_TYPO", "geometry")]

    published = published_fields("toronto-community-housing-data", fields)

    assert [field["id"] for field in published] == ["_id", "BLD_TYPO"]
    assert published_fields("street-trees", fields) == fields
