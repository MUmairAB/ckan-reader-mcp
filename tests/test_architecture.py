"""The architecture page and its figures describe the code as it is."""

import ast
import re
import sys
from pathlib import Path

import pytest

from ckan_reader_mcp import bounds, cli, tools
from ckan_reader_mcp.upstream import cache, transport
from tests.support.recorded_answers import PROJECT_ROOT

PACKAGE = "ckan_reader_mcp"
SOURCE = PROJECT_ROOT / "src" / PACKAGE
PAGE = (PROJECT_ROOT / "docs" / "architecture.md").read_text(encoding="utf-8")
FIGURES = PROJECT_ROOT / "docs" / "images"
# From the top. A module may use its own layer and those below it.
LAYERS = (
    {"__main__", "cli"},
    {"server", "tools"},
    {"aggregate", "arguments", "bounds", "catalog", "results", "tables"},
    {
        "portals",
        "upstream.cache",
        "upstream.ckan",
        "upstream.connection",
        "upstream.frozen",
        "upstream.payloads",
        "upstream.portal",
        "upstream.snapshot",
        "upstream.transport",
    },
    {"config", "errors"},
)


def module_of(name: str) -> str:
    """Return the module a dotted name belongs to; the frozen portal counts as one."""
    return re.sub(r"^(upstream\.frozen)\..*", r"\1", name.removesuffix(".__init__"))


def imports(path: Path) -> set[str]:
    """Return the full names of the modules a file imports."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, path
            for alias in node.names:
                below = SOURCE.parent / Path(*str(node.module).split("."), alias.name)
                is_module = below.is_dir() or below.with_suffix(".py").is_file()
                found.add(f"{node.module}.{alias.name}" if is_module else str(node.module))
    return found


def read_code() -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Return which modules of the package, and which libraries, each module uses."""
    own: dict[str, set[str]] = {}
    libraries: dict[str, set[str]] = {}
    for path in SOURCE.rglob("*.py"):
        name = ".".join(path.relative_to(SOURCE).with_suffix("").parts)
        if name in ("__init__", "upstream.__init__"):
            continue
        module = module_of(name)
        for used in imports(path):
            top, _, rest = used.partition(".")
            if top != PACKAGE:
                if top not in sys.stdlib_module_names:
                    libraries.setdefault(top, set()).add(module)
            elif rest and module_of(rest) != module:
                own.setdefault(module, set()).add(module_of(rest))
        own.setdefault(module, set())
    return own, libraries


USES, LIBRARIES = read_code()


def documented(heading: str) -> dict[str, set[str]]:
    """Return a table of the page: the modules of the first column, and those of the second."""
    rows = PAGE.split(f"{heading}\n|---|---|\n", 1)[1].split("\n\n", 1)[0].splitlines()
    table = {}
    for row in rows:
        modules, said = row.strip("| ").split(" | ", 1)
        for module in re.findall(r"`([^`]+)`", modules):
            table[module] = set(re.findall(r"`([^`]+)`", said))
    return table


def test_the_page_names_every_module_and_what_it_uses() -> None:
    assert documented("| Module | Uses |") == USES
    assert documented("| Module | What it does |").keys() == USES.keys()


def test_no_module_uses_a_layer_above_it() -> None:
    level = {module: number for number, layer in enumerate(LAYERS) for module in layer}

    assert level.keys() == USES.keys()
    assert not [
        (module, used)
        for module, all_used in USES.items()
        for used in all_used
        if level[used] < level[module]
    ]


def test_no_module_leads_back_to_itself() -> None:
    left = {module: set(used) for module, used in USES.items()}
    while free := {module for module, used in left.items() if not used}:
        left = {module: used - free for module, used in left.items() if module not in free}

    assert not left


def test_libraries_are_used_where_the_page_says() -> None:
    assert LIBRARIES["mcp"] == {"server", "tools"}
    assert LIBRARIES["uvicorn"] == {"cli"}
    assert LIBRARIES["httpx2"] == {"upstream.transport", "upstream.connection"}


@pytest.mark.parametrize(
    ("figure", "stated"),
    [
        ("architecture-runtime-view", f"ends a call after {tools.CALL_SECONDS:.0f} seconds"),
        ("architecture-runtime-view", f"within {bounds.RESULT_CHARACTERS:,} characters"),
        (
            "architecture-runtime-view",
            f"for {cache.LIFETIME_SECONDS / 60:.0f} minutes, at most "
            f"{cache.MAX_KEPT_BYTES // 1024**2} MiB",
        ),
        ("architecture-runtime-view", f"127.0.0.1:{cli.DEFAULT_HTTP_PORT}/mcp"),
        ("architecture-module-view", f"for {cache.LIFETIME_SECONDS / 60:.0f} minutes"),
        ("architecture-deployment-view", f"in memory for {cache.LIFETIME_SECONDS / 60:.0f}"),
    ],
)
def test_a_figure_states_a_limit_as_it_is(figure: str, stated: str) -> None:
    assert stated in (FIGURES / f"{figure}.svg").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "stated",
    [
        f"port {cli.DEFAULT_HTTP_PORT} unless another is given",
        f"could be read is kept for {cache.LIFETIME_SECONDS / 60:.0f} minutes",
        f"At most {transport.CONCURRENT_REQUESTS} requests run at a time",
        "HTTPS GET for four CKAN read actions",
        "at most twice and after a growing wait",
    ],
)
def test_the_page_states_a_limit_as_it_is(stated: str) -> None:
    assert stated in PAGE
    assert (len(transport.READ_ACTIONS), transport.MAX_RETRIES) == (4, 2)


def test_every_figure_has_its_source_beside_it() -> None:
    drawn = {path.stem for path in FIGURES.glob("*.png")}

    assert drawn == {path.stem for path in FIGURES.glob("*.svg")}
