"""Check that built distributions contain only the files they are meant to.

Usage: python scripts/check_dist.py DIST_DIRECTORY

A release is published to people who never see this repository, so the wheel
must hold the package and nothing else, and the source archive must hold only
the listed paths.
"""

import sys
import tarfile
import zipfile
from pathlib import Path

PACKAGE = "ckan_reader_mcp"
SDIST_FILES = frozenset({"PKG-INFO", "README.md", "LICENSE", "pyproject.toml", ".gitignore"})
SDIST_PACKAGE_PREFIX = f"src/{PACKAGE}/"


def unexpected_wheel_paths(names: list[str]) -> list[str]:
    """Return wheel entries that are neither the package nor its metadata."""

    def expected(name: str) -> bool:
        top = name.split("/", 1)[0]
        return top == PACKAGE or (top.startswith(f"{PACKAGE}-") and top.endswith(".dist-info"))

    return sorted(name for name in names if not expected(name))


def unexpected_sdist_paths(names: list[str]) -> list[str]:
    """Return source-archive entries outside the allowed paths.

    Entries sit under one top-level directory named after the release; the
    check applies to the path below it.
    """

    def expected(name: str) -> bool:
        _, _, inner = name.partition("/")
        return inner in SDIST_FILES or inner.startswith(SDIST_PACKAGE_PREFIX)

    return sorted(name for name in names if not expected(name))


def check_directory(directory: Path) -> list[str]:
    """Return one problem line per unexpected file or missing distribution."""
    wheels = sorted(directory.glob("*.whl"))
    sdists = sorted(directory.glob("*.tar.gz"))
    problems = []
    if not wheels:
        problems.append(f"no wheel found in {directory}")
    if not sdists:
        problems.append(f"no source archive found in {directory}")
    for wheel in wheels:
        with zipfile.ZipFile(wheel) as archive:
            names = [name for name in archive.namelist() if not name.endswith("/")]
        problems += [f"{wheel.name}: unexpected {name}" for name in unexpected_wheel_paths(names)]
    for sdist in sdists:
        with tarfile.open(sdist) as archive:
            names = [member.name for member in archive.getmembers() if member.isfile()]
        problems += [f"{sdist.name}: unexpected {name}" for name in unexpected_sdist_paths(names)]
    return problems


def main(arguments: list[str]) -> int:
    """Report problems and return a process exit code."""
    if len(arguments) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    problems = check_directory(Path(arguments[0]))
    for problem in problems:
        print(problem, file=sys.stderr)
    if not problems:
        print("Distributions contain only the expected files.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
