"""The command line chooses a transport and refuses unsafe settings."""

from typing import Any

import pytest
from mcp.server import MCPServer

from ckan_reader_mcp import __version__
from ckan_reader_mcp.cli import DEFAULT_HTTP_PORT, EXIT_USAGE, main


@pytest.fixture
def recorded_runs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    """Replace the blocking server run with a recorder."""
    runs: list[tuple[str, dict[str, Any]]] = []

    def record(_server: MCPServer, transport: str = "stdio", **options: Any) -> None:
        runs.append((transport, options))

    monkeypatch.setattr(MCPServer, "run", record)
    return runs


def test_stdio_is_the_default_transport(recorded_runs: list[tuple[str, dict[str, Any]]]) -> None:
    assert main([]) == 0
    assert recorded_runs == [("stdio", {})]


def test_http_runs_on_loopback_with_host_and_origin_checks(
    recorded_runs: list[tuple[str, dict[str, Any]]],
) -> None:
    assert main(["--transport", "http"]) == 0
    [(transport, options)] = recorded_runs
    assert transport == "streamable-http"
    assert options["host"] == "127.0.0.1"
    assert options["port"] == DEFAULT_HTTP_PORT
    assert options["transport_security"].enable_dns_rebinding_protection is True


def test_non_loopback_host_is_refused_before_anything_is_served(
    recorded_runs: list[tuple[str, dict[str, Any]]], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--transport", "http", "--host", "0.0.0.0"]) == EXIT_USAGE
    assert recorded_runs == []
    captured = capsys.readouterr()
    assert "loopback only" in captured.err
    assert captured.out == ""


def test_version_flag_prints_the_package_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["--version"])
    assert stopped.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_unknown_transport_is_a_usage_error(
    recorded_runs: list[tuple[str, dict[str, Any]]],
) -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["--transport", "websocket"])
    assert stopped.value.code == EXIT_USAGE
    assert recorded_runs == []
