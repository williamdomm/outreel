"""Release metadata stays consistent: one version everywhere and a CHANGELOG entry for it."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PYPROJECTS = [
    ROOT / "pyproject.toml",
    ROOT / "packages" / "llm" / "pyproject.toml",
    ROOT / "apps" / "studio" / "pyproject.toml",
    ROOT / "apps" / "agent" / "pyproject.toml",
    ROOT / "apps" / "web" / "pyproject.toml",
]


def _version(path: Path) -> str:
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    version = data["project"]["version"]
    assert isinstance(version, str)
    return version


@pytest.fixture(scope="module")
def version() -> str:
    versions = {str(path.relative_to(ROOT)): _version(path) for path in PYPROJECTS}
    assert len(set(versions.values())) == 1, f"versions differ: {versions}"
    return next(iter(versions.values()))


@pytest.fixture(scope="module")
def changelog() -> str:
    return (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")


def test_version_is_semver(version: str) -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", version), version


def test_changelog_has_unreleased_section(changelog: str) -> None:
    assert re.search(r"^## \[Unreleased\]$", changelog, re.MULTILINE)


def test_changelog_has_dated_section_for_version(changelog: str, version: str) -> None:
    pattern = rf"^## \[{re.escape(version)}\] - \d{{4}}-\d{{2}}-\d{{2}}$"
    assert re.search(pattern, changelog, re.MULTILINE), f"no '## [{version}] - YYYY-MM-DD'"


def test_changelog_has_link_references(changelog: str, version: str) -> None:
    v = re.escape(version)
    unreleased = rf"^\[Unreleased\]: \S+/compare/v{v}\.\.\.HEAD$"
    assert re.search(unreleased, changelog, re.MULTILINE), "[Unreleased] link is stale"
    assert re.search(rf"^\[{v}\]: \S+$", changelog, re.MULTILINE), f"no [{version}] link"
