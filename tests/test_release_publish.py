from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "release-publish.sh"

VERSION_MISMATCH = "version files report 1.0.0, expected 1.1.0"
NO_SECTION = "CHANGELOG.md has no [1.1.0] section"
TAG_EXISTS = "tag v1.1.0 already exists"
NOT_RELEASE = "is not release/X.Y.Z[-suffix]"
ALL_MESSAGES = (VERSION_MISMATCH, NO_SECTION, TAG_EXISTS, NOT_RELEASE)

CHANGELOG = """# Changelog

## [Unreleased]

## [{version}] - 2026-12-09

### Added

- Something.

## [1.0.0] - 2026-12-01

### Added

- The first.
"""


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "test")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "test@example.com")
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    (root / "pkg").mkdir()
    (root / "pkg" / "version.py").write_text('__version__ = "1.1.0"\n')
    (root / "CHANGELOG.md").write_text(CHANGELOG.format(version="1.1.0"))
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "init")
    _git(root, "tag", "v1.0.0")
    return root


def _check(repo: Path, branch: str) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "PACKAGE_NAME": "pkg",
        "VERSION_FILES": "pkg/version.py|^__version__[^=]*= *",
        "RELEASE_BRANCH": branch,
    }
    env.pop("GITHUB_ACTIONS", None)
    return subprocess.run(
        ["bash", str(SCRIPT), "check-branch"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
    )


def _assert_fails_with(result: subprocess.CompletedProcess[str], *expected: str) -> None:
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    for message in ALL_MESSAGES:
        assert (message in output) == (message in expected), (message, output)


def test_a_bumped_tree_passes(repo: Path) -> None:
    result = _check(repo, "release/1.1.0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "release/1.1.0 is ready to release 1.1.0" in result.stdout


def test_a_version_file_left_behind_fails(repo: Path) -> None:
    (repo / "pkg" / "version.py").write_text('__version__ = "1.0.0"\n')
    _assert_fails_with(_check(repo, "release/1.1.0"), VERSION_MISMATCH)


def test_an_unreadable_version_file_fails(repo: Path) -> None:
    (repo / "pkg" / "version.py").unlink()
    result = _check(repo, "release/1.1.0")
    _assert_fails_with(result)
    assert "version source not found: pkg/version.py" in result.stderr


def test_a_missing_changelog_heading_fails(repo: Path) -> None:
    (repo / "CHANGELOG.md").write_text(CHANGELOG.format(version="1.0.9"))
    _assert_fails_with(_check(repo, "release/1.1.0"), NO_SECTION)


def test_an_empty_changelog_section_fails(repo: Path) -> None:
    changelog = CHANGELOG.format(version="1.1.0").replace("### Added\n\n- Something.\n\n", "", 1)
    (repo / "CHANGELOG.md").write_text(changelog)
    _assert_fails_with(_check(repo, "release/1.1.0"), NO_SECTION)


def test_an_existing_tag_fails(repo: Path) -> None:
    _git(repo, "tag", "v1.1.0")
    _assert_fails_with(_check(repo, "release/1.1.0"), TAG_EXISTS)


def test_a_tag_only_on_origin_fails(repo: Path, tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    _git(tmp_path, "clone", "-q", "--bare", str(repo), str(origin))
    _git(origin, "tag", "v1.1.0")
    _git(repo, "remote", "add", "origin", str(origin))
    _assert_fails_with(_check(repo, "release/1.1.0"), TAG_EXISTS)


def test_every_failing_condition_is_reported(repo: Path) -> None:
    (repo / "pkg" / "version.py").write_text('__version__ = "1.0.0"\n')
    (repo / "CHANGELOG.md").write_text(CHANGELOG.format(version="1.0.9"))
    _git(repo, "tag", "v1.1.0")
    _assert_fails_with(_check(repo, "release/1.1.0"), VERSION_MISMATCH, NO_SECTION, TAG_EXISTS)


@pytest.mark.parametrize("branch", ["release/1.1.0-version", "release/1.1.0-rc1"])
def test_a_suffixed_release_branch_passes(repo: Path, branch: str) -> None:
    result = _check(repo, branch)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"{branch} is ready to release 1.1.0" in result.stdout


@pytest.mark.parametrize(
    "branch",
    [
        "feature/1.1.0",
        "x/release/1.1.0",
        "release/1.1",
        "release/1x1x0",
        "release/v1.1.0",
        "release/1.1.0x",
        "release/1.1.0.1",
        "",
    ],
)
def test_a_branch_that_is_not_a_release_fails(repo: Path, branch: str) -> None:
    _assert_fails_with(_check(repo, branch), NOT_RELEASE)


def test_a_suffixed_branch_still_checks_the_tree(repo: Path) -> None:
    (repo / "pkg" / "version.py").write_text('__version__ = "1.0.0"\n')
    _assert_fails_with(_check(repo, "release/1.1.0-version"), VERSION_MISMATCH)
