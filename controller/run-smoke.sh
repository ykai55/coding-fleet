#!/usr/bin/env bash
set -euo pipefail

# Invoke from platform/controller; all Python and application tooling runs in Docker.
run="void-controller-smoke-${RUN_ID:-$$}"
image="${CONTROLLER_TEST_IMAGE:-coding-fleet-controller-test:local}"
data_created=0
releases_created=0
credentials_created=0
network_created=0
cleanup() {
  status=$?
  trap - EXIT
  set +e
  if [ "$network_created" = 1 ]; then docker network rm "$run-network"; fi
  if [ "$releases_created" = 1 ]; then docker volume rm "$run-releases"; fi
  if [ "$credentials_created" = 1 ]; then docker volume rm "$run-credentials"; fi
  if [ "$data_created" = 1 ]; then docker volume rm "$run-data"; fi
  printf 'SMOKE_EXIT=%s\n' "$status"
  exit "$status"
}
trap cleanup EXIT
set -x
pwd
for name in "$run-data" "$run-releases" "$run-credentials"; do
  if docker volume inspect "$name" >/dev/null 2>&1; then
    printf 'Refusing to reuse existing test volume: %s\n' "$name" >&2
    exit 1
  fi
done
if docker network inspect "$run-network" >/dev/null 2>&1; then exit 1; fi
docker volume create --label "io.coding-fleet.test=$run" "$run-data"
data_created=1
docker volume create --label "io.coding-fleet.test=$run" "$run-releases"
releases_created=1
docker volume create --label "io.coding-fleet.test=$run" "$run-credentials"
credentials_created=1
docker network create --label "io.coding-fleet.test=$run" "$run-network"
network_created=1
docker run --rm --name "$run-runner" --network "$run-network" \
  --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m \
  --cap-drop ALL --cap-add CHOWN --security-opt no-new-privileges \
  --memory 512m --memory-swap 512m --pids-limit 128 \
  --mount type=bind,src=/var/run/docker.sock,dst=/var/run/docker.sock \
  --mount "type=volume,src=$run-data,dst=/srv/coding-fleet" \
  --mount "type=volume,src=$run-releases,dst=/srv/coding-fleet/releases" \
  --mount "type=volume,src=$run-credentials,dst=/srv/coding-fleet/credentials" \
  -e CONTROLLER_TOKEN=disposable-controller-smoke-token \
  -e QUOTA_MODE=development \
  -e "SOURCE_RELEASE_VOLUME=$run-releases" \
  -e "SOURCE_CREDENTIAL_VOLUME=$run-credentials" \
  "$image" python -m tests.development_smoke
