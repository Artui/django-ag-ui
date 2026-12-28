#!/usr/bin/env bash
#
# release-publish.sh — single source of truth for the release flow.
#
# Phases:
#   prepare   Extract version, no-op on any commit after the tagged one, run
#             pytest, build dist, extract CHANGELOG section, write release metadata under
#             .release-metadata/. (Metadata lives outside dist/ so
#             `pypa/gh-action-pypi-publish` doesn't try to upload it as a
#             distribution.) Emits `version=…` and one true|false gate per later
#             step to $GITHUB_OUTPUT when running under GitHub Actions: `released`
#             (upload), `finalize` (tag + GitHub Release) and `docs` (deploy).
#   finalize  Tag, push the tag (retried), and create a GitHub Release with the
#             wheel + sdist attached. Skipped automatically if prepare decided no
#             release.
#   all       prepare → uv publish → finalize. Used for manual workstation
#             releases (the CI workflow does PyPI publish via the dedicated
#             OIDC action between prepare and finalize).
#   check-branch  Run on a release PR from `release/X.Y.Z` (a `-suffix` after the
#             version is allowed): fail unless the version files report the
#             branch's X.Y.Z, CHANGELOG.md has a non-empty [X.Y.Z] section, and
#             tag vX.Y.Z does not exist. Otherwise `prepare` on the merge finds
#             an existing tag and ships nothing, green. Reports every failure.
#
# Re-running a failed release job is the intended recovery, at whichever step it
# failed, so no phase repeats an effect that already landed and none is skipped for
# an earlier one that did. Before the tag, a re-run is a whole release, and the
# workflow's upload carries `skip-existing`. After it, the checkout is the tagged
# commit, which no ordinary merge is: `prepare` rebuilds, turns the upload off, and
# leaves `finalize` and the docs on. Behind a newer version the docs stay as they
# are and the Release is not marked latest. Never push the tag by hand: it stands
# for a finished upload, so the re-run would never make one.
#
# A merge can land between an upload and the re-run that tags it. `prepare` fails on
# that merge, because PyPI holds files its commit does not build. A version that was
# never uploaded is released by whichever merge gets its tests green, and re-running
# that merge's job finishes it, as long as its rebuilt files match the ones PyPI holds.
#
# Required env:
#   PACKAGE_NAME    The name on PyPI, for the logs and for asking PyPI about a version.
#   VERSION_FILES   Newline-separated `path|awk-extractor` pairs. The awk
#                   extractor is invoked as `awk -F '"' "/${pattern}/ {print \$2; exit}"`
#                   so it must select a line of the form `… = "X.Y.Z"`.
#                   All entries must agree on the version; the first wins for
#                   downstream use.
#
# Optional env:
#   DRY_RUN=1       Skip side-effecting steps (uv publish, git push, gh release).
#                   Used for local rehearsal.
#   GH_TOKEN        Required for `finalize` outside DRY_RUN (gh CLI auth).
#   RELEASE_BRANCH  The head branch, `release/X.Y.Z[-suffix]`, for `check-branch`.
#                   Read from env so no caller splices it into a shell line.

set -euo pipefail

phase="${1:-}"
if [[ -z "$phase" ]]; then
    echo "usage: $0 <prepare|finalize|all|check-branch>" >&2
    exit 2
fi

: "${PACKAGE_NAME:?PACKAGE_NAME must be set}"
: "${VERSION_FILES:?VERSION_FILES must be set}"

log() { echo "[release-publish:${phase}] $*"; }

extract_versions() {
    local first_version="" current_version=""
    local entry path pattern
    while IFS= read -r entry; do
        [[ -z "$entry" ]] && continue
        path="${entry%%|*}"
        pattern="${entry#*|}"
        if [[ ! -f "$path" ]]; then
            echo "version source not found: $path" >&2
            exit 1
        fi
        current_version="$(awk -F '"' "/${pattern}/ { print \$2; exit }" "$path")"
        if [[ -z "$current_version" ]]; then
            echo "could not extract version from $path with pattern '$pattern'" >&2
            exit 1
        fi
        if [[ -z "$first_version" ]]; then
            first_version="$current_version"
        elif [[ "$current_version" != "$first_version" ]]; then
            echo "version drift: $path reports $current_version, expected $first_version" >&2
            exit 1
        fi
    done <<<"$VERSION_FILES"
    if [[ -z "$first_version" ]]; then
        echo "VERSION_FILES yielded no versions" >&2
        exit 1
    fi
    printf '%s' "$first_version"
}

emit_output() {
    local key="$1" value="$2"
    if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
        printf '%s=%s\n' "$key" "$value" >>"$GITHUB_OUTPUT"
    fi
}

tag_on_origin() {
    [[ -n "$(git ls-remote --tags origin "refs/tags/$1" 2>/dev/null)" ]]
}

tag_exists() {
    git rev-parse -q --verify "refs/tags/$1" >/dev/null || tag_on_origin "$1"
}

# Whether HEAD itself set the version, rather than a commit before it. HEAD^ is main before
# the merge, since main takes squash merges only. A version file HEAD^ does not have, or
# where the pattern finds nothing, says nothing about the version: that is not setting it.
version_set_by_head() {
    local entry before
    entry="$(awk 'NF { print; exit }' <<<"$VERSION_FILES")"
    before="$(git show "HEAD^:${entry%%|*}" 2>/dev/null \
        | awk -F '"' "/${entry#*|}/ { print \$2; exit }" || true)"
    [[ -n "$before" && "$before" != "$1" ]]
}

# Whether PyPI has the version, saving its answer to the file given. No clear answer ends the
# run: a guess could publish.
on_index() {
    local status
    status="$(curl -sS -o "${2:-/dev/null}" -w '%{http_code}' --max-time 30 --retry 3 \
        "https://pypi.org/pypi/$PACKAGE_NAME/$1/json" || true)"
    case "$status" in
        200) return 0 ;;
        404) return 1 ;;
    esac
    echo "could not tell whether $PACKAGE_NAME $1 is on PyPI (status '$status')" >&2
    exit 1
}

# Whether every file in PyPI's saved answer is one in dist/. A partial upload passes: the
# re-run completes it.
index_holds_our_build() {
    python3 -I - "$1" <<'PY'
import hashlib
import json
import pathlib
import sys

held = {
    (file["filename"], file["digests"]["sha256"])
    for file in json.loads(pathlib.Path(sys.argv[1]).read_text())["urls"]
}
ours = {
    (path.name, hashlib.sha256(path.read_bytes()).hexdigest())
    for path in pathlib.Path("dist").iterdir()
}
sys.exit(not (held and held <= ours))
PY
}

# Whether HEAD is the commit the tag names: a re-run of its release job, never a later merge.
on_tagged_commit() {
    [[ "$(git rev-parse -q --verify "refs/tags/$1^{commit}")" == "$(git rev-parse HEAD)" ]]
}

# Whether a higher vX.Y.Z than the given version is tagged. Pre-releases do not count.
newer_version_tagged() {
    git tag --list 'v*' | awk -v ver="$1" '
        BEGIN { split(ver, own, ".") }
        /^v[0-9]+\.[0-9]+\.[0-9]+$/ {
            split(substr($0, 2), tag, ".")
            for (i = 1; i <= 3; i++) {
                if (tag[i] + 0 > own[i] + 0) newer = 1
                if (tag[i] + 0 != own[i] + 0) break
            }
        }
        END { exit !newer }'
}

push_tag() {
    # Retried, because the failure it protects against is transport rather than
    # state. GitHub rejects a healthy tag push with a server-side
    # `remote: fatal error in commit_refs` often enough to have cost a release:
    # the package was already on the index, so the tag, the GitHub Release and
    # the docs deploy were all lost to one flake. Seconds of retry buys back a manual recovery.
    local tag="$1" attempt=1 delay=5
    until git push origin "$tag"; do
        # A push can land and still report failure. Ask the remote rather than
        # retrying into a "tag already exists" error and reporting that instead.
        if tag_on_origin "$tag"; then
            log "$tag reached the remote despite the error, continuing"
            return 0
        fi
        if ((attempt >= 3)); then
            echo "tag push of $tag failed after $attempt attempts" >&2
            return 1
        fi
        log "tag push failed (attempt $attempt of 3), retrying in ${delay}s"
        sleep "$delay"
        attempt=$((attempt + 1))
        delay=$((delay * 2))
    done
}

extract_changelog_section() {
    local version="$1" out_file="$2"
    # Pull the block between `## [<version>]` and the next `## [` heading.
    # Trims surrounding blank lines so the GitHub Release body is tight.
    awk -v ver="$version" '
        BEGIN { capture = 0 }
        /^## \[/ {
            if (capture) { exit }
            if (index($0, "[" ver "]") == 4) { capture = 1; next }
        }
        capture { print }
    ' CHANGELOG.md \
        | awk 'NF { found = 1 } found { lines[++n] = $0 }
               END { last = n; while (last > 0 && lines[last] ~ /^[[:space:]]*$/) last--;
                     for (i = 1; i <= last; i++) print lines[i] }' \
        >"$out_file"
    if [[ ! -s "$out_file" ]]; then
        echo "CHANGELOG.md has no [$version] section" >&2
        exit 1
    fi
}

do_prepare() {
    local version answer docs=true may_be_uploaded=false
    released=true
    version="$(extract_versions)"
    log "package=$PACKAGE_NAME version=$version"

    if [[ -z "${GITHUB_ACTIONS:-}" ]]; then
        # Local dev: a stale `dist/` from a previous build can confuse the
        # publish step. CI runs on a fresh runner so this is unnecessary there.
        rm -rf dist .release-metadata
    fi

    git fetch --tags --quiet origin || true
    if tag_exists "v$version"; then
        released=false
        if ! on_tagged_commit "v$version"; then
            log "v$version already released, nothing to publish"
            emit_output released false
            emit_output finalize false
            emit_output docs false
            emit_output version "$version"
            return 0
        fi
        if ! tag_on_origin "v$version" && ! on_index "$version"; then
            released=true
        fi
        log "v$version is tagged on this commit, finishing its release (upload: $released)"
    elif ! version_set_by_head "$version"; then
        may_be_uploaded=true
    fi
    if newer_version_tagged "$version"; then
        log "a newer version is tagged, leaving its docs in place"
        docs=false
    fi

    log "running final test gate"
    uv run pytest -n 4

    log "building distributions"
    uv build

    if [[ "$may_be_uploaded" == true ]]; then
        answer="$(mktemp)"
        if on_index "$version" "$answer" && ! index_holds_our_build "$answer"; then
            echo "$PACKAGE_NAME $version is on PyPI, but not known to be this commit's build:" \
                "re-run the release job that uploaded it, or release a new version" >&2
            exit 1
        fi
        rm -f "$answer"
    fi

    # Metadata lives outside dist/ — pypa/gh-action-pypi-publish uploads
    # every file in its packages-dir, so dist/ must contain only wheels
    # and sdists.
    mkdir -p .release-metadata
    extract_changelog_section "$version" .release-metadata/release-notes.md
    printf '%s\n' "$version" >.release-metadata/RELEASE_VERSION

    emit_output released "$released"
    emit_output finalize true
    emit_output docs "$docs"
    emit_output version "$version"
    log "prepared release v$version"
}

do_finalize() {
    if [[ ! -f .release-metadata/RELEASE_VERSION ]]; then
        log "no .release-metadata/RELEASE_VERSION — prepare did not run or short-circuited; nothing to finalize"
        return 0
    fi
    local version
    version="$(cat .release-metadata/RELEASE_VERSION)"
    log "finalizing v$version"

    if [[ "${DRY_RUN:-}" == "1" ]]; then
        log "DRY_RUN=1, skipping tag push and gh release create"
        return 0
    fi

    if tag_on_origin "v$version"; then
        log "tag v$version already exists, skipping push"
    else
        if ! tag_exists "v$version"; then
            git config user.name 'github-actions[bot]'
            git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
            git tag -a "v$version" -m "$version"
        fi
        push_tag "v$version"
    fi

    # A run killed mid-upload leaves a draft, which nobody can see: that is not a release.
    if [[ "$(gh release view "v$version" --json isDraft --jq .isDraft 2>/dev/null)" == false ]]; then
        log "GitHub Release v$version already exists, skipping create"
    else
        local latest=()
        if newer_version_tagged "$version"; then
            latest=(--latest=false)
        fi
        gh release create "v$version" \
            --title "v$version" \
            ${latest[@]+"${latest[@]}"} \
            --notes-file .release-metadata/release-notes.md \
            dist/*.whl dist/*.tar.gz
    fi
}

do_check_branch() {
    local branch="${RELEASE_BRANCH:-}" pattern='^release/([0-9]+\.[0-9]+\.[0-9]+)(-.*)?$'
    if [[ ! "$branch" =~ $pattern ]]; then
        echo "branch '$branch' is not release/X.Y.Z[-suffix]" >&2
        exit 1
    fi
    local expected="${BASH_REMATCH[1]}" failures=0 version notes
    log "checking $branch for a release of $expected"

    if ! version="$(extract_versions)"; then
        failures=$((failures + 1))
    elif [[ "$version" != "$expected" ]]; then
        echo "version files report $version, expected $expected" >&2
        failures=$((failures + 1))
    fi

    notes="$(mktemp)"
    if ! (extract_changelog_section "$expected" "$notes"); then
        failures=$((failures + 1))
    fi
    rm -f "$notes"

    git fetch --tags --quiet origin 2>/dev/null || true
    if tag_exists "v$expected"; then
        echo "tag v$expected already exists, so the merge would release nothing" >&2
        failures=$((failures + 1))
    fi

    if ((failures > 0)); then
        exit 1
    fi
    log "$branch is ready to release $expected"
}

do_publish_pypi() {
    if [[ "${DRY_RUN:-}" == "1" ]]; then
        log "DRY_RUN=1, skipping uv publish"
        return 0
    fi
    log "uploading to PyPI"
    uv publish
}

case "$phase" in
    prepare)
        do_prepare
        ;;
    finalize)
        do_finalize
        ;;
    check-branch)
        do_check_branch "$@"
        ;;
    all)
        do_prepare
        if [[ -f .release-metadata/RELEASE_VERSION ]]; then
            if [[ "$released" == true ]]; then
                do_publish_pypi
            fi
            do_finalize
        fi
        ;;
    *)
        echo "unknown phase: $phase (expected prepare|finalize|all|check-branch)" >&2
        exit 2
        ;;
esac
