"""What every source of portal data offers: an answer to one read action.

A live portal and a recorded one are used through this same interface, so
everything built on top of it runs unchanged against either.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class PortalReply:
    """A portal's answer to one action call: status, declared content type and body.

    `retrieved_at` is when the portal itself gave the answer, also if it was
    kept since. A recorded portal gives the end of its recording.
    """

    status: int
    content_type: str
    body: bytes
    retrieved_at: datetime


class Portal(Protocol):
    """A CKAN portal that answers read actions.

    `params` are query-string parameters, already text, as they would appear
    in a GET request to the portal's action API.
    """

    async def get(self, action: str, params: Mapping[str, str]) -> PortalReply:
        """Return the portal's answer to `action` called with `params`."""
        ...
