"""The frozen portal: which action is answered by what."""

import json
from collections.abc import Mapping
from urllib.parse import urlsplit

from ckan_reader_mcp.upstream.frozen import replies, rows
from ckan_reader_mcp.upstream.frozen.catalogue import Catalogue
from ckan_reader_mcp.upstream.frozen.parameters import check_texts
from ckan_reader_mcp.upstream.portal import PortalReply
from ckan_reader_mcp.upstream.snapshot import Snapshot

# The recorded portal answers calls to this action with its "not found" page.
BLOCKED_ACTION = "datastore_search_sql"
TOO_DEEP = "The frozen portal cannot read a query with this many words or brackets"


class FrozenPortal:
    """A `Portal` that answers from a snapshot."""

    def __init__(self, snapshot: Snapshot) -> None:
        self._snapshot = snapshot
        self._api_base = snapshot.manifest.api_base
        self._action_path = urlsplit(self._api_base).path
        self._catalogue = Catalogue(snapshot)
        self._tables: dict[str, rows.Table] = {}
        self._actions = {
            "datastore_info": self._describe_table,
            "datastore_search": self._search_rows,
            "package_list": lambda params: json.dumps(self._catalogue.names(params)),
            "package_search": lambda params: json.dumps(self._catalogue.search(params)),
            "package_show": lambda params: json.dumps(self._catalogue.show(params)),
            "resource_show": lambda params: json.dumps(self._catalogue.resource(params)),
        }

    async def get(self, action: str, params: Mapping[str, str]) -> PortalReply:
        """Return what the recorded portal would answer to `action` called with `params`."""
        written = self._answer(action, params)
        return PortalReply(*written, retrieved_at=self._snapshot.manifest.recorded_to)

    def _answer(self, action: str, params: Mapping[str, str]) -> replies.WrittenReply:
        if action == BLOCKED_ACTION:
            return replies.not_found_page()
        answer = self._actions.get(action)
        if answer is None:
            return replies.unknown_action(action)
        try:
            check_texts(params)
            return replies.success(self._api_base, action, answer(params))
        except replies.RequestRefusedError as refused:
            return replies.refusal(self._api_base, action, refused)
        except replies.NotFoundError:
            return replies.not_found_page()
        except replies.PortalFailureError:
            return replies.server_error_page()
        except RecursionError:
            # Queries are read and searched one level at a time, about a thousand deep.
            refused = replies.RequestRefusedError({"query": [TOO_DEEP]})
            return replies.refusal(self._api_base, action, refused)

    def _table(self, resource_id: str) -> rows.Table:
        if resource_id not in self._tables:
            recorded = self._snapshot.table(resource_id)
            if recorded is None:
                raise replies.NotFoundError
            self._tables[resource_id] = rows.Table(resource_id, recorded)
        return self._tables[resource_id]

    def _describe_table(self, params: Mapping[str, str]) -> str:
        return rows.describe(self._table(rows.table_id(params)))

    def _search_rows(self, params: Mapping[str, str]) -> str:
        request = rows.read_request(params)
        return rows.search(self._table(request.resource_id), request, self._action_path)
