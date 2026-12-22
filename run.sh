#!/usr/bin/env bash
# Helper for the OpenBelfry local container. Auto-detects Docker or Podman.
#
#   ./run.sh up       build and start (detached)
#   ./run.sh down     stop and remove the container (keeps /data volume)
#   ./run.sh logs     follow container logs (sign-in codes are printed here)
#   ./run.sh status   show container state, health and the local URLs
#   ./run.sh reset    remove the container AND the /data volume, then start fresh
set -euo pipefail

cd "$(dirname "$0")"

CONTAINER_NAME="openbelfry-local"
PORT="${BELFRY_PORT:-8180}"

detect_engine() {
  if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    ENGINE="docker"
    if docker compose version >/dev/null 2>&1; then
      COMPOSE=(docker compose)
    elif command -v docker-compose >/dev/null 2>&1; then
      COMPOSE=(docker-compose)
    else
      echo "error: docker found but 'docker compose' is not available" >&2
      exit 1
    fi
  elif command -v podman >/dev/null 2>&1 && podman info >/dev/null 2>&1; then
    ENGINE="podman"
    if podman compose version >/dev/null 2>&1; then
      COMPOSE=(podman compose)
    elif command -v podman-compose >/dev/null 2>&1; then
      COMPOSE=(podman-compose)
    else
      echo "error: podman found but 'podman compose' is not available" >&2
      exit 1
    fi
  else
    echo "error: neither docker nor podman is available (or the engine is not running)" >&2
    exit 1
  fi
}

usage() {
  sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
}

detect_engine

case "${1:-}" in
  up)
    echo "Using $ENGINE ($(printf '%s ' "${COMPOSE[@]}"))..."
    "${COMPOSE[@]}" up -d --build
    echo
    echo "Waiting for $CONTAINER_NAME to become healthy..."
    for _ in $(seq 1 90); do
      status="$($ENGINE inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$CONTAINER_NAME" 2>/dev/null || echo unknown)"
      if [ "$status" = "healthy" ]; then
        echo "OpenBelfry Local is healthy."
        echo "  Home:      http://127.0.0.1:${PORT}/"
        echo "  Sign in:   http://127.0.0.1:${PORT}/connect/authorize"
        echo "  Console:   http://127.0.0.1:${PORT}/console"
        echo "  Apps:      http://127.0.0.1:${PORT}/apps"
        echo "  Admin:     dev@belfry.local"
        echo "  Codes:     $ENGINE logs -f $CONTAINER_NAME"
        exit 0
      fi
      sleep 1
    done
    echo "Container did not report healthy in time. Recent logs:" >&2
    "$ENGINE" logs --tail 80 "$CONTAINER_NAME" >&2 || true
    exit 1
    ;;
  down)
    "${COMPOSE[@]}" down
    ;;
  logs)
    "$ENGINE" logs -f "$CONTAINER_NAME"
    ;;
  status)
    "$ENGINE" ps -a --filter "name=^/${CONTAINER_NAME}$" || true
    echo
    echo "Health: $($ENGINE inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$CONTAINER_NAME" 2>/dev/null || echo 'not found')"
    echo "--- endpoint checks ---"
    for path in /health /.well-known/belfry.json / /console /apps; do
      code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${PORT}${path}" 2>/dev/null || echo 000)"
      printf '  %-28s HTTP %s\n' "$path" "$code"
    done
    ;;
  reset)
    echo "This removes the $CONTAINER_NAME container and its belfry-data volume (all local data: register, signer keys, secrets, dev mail)."
    if [ "${2:-}" != "--yes" ]; then
      read -r -p "Continue? [y/N] " reply
      case "$reply" in
        y|Y|yes|YES) ;;
        *) echo "Aborted."; exit 1 ;;
      esac
    fi
    "${COMPOSE[@]}" down -v --remove-orphans || true
    "$ENGINE" rm -f "$CONTAINER_NAME" >/dev/null 2>&1 || true
    "${COMPOSE[@]}" up -d --build
    echo "Fresh OpenBelfry Local started. Follow logs: $ENGINE logs -f $CONTAINER_NAME"
    ;;
  *)
    usage
    exit 1
    ;;
esac
