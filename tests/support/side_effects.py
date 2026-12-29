"""Notice when code writes to the disk or starts a program."""

import os
import sys
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

WRITING = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
# The names Python gives these actions; see "Audit events table" in its documentation.
CHANGES = {
    "os.chmod",
    "os.chown",
    "os.link",
    "os.mkdir",
    "os.remove",
    "os.rename",
    "os.rmdir",
    "os.symlink",
    "os.truncate",
    "os.utime",
}
STARTS = {
    "os.exec",
    "os.fork",
    "os.forkpty",
    "os.posix_spawn",
    "os.spawn",
    "os.startfile",
    "os.system",
    "pty.spawn",
    "subprocess.Popen",
}

_noted: list[str] | None = None
_installed = False


def _note(event: str, arguments: tuple[Any, ...]) -> None:
    """Keep an event that changes a file or starts a program."""
    if _noted is None:
        return
    if event == "open":
        path, _, flags = arguments
        # Python keeps the compiled form of a module when it first imports it.
        if flags & WRITING and "__pycache__" not in str(path):
            _noted.append(f"open {path}")
    elif event in CHANGES | STARTS and "__pycache__" not in str(arguments):
        _noted.append(event)


@contextmanager
def noted_side_effects() -> Generator[list[str]]:
    """Collect what is written and started, by any thread, until the block ends."""
    global _installed, _noted
    if not _installed:
        # An audit hook cannot be taken out again, so it stays and does nothing between blocks.
        sys.addaudithook(_note)
        _installed = True
    noted = _noted = []
    try:
        yield noted
    finally:
        _noted = None
