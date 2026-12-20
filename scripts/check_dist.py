"""Check that built distributions contain exactly the files they are meant to.

Usage: python scripts/check_dist.py DIST_DIRECTORY

A release is published to people who never see this repository, so the wheel
must hold the package and nothing else, and the source archive only the
package and four named files. "The package" means the files Git tracks under
`src/ckan_reader_mcp`: the build backend would also pick up an untracked file
that merely sits in that directory, and this check is what catches it. Run it
from a Git checkout.
"""

import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

PACKAGE = "ckan_reader_mcp"
PACKAGE_SOURCE = f"src/{PACKAGE}"
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
# Files in the wheel's metadata directory. The licence and the entry point
# that provides the command must be there.
WHEEL_METADATA_REQUIRED = frozenset({"METADATA", "WHEEL", "entry_points.txt", "licenses/LICENSE"})
WHEEL_METADATA_ALLOWED = WHEEL_METADATA_REQUIRED | {"RECORD"}
SDIST_REQUIRED = frozenset({"PKG-INFO", "README.md", "LICENSE", "pyproject.toml"})
# The build backend adds the ignore file to every source archive.
SDIST_ALLOWED = SDIST_REQUIRED | {".gitignore"}


def tracked_package_files(root: Path = REPOSITORY_ROOT) -> frozenset[str]:
    """Return the files Git tracks in the package, relative to `src`."""
    listing = subprocess.run(
        ["git", "ls-files", "-z", "--", PACKAGE_SOURCE],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return frozenset(name.removeprefix("src/") for name in listing.split("\0") if name)


def wheel_problems(names: list[str], package_files: frozenset[str]) -> list[str]:
    """Describe every difference between a wheel's files and the expected ones."""
    metadata_directories = {
        name.split("/", 1)[0] for name in names if name.split("/", 1)[0].endswith(".dist-info")
    }
    if len(metadata_directories) != 1:
        return [f"expected one metadata directory, found {sorted(metadata_directories)}"]
    prefix = f"{metadata_directories.pop()}/"
    return differences(
        set(names),
        required=package_files | {prefix + name for name in WHEEL_METADATA_REQUIRED},
        allowed=package_files | {prefix + name for name in WHEEL_METADATA_ALLOWED},
    )


def sdist_problems(
    members: list[tarfile.TarInfo], top_directory: str, package_files: frozenset[str]
) -> list[str]:
    """Describe every difference between a source archive's members and the expected ones."""
    problems = [
        f"{member.name} is not a regular file"
        for member in members
        if not (member.isfile() or member.isdir())
    ]
    prefix = f"{top_directory}/"
    files = {member.name for member in members if member.isfile()}
    problems += [
        f"{name} is outside {top_directory}"
        for name in sorted(files)
        if not name.startswith(prefix)
    ]
    inner = {name.removeprefix(prefix) for name in files if name.startswith(prefix)}
    package = {f"src/{name}" for name in package_files}
    return problems + differences(
        inner, required=SDIST_REQUIRED | package, allowed=SDIST_ALLOWED | package
    )


def differences(
    found: set[str], *, required: frozenset[str] | set[str], allowed: frozenset[str] | set[str]
) -> list[str]:
    """List the files that should not be there and the ones that are missing."""
    return [
        *(f"unexpected {name}" for name in sorted(found - allowed)),
        *(f"missing {name}" for name in sorted(required - found)),
    ]


def check_directory(directory: Path, package_files: frozenset[str]) -> list[str]:
    """Return one problem line per difference or missing distribution."""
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
        problems += [f"{wheel.name}: {problem}" for problem in wheel_problems(names, package_files)]
    for sdist in sdists:
        with tarfile.open(sdist) as archive:
            members = archive.getmembers()
        top_directory = sdist.name.removesuffix(".tar.gz")
        problems += [
            f"{sdist.name}: {problem}"
            for problem in sdist_problems(members, top_directory, package_files)
        ]
    return problems


def main(arguments: list[str]) -> int:
    """Report problems and return a process exit code."""
    if len(arguments) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    problems = check_directory(Path(arguments[0]), tracked_package_files())
    for problem in problems:
        print(problem, file=sys.stderr)
    if not problems:
        print("Distributions contain exactly the expected files.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
