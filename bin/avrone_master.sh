#!/usr/bin/env bash
# AVRONE private master launcher.
# Starts only the explicitly isolated Docker runner and verifies the live API.
# It never edits source files, enables host execution, or widens network exposure.

set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export AVRONE_HOST="${AVRONE_HOST:-127.0.0.1}"
export AVRONE_PORT="${AVRONE_PORT:-8710}"
export AVRONE_PUBLIC_ACCESS="loopback"
export AVRONE_RUNNER="${AVRONE_RUNNER:-docker}"
export AVRONE_AGENT_CONTAINER="${AVRONE_AGENT_CONTAINER:-persistent}"
export AVRONE_AGENT_DOCKER_ISOLATE="${AVRONE_AGENT_DOCKER_ISOLATE:-0}"
export AVRONE_AGENT_FS="${AVRONE_AGENT_FS:-1}"
export AVRONE_AGENT_HOST_EXECUTION="deny"
export AVRONE_AGENTS_CAN_SHELL="${AVRONE_AGENTS_CAN_SHELL:-true}"
export AVRONE_ALLOW_NETWORK="${AVRONE_ALLOW_NETWORK:-true}"
export AVRONE_AGENT_ALLOW_NETWORK="${AVRONE_AGENT_ALLOW_NETWORK:-false}"
export AVRONE_DATA_DIR="${AVRONE_DATA_DIR:-./data}"

fail() {
  echo "[FAIL] $*" >&2
  exit 1
}

case "$AVRONE_HOST" in
  127.0.0.1|localhost|::1) ;;
  *) fail "This launcher is private-only; AVRONE_HOST must be loopback (127.0.0.1)." ;;
esac

[[ "$AVRONE_RUNNER" == "docker" ]] || fail "This activation branch requires AVRONE_RUNNER=docker. Host/LocalRunner execution is not accepted."
[[ "$AVRONE_AGENT_CONTAINER" == "persistent" || "$AVRONE_AGENT_DOCKER_ISOLATE" == "1" ]] || fail "Agent commands require persistent per-agent Docker homes or AVRONE_AGENT_DOCKER_ISOLATE=1."
[[ "$AVRONE_AGENT_HOST_EXECUTION" == "deny" ]] || fail "Host execution must remain denied."
[[ "$AVRONE_PORT" =~ ^[0-9]+$ ]] && (( AVRONE_PORT >= 1 && AVRONE_PORT <= 65535 )) || fail "AVRONE_PORT must be an integer from 1 to 65535."

command -v docker >/dev/null 2>&1 || fail "Docker CLI is unavailable; no fallback to LocalRunner is permitted."
docker info >/dev/null 2>&1 || fail "Docker daemon is not healthy; no fallback to LocalRunner is permitted."
command -v curl >/dev/null 2>&1 || fail "curl is required for the post-start health check."

BASE_URL="http://127.0.0.1:$AVRONE_PORT"
DATA_DIR="$AVRONE_DATA_DIR"
LOG_DIR="$DATA_DIR/runs"
mkdir -p "$LOG_DIR"
LOG_PATH="$LOG_DIR/avrone_master.log"
PID_PATH="$LOG_DIR/avrone_master.pid"

echo "=== AVRONE Master Launcher ==="
echo "Repository: $ROOT"
echo "Control plane: $BASE_URL"
echo "Runner: $AVRONE_RUNNER"
echo "Agent container mode: $AVRONE_AGENT_CONTAINER"
echo "Host execution: denied"
echo "Public bind: denied (loopback only)"
if [[ "$AVRONE_ALLOW_NETWORK" == "true" || "$AVRONE_ALLOW_NETWORK" == "1" ]]; then
  echo "[NOTE] Agent network is enabled at Docker/node scope; per-agent egress allowlists are not implemented."
else
  echo "Agent network: disabled"
fi

# Static wiring must exist in the reviewed source tree. Never patch server.py at runtime.
python3 - <<'PY'
from avrone.server import app

required = {
    ("GET", "/api/status"),
    ("GET", "/api/agents"),
    ("POST", "/api/agents"),
}
routes = set()
for route in app.routes:
    methods = getattr(route, "methods", set()) or set()
    path = getattr(route, "path", "")
    for method in methods:
        routes.add((method, path))
missing = sorted(required - routes)
if missing:
    raise SystemExit(f"agent API routes are not statically mounted: {missing}")
print("[OK] agent profile routes are statically mounted")
PY

# Reuse an already-healthy AVRONE instance only when its actual runner is Docker.
existing_health=""
if existing_health="$(curl --silent --show-error --fail --max-time 2 "$BASE_URL/api/status" 2>/dev/null)"; then
  existing_runner="$(printf '%s' "$existing_health" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("runner", ""))')"
  [[ "$existing_runner" == "docker" ]] || fail "An API is already listening but does not report runner=docker; refusing to reuse it."
  PID="existing"
else
  # Do not overwrite a PID belonging to a live process that failed its HTTP health check.
  if [[ -s "$PID_PATH" ]]; then
    old_pid="$(cat "$PID_PATH" 2>/dev/null || true)"
    if [[ "$old_pid" =~ ^[0-9]+$ ]] && kill -0 "$old_pid" 2>/dev/null; then
      fail "PID $old_pid is alive but the API health check failed. Inspect $LOG_PATH before restarting."
    fi
    rm -f "$PID_PATH"
  fi

  nohup python3 -m avrone.server >"$LOG_PATH" 2>&1 &
  PID=$!
  printf '%s\n' "$PID" >"$PID_PATH"

  healthy=""
  for attempt in $(seq 1 30); do
    if healthy="$(curl --silent --show-error --fail --max-time 2 "$BASE_URL/api/status" 2>/dev/null)"; then
      break
    fi
    if ! kill -0 "$PID" 2>/dev/null; then
      tail -n 60 "$LOG_PATH" >&2 || true
      fail "AVRONE exited before passing its health check. No host-runner fallback was attempted."
    fi
    sleep 1
  done
  [[ -n "$healthy" ]] || {
    tail -n 60 "$LOG_PATH" >&2 || true
    kill "$PID" 2>/dev/null || true
    fail "AVRONE did not become healthy within 30 seconds."
  }
  actual_runner="$(printf '%s' "$healthy" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("runner", ""))')"
  [[ "$actual_runner" == "docker" ]] || {
    kill "$PID" 2>/dev/null || true
    fail "Health endpoint reported runner=$actual_runner, not docker."
  }
fi

AGENTS_JSON="$(curl --silent --show-error --fail --max-time 5 "$BASE_URL/api/agents")" || fail "Agent profile API did not respond."
AGENT_COUNT="$(printf '%s' "$AGENTS_JSON" | python3 -c 'import json,sys; data=json.load(sys.stdin); assert isinstance(data,list); print(len(data))')"
STATUS_JSON="$(curl --silent --show-error --fail --max-time 5 "$BASE_URL/api/status")" || fail "Status API stopped responding."
PROVIDER="$(printf '%s' "$STATUS_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("provider","unknown"))')"

# Status is only emitted after both health endpoints return valid JSON.
python3 - "$BASE_URL" "$PID" "$LOG_PATH" "$AGENT_COUNT" "$PROVIDER" <<'PY'
import json, sys
base, pid, log_path, agent_count, provider = sys.argv[1:]
print(json.dumps({
    "status": "running",
    "control_url": base,
    "agents_api_url": base + "/api/agents",
    "capabilities_url": base + "/api/capabilities",
    "websocket_url": base + "/ws/events",
    "pid": pid,
    "log_path": log_path,
    "agent_profiles_registered": int(agent_count),
    "provider_configured": provider,
    "runner_verified": "docker",
    "host_execution": "denied",
    "network_policy": "server research network follows AVRONE_ALLOW_NETWORK; direct agent-shell egress follows AVRONE_AGENT_ALLOW_NETWORK (default off); per-agent destination allowlists unsupported",
    "profile_chat": "stored_not_executed",
    "public_bind": "disabled"
}, indent=2))
PY

echo "=== AVRONE control plane health verified ==="
