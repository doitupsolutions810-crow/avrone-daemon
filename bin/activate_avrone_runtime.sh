#!/usr/bin/env bash
# activate_avrone_runtime.sh — flips the execution gate and registers base agents
# Usage: bash bin/activate_avrone_runtime.sh
# Safe to re-run (idempotent).

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "=== Avrone Runtime Activation v0.44.0 ==="

# Export gate
export ALLOW_AGENT_EXECUTION=true
echo "[OK] Gate exported: ALLOW_AGENT_EXECUTION=$ALLOW_AGENT_EXECUTION"

# Verify bridge module
if python3 -c "from avrone.grok_bot_integration import register_agents" 2>/dev/null; then
  echo "[OK] grok_bot_integration.register_agents resolves"
  python3 -c "
from avrone.grok_bot_integration import register_agents
result = register_agents()
print(f'[OK] Registered {len(result)} agents: {list(result.keys())}')
"
else
  echo "[WARN] grok_bot_integration not importable — agents remain declarative"
fi

# Verify conclude bridge gate status
if python3 -c "from avrone.conclude_bridge import gate_status" 2>/dev/null; then
  python3 -c "from avrone.conclude_bridge import gate_status; print('[OK] Gate status:', gate_status())"
else
  echo "[WARN] conclude_bridge.gate_status not available"
fi

echo "=== Activation complete — agents are live when control plane is running ==="
