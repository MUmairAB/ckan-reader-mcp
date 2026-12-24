"""Keep a portal's answers for a few minutes, so that one conversation does not
ask the same thing twice."""

import time
from collections import OrderedDict
from collections.abc import Callable, Mapping

from ckan_reader_mcp.upstream.portal import PortalReply

LIFETIME_SECONDS = 300.0
MAX_KEPT_BYTES = 32 * 1024 * 1024

type _Request = tuple[str, str, tuple[tuple[str, str], ...]]


class AnswerCache:
    """Recent answers, in memory only, each under the key of the portal that gave it.

    Whoever keeps an answer here has read it and found it good.
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._kept: OrderedDict[_Request, tuple[float, PortalReply]] = OrderedDict()
        self._bytes = 0

    def find(self, portal: str, action: str, params: Mapping[str, str]) -> PortalReply | None:
        """Return the answer kept for a request, if there is one and it is recent."""
        request = _request(portal, action, params)
        kept = self._kept.get(request)
        if kept is None:
            return None
        expires, reply = kept
        if self._clock() >= expires:
            self._forget(request)
            return None
        self._kept.move_to_end(request)
        return reply

    def keep(self, portal: str, action: str, params: Mapping[str, str], reply: PortalReply) -> None:
        """Keep an answer; the ones used longest ago make room for it."""
        if len(reply.body) > MAX_KEPT_BYTES:
            return
        request = _request(portal, action, params)
        self._forget(request)
        self._kept[request] = (self._clock() + LIFETIME_SECONDS, reply)
        self._bytes += len(reply.body)
        while self._bytes > MAX_KEPT_BYTES:
            self._forget(next(iter(self._kept)))

    def _forget(self, request: _Request) -> None:
        """Drop a kept answer, if there is one."""
        kept = self._kept.pop(request, None)
        if kept is not None:
            self._bytes -= len(kept[1].body)


def _request(portal: str, action: str, params: Mapping[str, str]) -> _Request:
    return portal, action, tuple(sorted(params.items()))
