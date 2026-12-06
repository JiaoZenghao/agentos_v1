#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
project="agentos-sentinel-drill-$$"
compose=(docker compose -p "$project" -f sentinel.compose.yaml)
trap '"${compose[@]}" down >/dev/null' EXIT
"${compose[@]}" up -d leader replica1 replica2 sentinel1 sentinel2 sentinel3
# Wait until a quorum can elect a new leader and both replicas are registered.
for attempt in {1..90}; do
    if "${compose[@]}" exec -T sentinel1 redis-cli -p 26379 SENTINEL CKQUORUM mymaster | grep -q '^OK' &&
       "${compose[@]}" exec -T leader redis-cli -a drill-only --no-auth-warning info replication | grep -q 'connected_slaves:2'; then
        break
    fi
    sleep 1
done
"${compose[@]}" up -d probe
for attempt in {1..120}; do
    if "${compose[@]}" logs --no-log-prefix probe | grep -q '^READY_TO_STOP_TEST_LEADER'; then
        "${compose[@]}" kill -s SIGKILL leader
        break
    fi
    if [[ -z $("${compose[@]}" ps --status running -q probe) ]]; then break; fi
    sleep 1
done
code=$(docker wait "$("${compose[@]}" ps -aq probe)")
"${compose[@]}" logs --no-log-prefix probe
exit "$code"
