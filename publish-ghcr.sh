#!/usr/bin/env bash
set -euo pipefail

if [[ ${1:-} == -h || ${1:-} == --help ]]; then
  printf 'Usage: %s [tag]\n' "${0##*/}"
  printf 'Defaults: tag=latest, GHCR_OWNER=tomtom-16, DOCKER_PLATFORM=linux/amd64\n'
  exit 0
fi

tag=${1-latest}
if [[ $# -gt 1 || ! $tag =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}$ ]]; then
  printf 'Usage: %s [tag] (provide a valid Docker tag)\n' "${0##*/}" >&2
  exit 2
fi

project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
owner=${GHCR_OWNER:-tomtom-16}
platform=${DOCKER_PLATFORM:-linux/amd64}
image="ghcr.io/${owner}/onkyo-tx-nr616-panel:${tag}"

docker buildx build --load --platform "$platform" --tag "$image" "$project_dir"
docker push "$image"
