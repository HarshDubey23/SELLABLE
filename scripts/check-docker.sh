#!/bin/sh
# Run from the repository root. No host ports or credentials are needed.
set -eu

check_image() (
    file=$1
    directory=$2
    check_health_body=${3:-}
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
            healthy)
                if [ -n "$check_health_body" ]; then
                    docker exec "$container" python -c "import http.client, json, os; c = http.client.HTTPConnection('127.0.0.1', int(os.environ['PORT']), timeout=3); c.request('GET', '/health'); r = c.getresponse(); body = json.loads(r.read().decode('utf-8')); assert r.status == 200 and body.get('ok') is True and body.get('sandbox') is True, (r.status, body)"
                    echo "$file: /health returned ok=true, sandbox=true"
                fi
                echo "$file: $health"
                exit 0
                ;;
            unhealthy) break ;;
        esac
        sleep 2
    done
    docker inspect --format '{{json .State.Health}}' "$container"
    docker logs "$container"
    exit 1
)

check_mcp_stdio() (
    file=Dockerfile.mcp
    directory=/home/sellable/.sellable
    echo "Building $file (target: stdio)"
    image=$(docker build -q -f "$file" --target stdio .)

    hc=$(docker inspect --format '{{if .Config.Healthcheck}}{{join .Config.Healthcheck.Test " "}}{{else}}NONE{{end}}' "$image")
    echo "$file (stdio): healthcheck=$hc"
    test "$hc" = "NONE"

    uid=$(docker run --rm --entrypoint id "$image" -u)
    owner=$(docker run --rm --entrypoint stat "$image" -c %u "$directory")
    echo "$file (stdio): runtime UID=$uid, $directory owner UID=$owner"
    test "$uid" -ne 0
    test "$uid" = "$owner"
    docker run --rm --entrypoint test "$image" -w "$directory"

    response=$(printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"check-docker","version":"1.0.0"}}}' | docker run --rm -i "$image")
    printf '%s\n' "$response" | python3 -c "import json, sys; msg = json.loads(sys.stdin.read()); res = msg.get('result', {}); assert msg.get('id') == 1 and res.get('protocolVersion') == '2025-03-26' and res.get('serverInfo', {}).get('name') == 'sellable' and 'tools' in res.get('capabilities', {}), msg"
    echo "$file (stdio): initialize ok"
)

check_image Dockerfile /app/data
check_image Dockerfile.mcp /tmp/sellable-sandbox verify_mcp_http
check_mcp_stdio
