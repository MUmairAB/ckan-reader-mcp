"""The distribution check catches files that should not be published, and missing ones."""

import io
import tarfile
import zipfile
from pathlib import Path

import pytest

from scripts.check_dist import check_directory

RELEASE = "ckan_reader_mcp-9.9.9"
PACKAGE_FILES = frozenset({"ckan_reader_mcp/__init__.py", "ckan_reader_mcp/py.typed"})
WHEEL_FILES = [
    *sorted(PACKAGE_FILES),
    f"{RELEASE}.dist-info/METADATA",
    f"{RELEASE}.dist-info/WHEEL",
    f"{RELEASE}.dist-info/RECORD",
    f"{RELEASE}.dist-info/entry_points.txt",
    f"{RELEASE}.dist-info/licenses/LICENSE",
]
SDIST_FILES = [
    f"{RELEASE}/PKG-INFO",
    f"{RELEASE}/README.md",
    f"{RELEASE}/LICENSE",
    f"{RELEASE}/pyproject.toml",
    f"{RELEASE}/.gitignore",
    *(f"{RELEASE}/src/{name}" for name in sorted(PACKAGE_FILES)),
]


def write_wheel(directory: Path, names: list[str]) -> None:
    with zipfile.ZipFile(directory / f"{RELEASE}-py3-none-any.whl", "w") as archive:
        for name in names:
            archive.writestr(name, "")


def write_sdist(directory: Path, names: list[str], links: tuple[str, ...] = ()) -> None:
    with tarfile.open(directory / f"{RELEASE}.tar.gz", "w:gz") as archive:
        for name in names:
            archive.addfile(tarfile.TarInfo(name), io.BytesIO())
        for name in links:
            link = tarfile.TarInfo(name)
            link.type = tarfile.SYMTYPE
            link.linkname = "/etc/hostname"
            archive.addfile(link)


def problems_with(
    tmp_path: Path, *, wheel: list[str] = WHEEL_FILES, sdist: list[str] = SDIST_FILES
) -> list[str]:
    """Build both archives with the given contents and check them."""
    write_wheel(tmp_path, wheel)
    write_sdist(tmp_path, sdist)
    return check_directory(tmp_path, PACKAGE_FILES)


def test_expected_contents_pass(tmp_path: Path) -> None:
    assert problems_with(tmp_path) == []


def test_source_archive_may_omit_the_ignore_file(tmp_path: Path) -> None:
    without_ignore_file = [name for name in SDIST_FILES if not name.endswith(".gitignore")]
    assert problems_with(tmp_path, sdist=without_ignore_file) == []


@pytest.mark.parametrize(
    "stray",
    [
        "tests/test_cli.py",
        "notes.md",
        # Inside the package directory, where the build backend would include it.
        "ckan_reader_mcp/NOTES.md",
        "ckan_reader_mcp/data/transcript.json",
        f"{RELEASE}.dist-info/notes.md",
    ],
)
def test_stray_file_in_the_wheel_is_reported(tmp_path: Path, stray: str) -> None:
    assert problems_with(tmp_path, wheel=[*WHEEL_FILES, stray]) == [
        f"{RELEASE}-py3-none-any.whl: unexpected {stray}"
    ]


@pytest.mark.parametrize(
    "stray",
    [
        "notes.md",
        "eval/questions.jsonl",
        "src/ckan_reader_mcp/NOTES.md",
        "src/ckan_reader_mcp/data/transcript.json",
        "src/other_package/__init__.py",
    ],
)
def test_stray_file_in_the_source_archive_is_reported(tmp_path: Path, stray: str) -> None:
    assert problems_with(tmp_path, sdist=[*SDIST_FILES, f"{RELEASE}/{stray}"]) == [
        f"{RELEASE}.tar.gz: unexpected {stray}"
    ]


def test_file_outside_the_release_directory_is_reported(tmp_path: Path) -> None:
    assert problems_with(tmp_path, sdist=[*SDIST_FILES, "other/README.md"]) == [
        f"{RELEASE}.tar.gz: other/README.md is outside {RELEASE}"
    ]


def test_link_in_the_source_archive_is_reported(tmp_path: Path) -> None:
    write_wheel(tmp_path, WHEEL_FILES)
    write_sdist(tmp_path, SDIST_FILES, links=(f"{RELEASE}/src/ckan_reader_mcp/link",))
    assert check_directory(tmp_path, PACKAGE_FILES) == [
        f"{RELEASE}.tar.gz: {RELEASE}/src/ckan_reader_mcp/link is not a regular file"
    ]


@pytest.mark.parametrize(
    "missing", ["LICENSE", "README.md", "pyproject.toml", "src/ckan_reader_mcp/py.typed"]
)
def test_missing_file_in_the_source_archive_is_reported(tmp_path: Path, missing: str) -> None:
    incomplete = [name for name in SDIST_FILES if name != f"{RELEASE}/{missing}"]
    assert problems_with(tmp_path, sdist=incomplete) == [f"{RELEASE}.tar.gz: missing {missing}"]


@pytest.mark.parametrize(
    "missing",
    [
        "ckan_reader_mcp/py.typed",
        f"{RELEASE}.dist-info/licenses/LICENSE",
        f"{RELEASE}.dist-info/entry_points.txt",
    ],
)
def test_missing_file_in_the_wheel_is_reported(tmp_path: Path, missing: str) -> None:
    incomplete = [name for name in WHEEL_FILES if name != missing]
    assert problems_with(tmp_path, wheel=incomplete) == [
        f"{RELEASE}-py3-none-any.whl: missing {missing}"
    ]


def test_missing_distributions_are_reported(tmp_path: Path) -> None:
    assert check_directory(tmp_path, PACKAGE_FILES) == [
        f"no wheel found in {tmp_path}",
        f"no source archive found in {tmp_path}",
    ]
