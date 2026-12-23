"""Keep a portal's answers for a few minutes, so that one conversation does not
ask the same thing twice."""

import time
from collections import OrderedDict
from collections.abc import Callable, Mapping

from ckan_reader_mcp.upstream.portal import Portal, PortalReply

LIFETIME_SECONDS = 300.0
MAX_KEPT_BYTES = 32 * 1024 * 1024

type _Request = tuple[str, tuple[tuple[str, str], ...]]


class CachedPortal:
    """A `Portal` in front of another that repeats its recent successful answers.

    Answers are held in memory only. A refusal or a failure is never kept.
    """

    def __init__(self, portal: Portal, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._portal = portal
        self._clock = clock
        self._kept: OrderedDict[_Request, tuple[float, PortalReply]] = OrderedDict()
        self._bytes = 0

    async def get(self, action: str, params: Mapping[str, str]) -> PortalReply:
        """Return the kept answer if there is a fresh one, else ask the portal."""
        request = (action, tuple(sorted(params.items())))
        kept = self._kept.get(request)
        if kept is not None:
            expires, reply = kept
            if self._clock() < expires:
                self._kept.move_to_end(request)
                return reply
            self._forget(request)
        reply = await self._portal.get(action, params)
        if reply.status == 200 and len(reply.body) <= MAX_KEPT_BYTES:
            self._forget(request)
            self._kept[request] = (self._clock() + LIFETIME_SECONDS, reply)
            self._bytes += len(reply.body)
            while self._bytes > MAX_KEPT_BYTES:
                self._forget(next(iter(self._kept)))
        return reply

    def _forget(self, request: _Request) -> None:
        """Drop a kept answer, if there is one."""
        kept = self._kept.pop(request, None)
        if kept is not None:
            self._bytes -= len(kept[1].body)
