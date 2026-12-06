#!/usr/bin/env bash
# Export the image IDs used by the live CI smoke test.
set -euo pipefail
version=${1:?supply a release version}
directory=${2:?supply a new artifact directory}
revision=$(git rev-parse HEAD)
if [[ "$revision" != "${GITHUB_SHA:-$revision}" ]]; then
  echo "Checkout differs from workflow commit" >&2
  exit 1
fi
mkdir "$directory"
for service in api web; do
  container=$(docker compose ps -q "$service")
  image_id=$(docker inspect --format '{{.Image}}' "$container")
  platform=$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$image_id")
  [[ "$platform" == "linux/amd64" ]] || { echo "Unexpected platform: $platform" >&2; exit 1; }
  name=agentos-platform
  if [[ "$service" == web ]]; then name=agentos-web; fi
  tag="$name:git-$revision"
  docker image tag "$image_id" "$tag"
  docker image save "$tag" | gzip -1n > "$directory/$name.tar.gz"
  jq -n --arg tag "$tag" --arg id "$image_id" --arg archive "$name.tar.gz" \
    '{tag: $tag, image_id: $id, archive: $archive}' > "$directory/$service.json"
done
(
  cd "$directory"
  jq -n --arg version "$version" --arg commit "$revision" --arg repository "$GITHUB_REPOSITORY" \
    --slurpfile api api.json --slurpfile web web.json \
    '{version: $version, repository: $repository, commit: $commit, platform: "linux/amd64", images: [$api[0], $web[0]]}' > manifest.json
  rm api.json web.json
  sha256sum agentos-platform.tar.gz agentos-web.tar.gz manifest.json > SHA256SUMS
  sha256sum --check SHA256SUMS
)
