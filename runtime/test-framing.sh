#!/bin/bash
set -euo pipefail
image=${IMAGE:-coding-fleet-runtime:1.0}
name="fleet-framing-test-$(date +%s)-$$"
cleanup() {
  docker logs "$name" || true
  docker rm -f -v "$name" >/dev/null 2>&1 || true
}
trap cleanup EXIT
docker run -d --name "$name" --init --read-only --cap-drop ALL --security-opt no-new-privileges \
  --memory 1536m --memory-swap 1536m --cpus 2 --pids-limit 256 --shm-size 64m \
  --tmpfs /tmp:rw,nosuid,nodev,mode=1777,size=256m --tmpfs /run:rw,nosuid,nodev,noexec,size=16m \
  --tmpfs /run/opencode-tmp:rw,exec,nosuid,nodev,mode=700,uid=1000,gid=1000,size=64m \
  -e OPENCHAMBER_UI_PASSWORD=disposable-framing-test-password -e OPENCODE_DISABLE_MODELS_FETCH=true \
  --mount type=bind,source="$PWD/tests/framing.mjs",target=/opt/coding-fleet/tests/framing.mjs,readonly \
  -v /home/openchamber "$image"
docker exec "$name" node /opt/coding-fleet/tests/framing.mjs
