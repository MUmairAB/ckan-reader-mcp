"""A small CKAN portal that lives in memory, for testing the recorder without a network."""

import json
from collections.abc import Callable
from typing import Any

import httpx2

from eval.harness.record import OPEN_LICENCE_ID

BICYCLE_TABLE = "11111111-1111-4111-8111-111111111111"
TREE_TABLE = "22222222-2222-4222-8222-222222222222"
BROKEN_TABLE = "33333333-3333-4333-8333-333333333333"
UNLICENSED_TABLE = "44444444-4444-4444-8444-444444444444"
FILE_RESOURCE = "55555555-5555-4555-8555-555555555555"
CONTACT_TABLE = "66666666-6666-4666-8666-666666666666"
STAFF_TABLE = "77777777-7777-4777-8777-777777777777"
PERMIT_TABLE = "88888888-8888-4888-8888-888888888888"
CKAN_VERSION = "2.11.3"

type Handler = Callable[[httpx2.Request], httpx2.Response]


def dataset(name: str, licence: str, resources: list[dict[str, Any]]) -> dict[str, Any]:
    """Build a dataset record with the fields the recorder reads."""
    return {
        "id": f"id-of-{name}",
        "name": name,
        "title": name.replace("-", " ").title(),
        "notes": "Questions go to desk@example.org or the counter.",
        "license_id": licence,
        "author": "A. Person",
        "author_email": "a.person@example.org",
        "maintainer": None,
        "maintainer_email": "a.person@example.org",
        "owner_email": "a.person@example.org",
        "creator_user_id": "00000000-0000-4000-8000-000000000000",
        "resources": resources,
    }


def resource(resource_id: Any, *, queryable: bool) -> dict[str, Any]:
    """Build a resource record."""
    return {"id": resource_id, "name": "rows", "datastore_active": queryable}


class FakePortal:
    """Answer `package_search` and `datastore_search` from data held in memory."""

    def __init__(self) -> None:
        self.datasets = [
            dataset(
                "bicycle-shops",
                OPEN_LICENCE_ID,
                [
                    resource(BICYCLE_TABLE, queryable=True),
                    resource(FILE_RESOURCE, queryable=False),
                ],
            ),
            dataset("street-trees", OPEN_LICENCE_ID, [resource(TREE_TABLE, queryable=True)]),
            dataset("broken-table", OPEN_LICENCE_ID, [resource(BROKEN_TABLE, queryable=True)]),
            dataset(
                "building-permits-green-roofs",
                OPEN_LICENCE_ID,
                [resource(PERMIT_TABLE, queryable=True)],
            ),
            dataset("contact-list", OPEN_LICENCE_ID, [resource(CONTACT_TABLE, queryable=True)]),
            dataset("odd-identifiers", OPEN_LICENCE_ID, [resource("../escape", queryable=True)]),
            dataset("other-licence", "notspecified", [resource(UNLICENSED_TABLE, queryable=True)]),
            dataset("staff-directory", OPEN_LICENCE_ID, [resource(STAFF_TABLE, queryable=True)]),
        ]
        self.tables = {
            BICYCLE_TABLE: [{"_id": number, "NAME": f"Shop {number}"} for number in range(1, 8)],
            TREE_TABLE: [{"_id": number, "SPECIES": "Maple"} for number in range(1, 4)],
            PERMIT_TABLE: [{"_id": 1, "STREET_NUM": "4", "STREET_NAME": "ELM", "STATUS": "Closed"}],
            STAFF_TABLE: [{"_id": 1, "First Name": "A.", "Last Name": "Person", "Unit": "Parks"}],
            CONTACT_TABLE: [
                {"_id": 1, "NAME": "Front desk", "NOTE": "None"},
                {"_id": 2, "NAME": "Records", "NOTE": "write to records@example.org"},
            ],
        }
        self.requests: list[httpx2.Request] = []

    def transport(self) -> httpx2.MockTransport:
        """Return a transport that routes requests to this portal."""
        return httpx2.MockTransport(self.handle)

    def calls(self, action: str) -> list[dict[str, str]]:
        """Return the parameters of every call made to `action` so far."""
        return [
            dict(request.url.params)
            for request in self.requests
            if request.url.path.endswith(f"/{action}")
        ]

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        """Answer one request."""
        self.requests.append(request)
        action = request.url.path.rsplit("/", 1)[-1]
        params = request.url.params
        if action == "status_show":
            return success({"ckan_version": CKAN_VERSION, "site_title": "A portal"})
        if action == "package_search":
            start = int(params["start"])
            page = sorted(self.datasets, key=lambda item: item["name"])
            results = page[start : start + int(params["rows"])]
            return success({"count": len(self.datasets), "results": results})
        if action == "datastore_search":
            return self.search_table(params)
        return httpx2.Response(400, json=f"Bad request - Action name not known: {action}")

    def search_table(self, params: httpx2.QueryParams) -> httpx2.Response:
        """Answer a row query, or fail the way the real portal does for a missing table."""
        rows = self.tables.get(params["resource_id"])
        if rows is None:
            return httpx2.Response(404, html="<html><title>403/404 Error</title></html>")
        offset = int(params.get("offset", "0"))
        page = rows[offset : offset + int(params["limit"])]
        fields = [{"id": name, "type": "int" if name == "_id" else "text"} for name in rows[0]]
        return success({"fields": fields, "records": page, "total": len(rows)})


def success(result: dict[str, Any]) -> httpx2.Response:
    """Wrap a result the way the action API does."""
    return httpx2.Response(200, content=json.dumps({"success": True, "result": result}).encode())
