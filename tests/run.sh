#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")/.."
export FLEET_PREFIX="coding-e2e-$(date +%s)-$$"
export ADMIN_USERNAME=e2e-admin ADMIN_PASSWORD=admin123
export CONTROLLER_TOKEN=disposable-controller-token-for-e2e
export PLATFORM_ORIGIN=http://fleet.test:8080
export BIND_ADDRESS=127.0.0.1 SESSION_SECONDS=3600 DATA_ROOT=/srv/coding-fleet
export INSTANCE_IMAGE=coding-fleet-runtime:1.0
export FLEET_ACCEPTANCE=${FLEET_ACCEPTANCE:-platform}
export CODEX_TEST_IMAGE=coding-fleet-codex:1.0
# Ask the OS for a free loopback port. No host language packages are installed.
export HTTP_PORT="$(docker run --rm --network host --entrypoint python coding-fleet-gateway:1.0 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')"
results="$PWD/tests/test-results/$FLEET_PREFIX"
mkdir -p "$results"
exec > >(tee "$results/commands.log") 2>&1
printf 'WORKDIR=%s\nFLEET_PREFIX=%s HTTP_PORT=%s\n' "$PWD" "$FLEET_PREFIX" "$HTTP_PORT"
compose=(docker compose --env-file /dev/null -p "$FLEET_PREFIX" -f compose.yaml -f compose.dev.yaml)
if [ "$FLEET_ACCEPTANCE" = codex ]; then
  export CODEX_TEST_IMAGE=coding-fleet-codex:test
  compose+=(-f tests/compose.codex-test.yaml)
fi
run() { printf '\nCOMMAND '; printf '%q ' "$@"; printf '\n'; local rc=0; "$@" || rc=$?; printf 'EXIT_STATUS=%s\n' "$rc"; return "$rc"; }
runner() {
  run docker run --rm --name "$FLEET_PREFIX-browser" --init --memory 1024m --memory-swap 1024m --cpus 2 --pids-limit 256 --shm-size 128m \
    --user "$(id -u):$(id -g)" --group-add "$(stat -c %g /var/run/docker.sock)" -e HOME=/tmp \
    --add-host "fleet.test:$gateway_ip" \
    --network "$FLEET_PREFIX"_control --cap-drop ALL --security-opt no-new-privileges \
    -e FLEET_PREFIX -e FLEET_ACCEPTANCE -e CODEX_TEST_IMAGE -e ADMIN_USERNAME -e ADMIN_PASSWORD -e CONTROLLER_TOKEN -e GATEWAY_IP="$gateway_ip" \
    -v "$PWD/tests:/tests:ro" -v "$results:/results" -v /var/run/docker.sock:/var/run/docker.sock \
    coding-fleet-e2e:playwright-1.55.0 "$@"
}
cleanup() {
  local rc=$?; trap - EXIT; set +e
  run docker logs "$FLEET_PREFIX-gateway" > "$results/gateway.log" 2>&1
  run docker logs "$FLEET_PREFIX-controller" > "$results/controller.log" 2>&1
  run docker rm -f "$FLEET_PREFIX-browser"
  run docker run --rm --network none --name "$FLEET_PREFIX-cleanup" \
    -e FLEET_PREFIX -e CODEX_TEST_IMAGE -v "$PWD/tests:/tests:ro" -v "$results:/results" -v /var/run/docker.sock:/var/run/docker.sock \
    coding-fleet-e2e:playwright-1.55.0 cleanup
  local clean_rc=$?
  run "${compose[@]}" down -v --timeout 15
  local down_rc=$?
  run docker run --rm --network none -e FLEET_PREFIX -v "$PWD/tests:/tests:ro" -v "$results:/results" -v /var/run/docker.sock:/var/run/docker.sock coding-fleet-e2e:playwright-1.55.0 verify-cleanup
  local verify_rc=$?
  if ((clean_rc != 0 || down_rc != 0 || verify_rc != 0)); then rc=1; fi
  printf 'ACCEPTANCE_EXIT=%s CLEANUP_EXIT=%s COMPOSE_DOWN_EXIT=%s\nRESULTS=%s\n' "$rc" "$clean_rc" "$down_rc" "$results"
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
run docker build -t coding-fleet-e2e:playwright-1.55.0 tests
run docker image inspect coding-fleet-gateway:1.0 coding-fleet-controller:1.0 coding-fleet-runtime:1.0 "$CODEX_TEST_IMAGE" --format '{{.RepoTags}} {{.Id}}'
run "${compose[@]}" up -d --no-build --wait --wait-timeout 120
gateway_ip=$(docker inspect "$FLEET_PREFIX-gateway" --format "{{(index .NetworkSettings.Networks \"${FLEET_PREFIX}_control\").IPAddress}}")
run "${compose[@]}" ps
runner initial
run docker logs "$FLEET_PREFIX-gateway" > "$results/gateway-before-recreation.log" 2>&1
run docker run --rm --network none -v "$results:/results:ro" --entrypoint python coding-fleet-e2e:playwright-1.55.0 -c 'from pathlib import Path; text=Path("/results/gateway-before-recreation.log").read_text(); assert "oc_url_token" not in text and "/api/terminal/ws" not in text; print("GATEWAY_QUERY_LOG_CHECK=PASS")'
run "${compose[@]}" up -d --no-build --no-deps --force-recreate --wait --wait-timeout 90 gateway
gateway_ip=$(docker inspect "$FLEET_PREFIX-gateway" --format "{{(index .NetworkSettings.Networks \"${FLEET_PREFIX}_control\").IPAddress}}")
runner recovery
run docker run --rm --network none -v "$results:/results:ro" --entrypoint python coding-fleet-e2e:playwright-1.55.0 -c 'import json; from pathlib import Path; rows=[json.loads(s) for s in Path("/results/assertions.jsonl").read_text().splitlines()]; failures=[r for r in rows if r["status"]=="FAIL"]; print("FAILED_ACCEPTANCE_CHECKS", failures); raise SystemExit(bool(failures))'
