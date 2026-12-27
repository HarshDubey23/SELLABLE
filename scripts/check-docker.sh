#!/bin/sh
# Run from the repository root. No host ports or credentials are needed.
set -eu

check_image() (
    file=$1
    directory=$2
    echo "Building $file"
    image=$(docker build -q -f "$file" .)
    container=$(docker run -d "$image")
    trap 'docker rm -f "$container" >/dev/null' EXIT

    uid=$(docker exec "$container" id -u)
    owner=$(docker exec "$container" stat -c %u "$directory")
    echo "$file: runtime UID=$uid, $directory owner UID=$owner"
    test "$uid" -ne 0
    test "$uid" = "$owner"
    docker exec "$container" test -w "$directory"

    for attempt in $(seq 1 30); do
        health=$(docker inspect --format '{{.State.Health.Status}}' "$container")
        case "$health" in
            healthy) echo "$file: $health"; exit 0 ;;
            unhealthy) break ;;
        esac
        sleep 2
    done
    docker inspect --format '{{json .State.Health}}' "$container"
    docker logs "$container"
    exit 1
)

check_image Dockerfile /app/data
check_image Dockerfile.mcp /tmp/sellable-sandbox
