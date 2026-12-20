"""The distribution check catches files that should not be published."""

import io
import tarfile
import zipfile
from pathlib import Path

from scripts.check_dist import check_directory

RELEASE = "ckan_reader_mcp-9.9.9"
WHEEL_FILES = [
    "ckan_reader_mcp/__init__.py",
    f"{RELEASE}.dist-info/METADATA",
    f"{RELEASE}.dist-info/licenses/LICENSE",
]
SDIST_FILES = [
    f"{RELEASE}/PKG-INFO",
    f"{RELEASE}/README.md",
    f"{RELEASE}/LICENSE",
    f"{RELEASE}/pyproject.toml",
    f"{RELEASE}/src/ckan_reader_mcp/__init__.py",
]


def write_wheel(directory: Path, names: list[str]) -> None:
    with zipfile.ZipFile(directory / f"{RELEASE}-py3-none-any.whl", "w") as archive:
        for name in names:
            archive.writestr(name, "")


def write_sdist(directory: Path, names: list[str]) -> None:
    with tarfile.open(directory / f"{RELEASE}.tar.gz", "w:gz") as archive:
        for name in names:
            archive.addfile(tarfile.TarInfo(name), io.BytesIO())


def test_expected_contents_pass(tmp_path: Path) -> None:
    write_wheel(tmp_path, WHEEL_FILES)
    write_sdist(tmp_path, SDIST_FILES)
    assert check_directory(tmp_path) == []


def test_stray_file_in_the_wheel_is_reported(tmp_path: Path) -> None:
    write_wheel(tmp_path, [*WHEEL_FILES, "tests/test_cli.py", "notes.md"])
    write_sdist(tmp_path, SDIST_FILES)
    problems = check_directory(tmp_path)
    assert len(problems) == 2
    assert any("notes.md" in problem for problem in problems)


def test_stray_file_in_the_source_archive_is_reported(tmp_path: Path) -> None:
    write_wheel(tmp_path, WHEEL_FILES)
    write_sdist(tmp_path, [*SDIST_FILES, f"{RELEASE}/notes.md", f"{RELEASE}/eval/questions.jsonl"])
    problems = check_directory(tmp_path)
    assert len(problems) == 2
    assert all(problem.startswith(f"{RELEASE}.tar.gz: unexpected") for problem in problems)


def test_missing_distributions_are_reported(tmp_path: Path) -> None:
    assert len(check_directory(tmp_path)) == 2
