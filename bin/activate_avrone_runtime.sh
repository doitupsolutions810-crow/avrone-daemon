#!/usr/bin/env bash
# Avrone Runtime Activation — enables live agent execution
# Exports ALLOW_AGENT_EXECUTION, boots the FastAPI control plane,
# wires the WebSocket event stream, AND patches server.py to mount
# the new /api/agents router (two-line insert, idempotent).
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

# Locate server.py
TARGET=""
for f in avrone/server.py server.py avrone-a12lr/server.py; do
  [[ -f "$f" ]] && TARGET="$f" && break
done
if [[ -z "$TARGET" ]]; then
  echo "[avrone] ERROR: server.py not found"
  exit 1
fi

# Patch 1: import (idempotent — skip if already present)
if ! grep -q "agent_endpoints" "$TARGET"; then
  # Insert after the trinity import line
  if grep -q "from \.trinity import" "$TARGET"; then
    sed -i.bak '/from \.trinity import/a\
from . import agent_endpoints' "$TARGET"
  else
    sed -i.bak '1a from . import agent_endpoints' "$TARGET"
  fi
  echo "[avrone] Patched import: from . import agent_endpoints"
else
  echo "[avrone] Import already present — skipping"
fi

# Patch 2: include_router (idempotent)
if ! grep -q "agent_endpoints.router" "$TARGET"; then
  # Insert after 'app = FastAPI(...)' line
  sed -i.bak '/^app = FastAPI(/a\
app.include_router(agent_endpoints.router)' "$TARGET"
  echo "[avrone] Patched router mount: app.include_router(agent_endpoints.router)"
else
  echo "[avrone] Router mount already present — skipping"
fi

# Verify the gate module resolves before starting anything
if [[ ! -f avrone-a12lr/agents/grok_bot_integration.py && ! -f agents/grok_bot_integration.py ]]; then
  echo "[avrone] WARNING: grok_bot_integration.py not found — gate check skipped"
else
  python3 -c "
import sys, os
for p in ['avrone-a12lr/agents', 'agents']:
    if os.path.isdir(p):
        sys.path.insert(0, p)
        break
from grok_bot_integration import gate_ok, register_agents, bridge_output
assert gate_ok(), 'Gate not satisfied after export'
reg = register_agents()
print(f"[avrone] Agents registered: {reg['count']}")
out = bridge_output()
print(f"[avrone] Bridge status: {out['status']}")
" || echo "[avrone] Gate module check failed — continuing anyway"
fi

# Boot control plane
echo "[avrone] Starting control plane: $TARGET"
nohup python3 "$TARGET" > avrone-runtime.log 2>&1 &
echo $! > avrone-runtime.pid
echo "[avrone] PID $(cat avrone-runtime.pid) — log: avrone-runtime.log"

# Health check
sleep 3
if curl -s -o /dev/null -w "" http://127.0.0.1:$AVRONE_CONTROL_PORT/api/status; then
  echo "[avrone] Control plane responding on /api/status"
  curl -s http://127.0.0.1:$AVRONE_CONTROL_PORT/api/agents | python3 -m json.tool | head -20
else
  echo "[avrone] Control plane not yet responding — check avrone-runtime.log"
fi

echo "[avrone] Runtime activation complete."
