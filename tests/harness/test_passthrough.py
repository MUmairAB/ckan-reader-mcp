"""The passthrough baseline hands on what the portal says, cut to size, and says when it did."""

import json
import re
from typing import Any

import pytest
from mcp import Client

from eval.harness.agent import RESULT_CHARACTERS
from eval.harness.passthrough import DESCRIPTION, TOOL_NAME, build_passthrough_server, query_text
from tests.support.recorded_answers import toronto_portal, toronto_snapshot

pytestmark = pytest.mark.anyio
LICENCES_TABLE = "4d985c1d-9c7e-4f74-9864-73214f45eb4a"
ONE_ROW = {"resource_id": LICENCES_TABLE, "limit": 1}


async def ask(action: str, params: Any = None) -> tuple[str, bool]:
    """Call the baseline's tool; return the text and whether it is an error."""
    arguments = {"action": action} | ({} if params is None else {"params": params})
    async with Client(build_passthrough_server(toronto_portal())) as client:
        result = await client.call_tool(TOOL_NAME, arguments)
    (block,) = result.content
    assert block.type == "text"
    return block.text, bool(result.is_error)


async def portal_says(action: str, params: dict[str, str]) -> str:
    return (await toronto_portal().get(action, params)).body.decode()


async def test_the_server_has_one_read_only_tool() -> None:
    async with Client(build_passthrough_server(toronto_portal())) as client:
        (tool,) = (await client.list_tools()).tools

    assert tool.name == TOOL_NAME
    assert tool.description == DESCRIPTION
    assert tool.annotations is not None
    assert tool.annotations.read_only_hint
    assert set(tool.input_schema["properties"]) == {"action", "params"}


async def test_a_short_answer_is_the_portals_own_text() -> None:
    text, is_error = await ask("datastore_search", ONE_ROW)

    assert not is_error
    assert text == await portal_says(
        "datastore_search", {"resource_id": LICENCES_TABLE, "limit": "1"}
    )


async def test_a_long_answer_is_cut_to_the_size_allowed_and_says_so() -> None:
    whole = await portal_says("datastore_search", {"resource_id": LICENCES_TABLE})

    text, is_error = await ask("datastore_search", {"resource_id": LICENCES_TABLE})

    assert not is_error
    assert len(text) == RESULT_CHARACTERS
    kept, _, notice = text.partition("\n[Cut here. ")
    assert whole.startswith(kept)
    assert f"The whole answer has {len(whole):,} characters" in notice


@pytest.mark.parametrize(
    ("action", "params", "status", "says"),
    [
        ("datastore_search", {}, 409, "Missing value"),
        ("datastore_search", {**ONE_ROW, "filters": {"YEAR": 2015}}, 409, "YEAR"),
        ("datastore_search", {"resource_id": "marriages"}, 404, "Page not found"),
        ("package_show", {"id": "../../etc/passwd"}, 404, "Page not found"),
        ("datastore_search_sql", {"sql": "select 1"}, 404, "Page not found"),
        ("package_delete", {"id": "tcdsb-schools"}, 400, "Action name not known"),
        ("../package_show", {"id": "tcdsb-schools"}, 400, "Action name not known"),
    ],
)
async def test_what_the_portal_refuses_is_an_error(
    action: str, params: dict[str, Any], status: int, says: str
) -> None:
    text, is_error = await ask(action, params)

    assert is_error
    assert text.startswith(f"HTTP {status}\n")
    assert says in text


@pytest.mark.parametrize(
    ("name", "value", "text"),
    [
        ("q", "parks", "parks"),
        ("limit", 5, "5"),
        ("distinct", True, "true"),
        (
            "filters",
            {"YEAR": 2015, "Name": ["Café", None]},
            '{"YEAR": 2015, "Name": ["Café", null]}',
        ),
        ("facet.field", ["organization"], '["organization"]'),
        ("fields", ["Decision Body", "Term"], "Decision Body,Term"),
        ("fields", "Decision Body,Term", "Decision Body,Term"),
        ("sort", ["Term desc", "_id"], "Term desc,_id"),
    ],
)
def test_parameters_are_written_as_the_portal_reads_them(name: str, value: Any, text: str) -> None:
    assert query_text(name, value) == text


async def test_parameters_may_come_as_json_text_and_empty_ones_are_left_out() -> None:
    expected = await ask("datastore_search", ONE_ROW)

    assert await ask("datastore_search", json.dumps(ONE_ROW)) == expected
    assert await ask("datastore_search", {**ONE_ROW, "sort": None}) == expected


async def test_every_action_the_description_lists_is_answered() -> None:
    actions = re.findall(r"^- (\w+) ", DESCRIPTION, re.MULTILINE)
    schools = next(
        dataset for dataset in toronto_snapshot().datasets if dataset["name"] == "tcdsb-schools"
    )
    params = {
        "package_search": {"q": "parks", "rows": 1, "fl": "name,title,notes,res_name,res_url"},
        "package_show": {"id": schools["name"]},
        "datastore_search": {**ONE_ROW, "records_format": "csv", "distinct": True},
        "datastore_info": {"id": LICENCES_TABLE},
        "resource_show": {"id": schools["resources"][0]["id"]},
        "package_list": {"limit": 3, "offset": 3},
    }

    assert set(actions) == set(params)
    for action in actions:
        text, is_error = await ask(action, params[action])
        assert not is_error, text


async def test_the_total_is_given_without_any_row() -> None:
    text, _ = await ask("datastore_search", {"resource_id": LICENCES_TABLE, "limit": 0})

    result = json.loads(text)["result"]
    assert result["records"] == []
    assert result["total"] == 588
