#!/usr/bin/env bash
# Run from the repository root, using an environment-scoped kubeconfig.
set -euo pipefail
fail() { echo "$*" >&2; exit 1; }
: "${NAMESPACE:?Set NAMESPACE to the target namespace}"
[[ "$NAMESPACE" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$ ]] || fail 'Invalid Kubernetes namespace'
[[ "$(helm version --template '{{.Version}}')" == v3.* ]] || fail 'Deployment requires Helm 3'
case "${ACTION:-}" in
  rollback)
    [[ "${REVISION:-}" =~ ^[1-9][0-9]*$ ]] || fail 'Select an explicit positive Helm revision'
    helm history agentos -n "$NAMESPACE" -o json | jq -e --arg revision "$REVISION" \
      'any(.[]; (.revision | tostring) == $revision and .status == "superseded")' >/dev/null || fail 'Select a previously deployed, superseded revision'
    exec helm rollback agentos "$REVISION" -n "$NAMESPACE" --cleanup-on-fail --wait --wait-for-jobs --timeout 15m
    ;;
  deploy) ;;
  *) fail 'Choose deploy or rollback' ;;
esac

: "${VERSION:?Set VERSION}" "${GITHUB_REPOSITORY:?Set GITHUB_REPOSITORY}" "${SITE_VALUES_FILE:?Set SITE_VALUES_FILE}"
[[ "$VERSION" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || fail 'Invalid release version'
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
gh api "repos/$GITHUB_REPOSITORY/releases/tags/v$VERSION" > "$tmp/release.json"
asset_id=$(jq -er --arg tag "v$VERSION" '
  select(.draft == false and .prerelease == false and .tag_name == $tag)
  | [.assets[] | select(.name == "manifest.json" and .state == "uploaded")]
  | select(length == 1) | .[0].id | numbers' "$tmp/release.json")
gh api "repos/$GITHUB_REPOSITORY/releases/assets/$asset_id" -H 'Accept: application/octet-stream' > "$tmp/manifest.json"
commit=$(git -C release rev-parse HEAD)
jq -e --arg commit "$commit" --arg repo "$GITHUB_REPOSITORY" --arg version "$VERSION" \
  '.commit == $commit and .repository == $repo and .version == $version and .platform == "linux/amd64"' "$tmp/manifest.json" >/dev/null || fail 'Release manifest does not match the chart checkout'

for component in platform web; do
  if [[ "$component" == platform ]]; then image=${PLATFORM_IMAGE:-}; else image=${WEB_IMAGE:-}; fi
  [[ "$image" =~ ^[a-z0-9][a-z0-9.:-]*/[a-z0-9._/-]+@sha256:[0-9a-f]{64}$ ]] || fail "Supply an immutable registry digest for $component"
  stem="agentos-$component"
  expected=$(jq -er --arg archive "$stem.tar.gz" --arg tag "$stem:git-$commit" \
    '[.images[] | select(.archive == $archive and .tag == $tag)] | select(length == 1) | .[0].image_id | select(test("^sha256:[0-9a-f]{64}$"))' "$tmp/manifest.json")
  # Require the actual linux/amd64 image manifest, not a multi-platform index.
  docker buildx imagetools inspect --raw "$image" | jq -e --arg id "$expected" \
    '.schemaVersion == 2 and .config.digest == $id' >/dev/null || fail "$component image differs from the release candidate"
done

values=(-f "$SITE_VALUES_FILE" --set-string "images.platform=$PLATFORM_IMAGE" --set-string "images.web=$WEB_IMAGE")
chart=release/deploy/helm/agentos
helm lint "$chart" "${values[@]}"
helm template agentos "$chart" -n "$NAMESPACE" "${values[@]}" > /dev/null
helm upgrade --install agentos "$chart" -n "$NAMESPACE" "${values[@]}" --atomic --wait --wait-for-jobs --timeout 15m --description "AgentOS v$VERSION $commit"
