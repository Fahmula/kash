#!/usr/bin/env bash
# Release Kash: bump the version in pyproject.toml, commit it to main, tag it and push.
# The tag starts the CI release job, which tests it and publishes the Docker image
# (ghcr.io/fahmula/kash:<version>, :<major>.<minor>, :<major>, :latest) and a GitHub Release.
#
#   scripts/release.sh patch     # fixes                 1.0.0 -> 1.0.1
#   scripts/release.sh minor     # new features          1.0.1 -> 1.1.0
#   scripts/release.sh major     # needs manual steps    1.1.0 -> 2.0.0
#   scripts/release.sh 1.0.0     # an exact version
set -euo pipefail

case "${1:-}" in
  patch | minor | major) bump=(--bump "$1") ;;
  [0-9]*.[0-9]*.[0-9]*) bump=("$1") ;;
  *) echo "usage: scripts/release.sh patch|minor|major|X.Y.Z" >&2; exit 2 ;;
esac

cd "$(git rev-parse --show-toplevel)"
if [ "$(git branch --show-current)" != main ]; then
  echo "Releases are made from main (git switch main)." >&2; exit 1
fi
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "Commit or stash your changes first." >&2; exit 1
fi
git pull --ff-only --quiet origin main

old=$(uv version --short)
uv version "${bump[@]}" --no-sync --quiet  # pyproject.toml and uv.lock
new=$(uv version --short)
if git rev-parse --quiet --verify "refs/tags/v$new" > /dev/null; then
  git checkout --quiet -- pyproject.toml uv.lock
  echo "v$new is already released." >&2; exit 1
fi

git commit --quiet -m "Release $new" -- pyproject.toml uv.lock
git tag -a "v$new" -m "Kash $new"
git push --atomic --quiet origin main "v$new"
echo "Released $old -> $new. CI tests and publishes it: gh run watch"
