#!/bin/sh
set -eu

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
IMAGE=avrone-agent-egress-proxy:local
CONTAINER=avrone-agent-egress-proxy
NETWORK=avrone-agent-egress

if [ -z "${AVRONE_EGRESS_ALLOWED_HOSTS:-}" ]; then
  echo "AVRONE_EGRESS_ALLOWED_HOSTS is required; use an exact comma-separated DNS allowlist." >&2
  exit 2
fi
if ! command -v docker >/dev/null 2>&1; then
  echo "Docker CLI is required." >&2
  exit 2
fi

if docker container inspect "$CONTAINER" >/dev/null 2>&1; then
  echo "Container $CONTAINER already exists; inspect it before replacing it." >&2
  exit 1
fi

docker build --file "$ROOT_DIR/Dockerfile.egress" --tag "$IMAGE" "$ROOT_DIR"

if ! docker network inspect "$NETWORK" >/dev/null 2>&1; then
  docker network create --driver bridge "$NETWORK" >/dev/null
fi
DRIVER=$(docker network inspect --format '{{.Driver}}' "$NETWORK")
if [ "$DRIVER" != "bridge" ]; then
  echo "Network $NETWORK must use the bridge driver (found: $DRIVER)." >&2
  exit 1
fi

docker run --detach \
  --name "$CONTAINER" \
  --restart unless-stopped \
  --network "$NETWORK" \
  --network-alias "$CONTAINER" \
  --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,nodev,size=16m \
  --cap-drop ALL \
  --security-opt no-new-privileges \
  --pids-limit 64 \
  --memory 192m \
  --cpus 0.50 \
  --env AVRONE_EGRESS_ALLOWED_HOSTS \
  "$IMAGE" >/dev/null

attempt=0
while [ "$attempt" -lt 30 ]; do
  HEALTH=$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}missing{{end}}' "$CONTAINER" 2>/dev/null || true)
  if [ "$HEALTH" = "healthy" ]; then
    echo "AVRONE egress proxy is healthy on the private Docker network $NETWORK."
    exit 0
  fi
  if [ "$HEALTH" = "unhealthy" ] || [ "$HEALTH" = "missing" ]; then
    docker logs "$CONTAINER" >&2 || true
    echo "AVRONE egress proxy did not become healthy (status: $HEALTH)." >&2
    exit 1
  fi
  sleep 1
  attempt=$((attempt + 1))
done

docker logs "$CONTAINER" >&2 || true
echo "AVRONE egress proxy health check timed out." >&2
exit 1
