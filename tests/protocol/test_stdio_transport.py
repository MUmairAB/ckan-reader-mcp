"""On stdio, standard output carries protocol messages and nothing else."""

import json
import subprocess

from ckan_reader_mcp.server import SERVER_NAME
from tests.support.offline import REPOSITORY_ROOT, child_command
from tests.support.raw_requests import INITIALIZE_REQUEST

EXIT_TIMEOUT_SECONDS = 30
MARKER = "marker-7f3a91"


def run_server_with_input(text: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Start the server, send `text` on standard input, close it and collect the output."""
    return subprocess.run(
        child_command("ckan_reader_mcp", *arguments),
        input=text,
        capture_output=True,
        encoding="utf-8",
        timeout=EXIT_TIMEOUT_SECONDS,
        cwd=REPOSITORY_ROOT,
        check=False,
    )


def test_standard_output_holds_only_protocol_messages() -> None:
    # A valid request, then a line that is not JSON at all. Debug logging is on,
    # so anything the server logs about either would show up if it went to
    # standard output.
    completed = run_server_with_input(
        json.dumps(INITIALIZE_REQUEST) + "\nthis is not json\n", "--log-level", "DEBUG"
    )

    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    messages = [json.loads(line) for line in lines]
    assert all(message.get("jsonrpc") == "2.0" for message in messages)
    answers = [message for message in messages if message.get("id") == 1]
    assert len(answers) == 1
    assert answers[0]["result"]["serverInfo"]["name"] == SERVER_NAME


def test_request_text_stays_out_of_the_log_at_the_default_level() -> None:
    malformed_request = f"{MARKER} is not json\n"

    # Debug logging does repeat malformed input, which is what makes the
    # default-level check below mean something.
    assert MARKER in run_server_with_input(malformed_request, "--log-level", "DEBUG").stderr
    assert MARKER not in run_server_with_input(malformed_request).stderr


def test_server_exits_cleanly_when_standard_input_closes() -> None:
    completed = run_server_with_input("")
    assert completed.returncode == 0
    assert completed.stdout == ""
