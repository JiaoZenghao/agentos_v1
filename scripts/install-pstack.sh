#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
revision=ab87fbc2134ca71833bfb23e44ac4cb398960053
destination="$PWD/.data/pstack/$revision"
if [[ -r "$destination/pstack/skills/poteto-mode/SKILL.md" ]]; then
  printf '%s\n' "$destination"
  exit 0
fi

mkdir -p .data/pstack
staging=$(mktemp -d "$PWD/.data/pstack/install.XXXXXXXX")
trap 'rm -rf -- "$staging"' EXIT
git init --quiet "$staging/source"
git -C "$staging/source" fetch --quiet --no-tags --depth=1 https://github.com/cursor/plugins.git "$revision"
test "$(git -C "$staging/source" rev-parse FETCH_HEAD)" = "$revision"
mkdir "$staging/tree"
git -C "$staging/source" archive "$revision" pstack cursor-team-kit | tar -x -C "$staging/tree"
test -r "$staging/tree/pstack/skills/poteto-mode/SKILL.md"
if ! mv -T --no-clobber -- "$staging/tree" "$destination"; then
  test -r "$destination/pstack/skills/poteto-mode/SKILL.md"
fi
test -r "$destination/pstack/skills/poteto-mode/SKILL.md"
printf '%s\n' "$destination"
