from __future__ import annotations

import hashlib
import json
import os
import re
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


BUILT = {"pkg-1.1.0-py3-none-any.whl": "our wheel", "pkg-1.1.0.tar.gz": "our sdist"}

UV_STUB = """#!/usr/bin/env bash
echo "uv $*" >>"$CALLS"
if [[ "$1" == build ]]; then
    mkdir -p dist
    printf 'our wheel' >dist/pkg-1.1.0-py3-none-any.whl
    printf 'our sdist' >dist/pkg-1.1.0.tar.gz
fi
"""

GH_STUB = """#!/usr/bin/env bash
echo "gh $*" >>"$CALLS"
if [[ "$1 $2" == "release view" ]]; then
    [[ -n "$RELEASE_IS_DRAFT" ]] || exit 1
    [[ "$*" == *isDraft* ]] && echo "$RELEASE_IS_DRAFT"
fi
exit 0
"""

CURL_STUB = """#!/usr/bin/env bash
echo "curl $*" >>"$CALLS"
while (($#)); do
    [[ "$1" == -o ]] && printf '%s' "$INDEX_BODY" >"$2"
    shift
done
printf '%s' "$INDEX_STATUS"
"""


@pytest.fixture
def origin(repo: Path, tmp_path: Path) -> Path:
    bare = tmp_path / "origin.git"
    _git(tmp_path, "clone", "-q", "--bare", str(repo), str(bare))
    _git(repo, "remote", "add", "origin", str(bare))
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for name, body in (
        ("uv", UV_STUB),
        ("gh", GH_STUB),
        ("curl", CURL_STUB),
        ("sleep", "#!/usr/bin/env bash\n"),
    ):
        (stubs / name).write_text(body)
        (stubs / name).chmod(0o755)
    return bare


def _index_body(held: dict[str, str]) -> str:
    urls = [
        {"filename": name, "digests": {"sha256": hashlib.sha256(text.encode()).hexdigest()}}
        for name, text in held.items()
    ]
    return json.dumps({"info": {"version": "1.1.0"}, "urls": urls})


def _run(
    repo: Path,
    phase: str,
    *,
    draft: str = "",
    index: str = "404",
    held: dict[str, str] = BUILT,
    fails_with: str = "",
) -> tuple[dict[str, str], list[str]]:
    """The step outputs and the stubbed calls; `draft` is empty when no release exists."""
    calls, outputs = repo.parent / "calls", repo.parent / "outputs"
    calls.write_text("")
    outputs.write_text("")
    env = {
        **os.environ,
        "PATH": f"{repo.parent / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "PACKAGE_NAME": "pkg",
        "VERSION_FILES": "pkg/version.py|^__version__[^=]*= *",
        "GITHUB_ACTIONS": "true",
        "GITHUB_OUTPUT": str(outputs),
        "CALLS": str(calls),
        "RELEASE_IS_DRAFT": draft,
        "INDEX_STATUS": index,
        "INDEX_BODY": _index_body(held),
    }
    env.pop("DRY_RUN", None)
    result = subprocess.run(
        ["bash", str(SCRIPT), phase], cwd=repo, env=env, capture_output=True, text=True
    )
    assert result.returncode == (1 if fails_with else 0), result.stdout + result.stderr
    assert fails_with in result.stderr
    pairs = (line.split("=", 1) for line in outputs.read_text().splitlines())
    return dict(pairs), calls.read_text().splitlines()


def _outputs(released: str, finalize: str, docs: str) -> dict[str, str]:
    return {"version": "1.1.0", "released": released, "finalize": finalize, "docs": docs}


def _created(calls: list[str]) -> list[str]:
    return [call for call in calls if call.startswith("gh release create v1.1.0 ")]


def test_an_untagged_version_runs_every_step(repo: Path, origin: Path) -> None:
    outputs, _ = _run(repo, "prepare")
    assert outputs == _outputs("true", "true", "true")
    _, calls = _run(repo, "finalize")
    assert len(_created(calls)) == 1
    _git(origin, "rev-parse", "--verify", "refs/tags/v1.1.0")


def test_a_merge_after_the_tag_publishes_nothing(repo: Path, origin: Path) -> None:
    _git(origin, "tag", "v1.1.0")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "unreleased")
    assert _run(repo, "prepare") == (_outputs("false", "false", "false"), [])
    assert _run(repo, "finalize") == ({}, [])


def test_a_rerun_on_the_tagged_commit_finishes_the_release(repo: Path, origin: Path) -> None:
    _git(origin, "tag", "-a", "v1.1.0", "-m", "1.1.0")
    outputs, calls = _run(repo, "prepare")
    assert outputs == _outputs("false", "true", "true")
    assert calls == ["uv run pytest -n 4", "uv build"]
    _, calls = _run(repo, "finalize")
    (created,) = _created(calls)
    assert "dist/pkg-1.1.0-py3-none-any.whl dist/pkg-1.1.0.tar.gz" in created
    assert "--latest=false" not in created


@pytest.mark.parametrize(("draft", "creates"), [("false", 0), ("true", 1)])
def test_a_rerun_keeps_a_published_release_only(
    repo: Path, origin: Path, draft: str, creates: int
) -> None:
    _git(origin, "tag", "v1.1.0")
    _run(repo, "prepare")
    _, calls = _run(repo, "finalize", draft=draft)
    assert len(_created(calls)) == creates


@pytest.mark.parametrize("newer", ["v1.1.1", "v1.2.0", "v1.10.0"])
def test_a_rerun_behind_a_newer_release_leaves_its_docs(
    repo: Path, origin: Path, newer: str
) -> None:
    _git(origin, "tag", "v1.1.0")
    _git(origin, "tag", newer)
    outputs, _ = _run(repo, "prepare")
    assert outputs == _outputs("false", "true", "false")
    _, calls = _run(repo, "finalize")
    assert "--latest=false" in _created(calls)[0]


def test_an_untagged_version_behind_a_newer_release_leaves_its_docs(
    repo: Path, origin: Path
) -> None:
    _git(origin, "tag", "v1.2.0")
    outputs, _ = _run(repo, "prepare")
    assert outputs == _outputs("true", "true", "false")


def test_a_prerelease_tag_is_not_a_newer_release(repo: Path, origin: Path) -> None:
    _git(origin, "tag", "v1.1.0")
    _git(origin, "tag", "v1.2.0-rc1")
    outputs, _ = _run(repo, "prepare")
    assert outputs["docs"] == "true"


def test_versions_are_compared_by_number(repo: Path, origin: Path) -> None:
    (repo / "pkg" / "version.py").write_text('__version__ = "1.10.0"\n')
    (repo / "CHANGELOG.md").write_text(CHANGELOG.format(version="1.10.0"))
    _git(repo, "tag", "v1.9.1")
    _git(repo, "tag", "v1.10.0")
    outputs, _ = _run(repo, "prepare")
    assert outputs["docs"] == "true"


def test_a_workstation_rerun_uploads_nothing(repo: Path, origin: Path) -> None:
    _, calls = _run(repo, "all")
    assert "uv publish" in calls
    _, calls = _run(repo, "all")
    assert "uv publish" not in calls
    assert len(_created(calls)) == 1


def _merge(repo: Path) -> None:
    _git(repo, "commit", "-q", "--allow-empty", "-m", "unreleased")


WHEEL, SDIST = BUILT
REFUSED = "pkg 1.1.0 is on PyPI, but not known to be this commit's build"


@pytest.mark.parametrize(
    "held",
    [
        {WHEEL: "their wheel", SDIST: "their sdist"},
        {WHEEL: "our wheel", SDIST: "their sdist"},
        {**BUILT, "pkg-1.1.0-cp312-cp312-linux.whl": "our wheel"},
        {},
    ],
    ids=["none", "one", "a file we do not build", "no files"],
)
def test_a_merge_does_not_take_over_an_uploaded_release(
    repo: Path, origin: Path, held: dict[str, str]
) -> None:
    _merge(repo)
    outputs, calls = _run(repo, "prepare", index="200", held=held, fails_with=REFUSED)
    assert outputs == {}
    (asked,) = (call for call in calls if call.startswith("curl "))
    assert asked.endswith(" https://pypi.org/pypi/pkg/1.1.0/json")
    assert not (repo / ".release-metadata").exists()


@pytest.mark.parametrize("held", [BUILT, {WHEEL: "our wheel"}], ids=["whole", "partial"])
def test_the_merge_that_uploaded_a_version_it_did_not_set_is_rerun(
    repo: Path, origin: Path, held: dict[str, str]
) -> None:
    _merge(repo)
    outputs, _ = _run(repo, "prepare", index="200", held=held)
    assert outputs == _outputs("true", "true", "true")
    _, calls = _run(repo, "finalize")
    assert len(_created(calls)) == 1


def test_a_moved_version_file_is_not_a_new_version(repo: Path, origin: Path) -> None:
    text = (repo / "pkg" / "version.py").read_text()
    (repo / "pkg" / "version.py").write_text("# elsewhere\n")
    _git(repo, "commit", "-q", "-a", "-m", "elsewhere")
    (repo / "pkg" / "version.py").write_text(text)
    _git(repo, "commit", "-q", "-a", "-m", "back")
    _run(repo, "prepare", index="200", held={WHEEL: "their wheel"}, fails_with=REFUSED)


def test_only_the_exact_tag_marks_a_version_as_released(repo: Path, origin: Path) -> None:
    for ref in ("refs/heads/v1.1.0", "refs/tags/old/v1.1.0"):
        _git(repo, "update-ref", ref, "HEAD")
        _git(repo, "push", "-q", "origin", ref)
    _merge(repo)
    outputs, _ = _run(repo, "prepare")
    assert outputs == _outputs("true", "true", "true")


def test_a_merge_still_releases_a_version_that_was_never_uploaded(repo: Path, origin: Path) -> None:
    _merge(repo)
    outputs, _ = _run(repo, "prepare", index="404")
    assert outputs == _outputs("true", "true", "true")


@pytest.mark.parametrize("status", ["503", "000", ""])
def test_a_merge_waits_for_an_index_that_does_not_answer(
    repo: Path, origin: Path, status: str
) -> None:
    _merge(repo)
    outputs, _ = _run(repo, "prepare", index=status, fails_with="could not tell whether pkg 1.1.0")
    assert outputs == {}


def test_the_commit_that_bumped_the_version_is_never_refused(repo: Path, origin: Path) -> None:
    version = repo / "pkg" / "version.py"
    for number in ("1.0.0", "1.1.0"):
        version.write_text(f'__version__ = "{number}"\n')
        _git(repo, "commit", "-q", "-a", "-m", number)
    outputs, _ = _run(repo, "prepare", index="200", held={WHEEL: "built differently"})
    assert outputs == _outputs("true", "true", "true")


def test_a_workstation_rerun_pushes_the_tag_origin_refused(repo: Path, origin: Path) -> None:
    hook = origin / "hooks" / "update"
    hook.write_text("#!/usr/bin/env bash\nexit 1\n")
    hook.chmod(0o755)
    _, calls = _run(repo, "all", fails_with="tag push of v1.1.0 failed")
    assert "uv publish" in calls
    assert _created(calls) == []
    hook.unlink()
    _, calls = _run(repo, "all", index="200")
    assert "uv publish" not in calls
    assert len(_created(calls)) == 1
    _git(origin, "rev-parse", "--verify", "refs/tags/v1.1.0")


def test_a_local_tag_alone_does_not_stand_for_an_upload(repo: Path, origin: Path) -> None:
    _git(repo, "tag", "v1.1.0")
    _, calls = _run(repo, "all", index="404")
    assert "uv publish" in calls


def test_each_workflow_step_waits_for_its_own_output() -> None:
    workflow = SCRIPT.parent.parent / ".github" / "workflows" / "release.yml"
    gates = {}
    for step in workflow.read_text().split("\n      - ")[1:]:
        name = step.splitlines()[0].removeprefix("name: ")
        gates[name] = re.findall(r"^ {8}if: (.*(?:\n {9,}.*)*)", step, re.MULTILINE)
    docs = "steps.prepare.outputs.docs == 'true' && hashFiles('mkdocs.yml') != ''"
    assert {name: found for name, found in gates.items() if found} == {
        "Publish to PyPI": ["steps.prepare.outputs.released == 'true'"],
        "Tag + GitHub Release": ["steps.prepare.outputs.finalize == 'true'"],
        "Render coverage badge for the docs site": [docs],
        "Deploy docs + coverage badge to gh-pages": [docs],
    }
