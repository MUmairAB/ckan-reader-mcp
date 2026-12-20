"""Fixtures shared by the evaluation-harness tests."""

from pathlib import Path

import httpx2
import pytest

from eval.harness.polite_client import PoliteClient
from eval.harness.record import record_catalogue, record_rows, record_samples, request_log
from tests.harness.fake_portal import FakePortal


@pytest.fixture
def portal() -> FakePortal:
    """A small portal held in memory."""
    return FakePortal()


@pytest.fixture
def client(portal: FakePortal, tmp_path: Path) -> PoliteClient:
    """A recording client connected to the fake portal that does not wait between requests."""
    return PoliteClient(
        httpx2.Client(transport=portal.transport()),
        sleep=lambda _seconds: None,
        on_request=request_log(tmp_path),
    )


@pytest.fixture
def recording(client: PoliteClient, tmp_path: Path) -> Path:
    """A complete recording of the fake portal: catalogue, samples and rows."""
    record_catalogue(client, tmp_path)
    record_samples(client, tmp_path)
    record_rows(client, tmp_path, max_rows=100, max_bytes=100_000)
    return tmp_path
