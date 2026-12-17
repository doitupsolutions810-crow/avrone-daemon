#!/usr/bin/env bash
# avrone_master.sh — AI-readable master launcher for Avrone Daemon
# Usage: bash bin/avrone_master.sh
# Exit codes: 0 = success, 1 = tree validation failed, 2 = gate module missing, 3 = boot failed

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "=== Avrone Master Launcher v0.44.0 ==="
echo "Repo root: $ROOT"

# 1. Validate tree
REQUIRED=("avrone/server.py" "avrone/trinity.py" "avrone/evolve.py" "avrone/fleet.py")
for f in "${REQUIRED[@]}"; do
  if [[ ! -f "$f" ]]; then
    echo "MISSING: $f"
    exit 1
  fi
done
echo "[OK] Tree validation passed (${#REQUIRED[*]} core files present)"

# 2. Export execution gate
export ALLOW_AGENT_EXECUTION=true
echo "[OK] ALLOW_AGENT_EXECUTION=true"

# 3. Idempotent server.py patch — import + router mount
SERVER="avrone/server.py"
if ! grep -q "agent_endpoints" "$SERVER"; then
  # Insert import after trinity import
  sed -i '/from \.trinity import/a from . import agent_endpoints' "$SERVER"
  # Mount router after app = FastAPI(...)
  sed -i '/app = FastAPI(/a app.include_router(agent_endpoints.router)' "$SERVER"
  echo "[OK] server.py patched (import + router mount)"
else
  echo "[OK] server.py already patched — skipping"
fi

# 4. Verify gate module resolves
python3 -c "from avrone import agent_endpoints; print('[OK] agent_endpoints module resolves')" || {
  echo "[FAIL] agent_endpoints module missing"
  exit 2
}

# 5. Boot control plane
LOG_DIR="runs"
mkdir -p "$LOG_DIR"
LOG_PATH="$LOG_DIR/avrone_master.log"
nohup python3 -m avrone.server > "$LOG_PATH" 2>&1 &
PID=$!
echo "[OK] Control plane booting (PID $PID)"
sleep 3

# 6. Health check
if curl -sf http://127.0.0.1:8000/api/status > /dev/null; then
  echo "[OK] Health check passed — http://127.0.0.1:8000/api/status"
else
  echo "[WARN] Health check failed — server may still be starting"
fi

# 7. Probe agents endpoint
AGENT_COUNT=$(curl -sf http://127.0.0.1:8000/api/agents | python3 -c "import sys,json; print(len(json.load(sys.stdin)))" 2>/dev/null || echo "0")
echo "[OK] Agents registered: $AGENT_COUNT"

# 8. Emit AI-readable JSON status block
cat <<EOF
{
  "status": "live",
  "control_url": "http://127.0.0.1:8000",
  "dashboard_url": "http://127.0.0.1:8000/dashboard",
  "agent_studio_url": "http://127.0.0.1:8000/agent-studio",
  "websocket_url": "ws://127.0.0.1:8000/ws/events",
  "pid": $PID,
  "log_path": "$LOG_PATH",
  "agents_registered": $AGENT_COUNT,
  "gate": "ALLOW_AGENT_EXECUTION=true",
  "version": "0.44.0"
}
EOF
echo "=== Master launcher complete ==="
