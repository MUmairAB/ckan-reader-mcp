"""Shared fixtures. Importing this file takes the suite offline.

The guard goes in at import, before any test module is collected, so code
that runs while tests are being imported is covered as well.
"""

import pytest

from tests.support import offline

offline.install()


@pytest.fixture
def anyio_backend() -> str:
    """Run async tests on asyncio, the loop the server itself uses."""
    return "asyncio"
