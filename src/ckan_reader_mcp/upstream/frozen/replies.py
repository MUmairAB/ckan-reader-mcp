"""Write the frozen portal's answers in the recorded portal's wire format.

A successful answer and a refusal are JSON envelopes with the portal's own
key order and spacing. An unknown table, dataset or resource, and a request
the portal's software fails on, are answered by a proxy in front of the portal
with an HTML page. That page carries the City's logo, which the data licence
does not cover, so it is not reproduced: the pages below are stand-ins written
for this project, with the same status, content type and title.
"""

import json
from collections.abc import Mapping
from typing import Any, NamedTuple

JSON_CONTENT_TYPE = "application/json;charset=utf-8"
HTML_CONTENT_TYPE = "text/html"
VALIDATION_ERROR = "Validation Error"
NOT_FOUND_TITLE = "403/404 Error"
SERVER_ERROR_TITLE = "500 Error"
STAND_IN_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
</head>
<body>
<h1>{heading}</h1>
<p>This page stands in for the error page of the recorded portal.</p>
</body>
</html>
"""


class WrittenReply(NamedTuple):
    """An answer as the portal would send it: status, content type and body."""

    status: int
    content_type: str
    body: bytes


class RequestRefusedError(Exception):
    """The portal refuses a request and says what is wrong with it.

    `errors` maps what was wrong (usually a parameter name) to the portal's
    messages about it.
    """

    def __init__(
        self, errors: Mapping[str, Any], *, status: int = 409, kind: str = VALIDATION_ERROR
    ) -> None:
        super().__init__(kind)
        self.errors = dict(errors)
        self.status = status
        self.kind = kind


class NotFoundError(Exception):
    """The portal has no such table, dataset or resource."""


class PortalFailureError(Exception):
    """The portal's software fails on this request instead of refusing it."""


def query_refusal(database_message: str) -> RequestRefusedError:
    """Build the refusal for a query the database rejects.

    The portal passes on the database's whole message and the SQL statement;
    the frozen portal gives the message's first line only.
    """
    return RequestRefusedError(
        {"query": ["Invalid query"], "info": {"orig": [f"{database_message}\n"]}}
    )


def invalid_value(parameter: str, value: object) -> RequestRefusedError:
    """Build the refusal for a parameter value that does not fit the table."""
    return RequestRefusedError({parameter: [f'invalid value "{value}"']})


def _help_address(api_base: str, action: str) -> str:
    return f"{api_base}/help_show?name={action}"


def _json_reply(status: int, body: str) -> WrittenReply:
    return WrittenReply(status=status, content_type=JSON_CONTENT_TYPE, body=body.encode())


def success(api_base: str, action: str, result_text: str) -> WrittenReply:
    """Wrap a result, already written as JSON text, in the portal's envelope.

    `api_base` is the address the portal's actions are called at.
    """
    help_text = json.dumps(_help_address(api_base, action))
    return _json_reply(200, f'{{"help": {help_text}, "success": true, "result": {result_text}}}')


def refusal(api_base: str, action: str, refused: RequestRefusedError) -> WrittenReply:
    """Write a refusal as the portal does: the errors, then their kind."""
    envelope = {
        "help": _help_address(api_base, action),
        "error": {**refused.errors, "__type": refused.kind},
        "success": False,
    }
    return _json_reply(refused.status, json.dumps(envelope))


def unknown_action(action: str) -> WrittenReply:
    """Answer a call to an action the frozen portal does not have."""
    return _json_reply(400, json.dumps(f"Bad request - Action name not known: {action}"))


def _page(status: int, title: str, heading: str) -> WrittenReply:
    body = STAND_IN_PAGE.format(title=title, heading=heading)
    return WrittenReply(status=status, content_type=HTML_CONTENT_TYPE, body=body.encode())


def not_found_page() -> WrittenReply:
    """Return the stand-in for the page the portal's proxy sends with status 404."""
    return _page(404, NOT_FOUND_TITLE, "Page not found")


def server_error_page() -> WrittenReply:
    """Return the stand-in for the page the portal's proxy sends with status 500."""
    return _page(500, SERVER_ERROR_TITLE, "Server error")
