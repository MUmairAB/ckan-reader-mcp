"""The committed answers hold what their notice says and nothing that must stay out."""

import json

from eval.harness.build_answers import notice
from eval.harness.screening import CONTACT_FIELDS, EMAIL_ADDRESS
from tests.support.recorded_answers import FIXTURES, recorded_answers, toronto_snapshot

TEXT = (FIXTURES / "answers.jsonl").read_bytes().decode()


def test_there_is_one_answer_for_every_probe() -> None:
    about = json.loads(TEXT.splitlines()[0])

    assert about["answers"] == len(recorded_answers())
    assert about["source"] == toronto_snapshot().manifest.api_base


def test_the_notice_is_the_generated_one() -> None:
    about = json.loads(TEXT.splitlines()[0])
    expected = notice(about["source"], about["recorded_on"], about["answers"])

    assert (FIXTURES / "NOTICE.md").read_bytes().decode() == expected


def test_no_address_contact_field_page_or_statement_is_in_the_answers() -> None:
    assert not EMAIL_ADDRESS.search(TEXT)
    for field in CONTACT_FIELDS:
        assert f'"{field}"' not in TEXT
    for trace in ("<html", "<img", "SELECT ", "tsquery('", "permission_labels", "site_id"):
        assert trace not in TEXT


def test_every_dataset_named_is_in_the_snapshot() -> None:
    known = {dataset["name"] for dataset in toronto_snapshot().datasets}
    named = {
        name for answer in recorded_answers().values() for name in answer.kept.get("names", [])
    }

    assert named
    assert named <= known
