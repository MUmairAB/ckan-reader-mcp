"""Fixtures shared by the evaluation-harness tests."""

from pathlib import Path

import httpx2
import pytest

from eval.harness import run
from eval.harness.conditions import CONDITIONS
from eval.harness.polite_client import PoliteClient
from eval.harness.record import record_catalogue, record_rows, record_samples, request_log
from tests.harness.fake_ollama import FakeOllama, run_command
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


def spoiled_baseline(condition: str, question: str, seed: int) -> str | None:
    """Fail the baseline on dev-02 and dev-04, and once on dev-03."""
    if condition == "passthrough":
        if question == "dev-02" and seed < 3:
            return "ANSWER: something else"
        if question == "dev-03" and seed == 1:
            return "ANSWER: N/A"
        if question == "dev-04":
            return "I could not find it."
    return None


@pytest.fixture(scope="session")
def finished_runs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """The record files of three complete runs of a scripted model, one per condition."""
    directory = tmp_path_factory.mktemp("runs")
    files = {condition: directory / f"{condition}.jsonl" for condition in CONDITIONS}
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(run, "build_http_client", FakeOllama(spoiled_baseline).client)
        patched.setattr(run, "measured_commit", lambda: "c0" * 20)
        patched.setattr(run, "machine", lambda: "A test machine")
        for condition, file in files.items():
            assert run.main(run_command(file, condition)) == 0
    return files
