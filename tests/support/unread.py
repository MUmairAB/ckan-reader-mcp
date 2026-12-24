"""Scripted answers as a network brings them: not read yet when a client gets them."""

from collections.abc import AsyncIterator, Iterable, Mapping

import httpx2


def arriving(
    *pieces: bytes, status: int = 200, headers: Mapping[str, str] | None = None
) -> httpx2.Response:
    """Return an answer whose body arrives in these pieces, exactly as they are."""
    return httpx2.Response(status, headers=headers, content=_one_by_one(pieces))


def unread(answer: httpx2.Response) -> httpx2.Response:
    """Return an answer that is still to be read; one made from bytes counts as read."""
    if not answer.is_stream_consumed:
        return answer
    return arriving(answer.content, status=answer.status_code, headers=answer.headers)


async def _one_by_one(pieces: Iterable[bytes]) -> AsyncIterator[bytes]:
    for piece in pieces:
        yield piece
