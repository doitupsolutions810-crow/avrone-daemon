#!/usr/bin/env bash
# Avrone Runtime Activation — enables live agent execution
# Exports ALLOW_AGENT_EXECUTION, boots the FastAPI control plane,
# and wires the WebSocket event stream to the dashboard.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export ALLOW_AGENT_EXECUTION=true
export AVRONE_CONTROL_PORT="${AVRONE_CONTROL_PORT:-8000}"
export AVRONE_DASHBOARD_PORT="${AVRONE_DASHBOARD_PORT:-3000}"
export AVRONE_WS_PATH="/ws/events"

echo "[avrone] ALLOW_AGENT_EXECUTION=$ALLOW_AGENT_EXECUTION"
echo "[avrone] Control plane: http://127.0.0.1:$AVRONE_CONTROL_PORT"
echo "[avrone] Dashboard:      http://127.0.0.1:$AVRONE_DASHBOARD_PORT"
echo "[avrone] WebSocket HUD:  ws://127.0.0.1:$AVRONE_CONTROL_PORT$AVRONE_WS_PATH"

# Verify the gate module resolves before starting anything
if [[ ! -f avrone-a12lr/agents/grok_bot_integration.py ]]; then
  echo "[avrone] ERROR: grok_bot_integration.py not found"
  exit 1
fi

python3 -c "
import sys, os
sys.path.insert(0, 'avrone-a12lr/agents')
from grok_bot_integration import gate_ok, register_agents, bridge_output
assert gate_ok(), 'Gate not satisfied after export'
reg = register_agents()
print(f"[avrone] Agents registered: {reg['count']}")
out = bridge_output()
print(f"[avrone] Bridge status: {out['status']}")
"

# Boot control plane if present
if [[ -f avrone/server.py || -f server.py || -f avrone-a12lr/server.py ]]; then
  TARGET=""
  for f in avrone/server.py server.py avrone-a12lr/server.py; do
    [[ -f "$f" ]] && TARGET="$f" && break
  done
  echo "[avrone] Starting control plane: $TARGET"
  nohup python3 "$TARGET" > avrone-runtime.log 2>&1 &
  echo $! > avrone-runtime.pid
  echo "[avrone] PID $(cat avrone-runtime.pid) — log: avrone-runtime.log"
else
  echo "[avrone] No server.py found; gate enabled only. Start your control plane manually."
fi

echo "[avrone] Runtime activation complete."
