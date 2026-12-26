#!/bin/bash
set -euo pipefail
image=${IMAGE:-coding-fleet-runtime:1.0}
name="fleet-runtime-test-$(date +%s)-$$"
home="$name-home"
releases="$name-releases"
cleanup() {
  docker logs "$name" || true
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker volume rm "$home" "$releases" >/dev/null 2>&1 || true
}
trap cleanup EXIT
docker volume create "$home"
docker volume create "$releases"
publish() {
  docker run --rm --network none --user 0:0 -v "$releases:/releases" --entrypoint node "$image" /opt/coding-fleet/tests/smoke.mjs publish "$1"
}
start() {
  docker run -d --name "$name" --init --read-only --cap-drop ALL --security-opt no-new-privileges \
    --memory 1536m --memory-swap 1536m --cpus 2 --pids-limit 256 --shm-size 64m \
    --tmpfs /tmp:rw,nosuid,nodev,mode=1777,size=256m --tmpfs /run:rw,nosuid,nodev,noexec,size=16m \
    --tmpfs /run/opencode-tmp:rw,exec,nosuid,nodev,mode=700,uid=1000,gid=1000,size=64m \
    -e OPENCHAMBER_UI_PASSWORD=disposable-runtime-smoke-password -e OPENCODE_DISABLE_MODELS_FETCH=true \
    -e OPENCODE_CONFIG_DIR=/tmp/should-be-unset \
    -v "$home:/home/openchamber" -v "$releases:/platform/releases:ro" "$image"
}
publish bad
docker run --rm --network none -v "$home:/home/openchamber" --entrypoint node "$image" /opt/coding-fleet/tests/smoke.mjs corrupt
start
docker exec "$name" node /opt/coding-fleet/tests/smoke.mjs check none
docker exec "$name" node /opt/coding-fleet/tests/smoke.mjs recovery personal-config
publish v1
docker stop --timeout 20 "$name"
docker start "$name"
docker exec "$name" node /opt/coding-fleet/tests/smoke.mjs check v1
docker exec "$name" node /opt/coding-fleet/tests/smoke.mjs edit
publish v2
docker exec "$name" node /opt/coding-fleet/tests/smoke.mjs child
docker stop --timeout 20 "$name"
docker start "$name"
docker exec "$name" node /opt/coding-fleet/tests/smoke.mjs check v2
docker stop --timeout 20 "$name"
docker inspect "$name" --format 'exit={{.State.ExitCode}} oom={{.State.OOMKilled}} user={{.Config.User}} init={{.HostConfig.Init}} readonly={{.HostConfig.ReadonlyRootfs}}'
docker rm "$name"
start
docker exec "$name" node /opt/coding-fleet/tests/smoke.mjs check v2
docker logs --tail 20 "$name"
docker exec "$name" node /opt/coding-fleet/tests/smoke.mjs corrupt
publish bad
docker stop --timeout 20 "$name"
docker start "$name"
docker exec "$name" node /opt/coding-fleet/tests/smoke.mjs check v2
docker exec "$name" node /opt/coding-fleet/tests/smoke.mjs recovery personal-config
docker exec "$name" node /opt/coding-fleet/tests/smoke.mjs recovery public-release
