#!/usr/bin/env bash
# Bring up the local, deliberately-vulnerable eval targets in Docker and wait until they answer.
# Idempotent: starts a stopped container, creates a missing one, leaves a healthy one alone.
# Targets:  OWASP Juice Shop -> http://127.0.0.1:3000   DVWA -> http://127.0.0.1:8080
# Reset between runs is handled by scripts/run_pentest.sh --container <name> (docker restart).
set -euo pipefail

JUICE_NAME="pentest-juice-shop"
JUICE_IMAGE="bkimminich/juice-shop:latest"
JUICE_PORT=3000
DVWA_NAME="dvwa"
DVWA_IMAGE="vulnerables/web-dvwa:latest"
DVWA_PORT=8080

log() { echo "[setup_targets] $*"; }

# ensure <name> <image> <host_port> <container_port>
ensure() {
    local name="$1" image="$2" host_port="$3" container_port="$4"
    if docker ps --format '{{.Names}}' | grep -qx "$name"; then
        log "$name already running"
        return
    fi
    if docker ps -a --format '{{.Names}}' | grep -qx "$name"; then
        log "starting existing container $name"
        docker start "$name" >/dev/null
        return
    fi
    if ! docker image inspect "$image" >/dev/null 2>&1; then
        log "pulling $image (first run only)..."
        docker pull "$image"
    fi
    log "creating $name on 127.0.0.1:$host_port"
    docker run -d --name "$name" -p "127.0.0.1:$host_port:$container_port" "$image" >/dev/null
}

wait_up() {
    local url="$1" tries=0
    log "waiting for $url ..."
    until curl -sf -o /dev/null "$url" || [ "$(curl -s -o /dev/null -w '%{http_code}' "$url")" != "000" ]; do
        tries=$((tries + 1))
        [ "$tries" -ge 60 ] && { echo "[setup_targets] ERROR: $url not reachable after 2 min" >&2; exit 1; }
        sleep 2
    done
    log "up: $url ($(curl -s -o /dev/null -w '%{http_code}' "$url"))"
}

ensure "$JUICE_NAME" "$JUICE_IMAGE" "$JUICE_PORT" 3000
ensure "$DVWA_NAME" "$DVWA_IMAGE" "$DVWA_PORT" 80
wait_up "http://127.0.0.1:$JUICE_PORT/"
wait_up "http://127.0.0.1:$DVWA_PORT/"

cat <<EOF
[setup_targets] ready.
  Juice Shop : http://127.0.0.1:$JUICE_PORT   (reset: docker restart $JUICE_NAME)
  DVWA       : http://127.0.0.1:$DVWA_PORT   (login admin/password, create DB once; reset: docker restart $DVWA_NAME)

Run an eval (app must be started with ./start.sh):
  .venv/bin/python -m qwen_harness.evaluate --app http://localhost:8765 --data data \\
     --label baseline evals/pentest_juiceshop.md

Or a one-off monitored run with auto-reset:
  ./scripts/run_pentest.sh --container $JUICE_NAME http://127.0.0.1:$JUICE_PORT
EOF
