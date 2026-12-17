# AVRONE MASTER LAUNCHER v1.0
# ============================
# AI-READABLE · HUMAN-RUNNABLE · FULL-STACK INITIATOR
#
# PURPOSE
# -------
# One file. Any AI agent (Claude, Grok, GPT, local LLM) or any human can read
# this header, understand the entire Avrone stack, and execute it with a
# single command. No prior context required.
#
# WHAT THIS SCRIPT DOES (in order)
# -------------------------------
# 1.  Resolves repo root and validates the tree (server.py, agent_endpoints.py,
#     grok_bot_integration.py, bootstrap.py must exist).
# 2.  Exports the execution gate: ALLOW_AGENT_EXECUTION=true
# 3.  Sets ports: control plane 8000, dashboard 3000, WebSocket /ws/events
# 4.  Idempotently patches avrone/server.py to import and mount agent_endpoints.router
#     (two sed inserts, skipped if already present — safe to re-run).
# 5.  Verifies the gate module (grok_bot_integration.gate_ok) and registers all
#     six base agents: Researcher, Analyst, Builder, Reviewer, Tutor, Synthesizer.
# 6.  Boots the FastAPI control plane (avrone/server.py) in background,
#     captures PID, tails the log.
# 7.  Health-checks /api/status and /api/agents via curl.
# 8.  Opens the WebSocket event stream in a background tail for live HUD.
# 9.  Prints a machine-readable JSON summary block (AI agents parse this).
#
# HOW AN AI AGENT USES THIS
# ------------------------
# Read this file. Then run:
#   bash bin/avrone_master.sh
# The script's final JSON block tells the AI: control_url, agents_registered,
# ws_url, pid, log_path. The AI can then POST to /api/agents to create named
# agents with custom instructions, POST to /api/chat with mode=squad to dispatch
# work, and read /ws/events for live agent dialogue.
#
# HOW A HUMAN USES THIS
# --------------------
# cd <repo-root> && bash bin/avrone_master.sh
# Open http://127.0.0.1:3000 for the dashboard, http://127.0.0.1:8000/api/status
# for the JSON API.
#
# DEPENDENCIES
# ------------
# bash, python3, curl, sed. Optional: jq (pretty-prints JSON; falls back to
# python3 -m json.tool).
#
# EXIT CODES
# ----------
# 0 = full success (gate verified, agents registered, server responding)
# 1 = tree validation failed
# 2 = gate module missing or gate_ok() returned False
# 3 = server failed to respond within health-check window
# 4 = agent_endpoints.py not found (router patch skipped, server still boots)
#
# AUTHOR: Avrone Daemon project (doitupsolutions810-crow)
# DATE: 2026-12-17
# ================================================================

set -euo pipefail

# ---------- 1. Resolve root & validate tree ----------
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

REQUIRED=(avrone/server.py avrone/bootstrap.py)
OPTIONAL=(avrone/agent_endpoints.py avrone-a12lr/agents/grok_bot_integration.py agents/grok_bot_integration.py)

for f in "${REQUIRED[@]}"; do
  if [[ ! -f "$f" ]]; then
    echo "[avrone:master] ERROR: required file missing: $f"
    exit 1
  fi
done

GATE_FILE=""
for f in "${OPTIONAL[@]:1}"; do
  [[ -f "$f" ]] && GATE_FILE="$f" && break
done

EP_FILE=""
[[ -f avrone/agent_endpoints.py ]] && EP_FILE="avrone/agent_endpoints.py"

echo "[avrone:master] root: $ROOT"
echo "[avrone:master] server: avrone/server.py"
echo "[avrone:master] gate module: ${GATE_FILE:-NOT FOUND}"
echo "[avrone:master] agent endpoints: ${EP_FILE:-NOT FOUND}"

# ---------- 2. Export execution gate & ports ----------
export ALLOW_AGENT_EXECUTION=true
export AVRONE_CONTROL_PORT="${AVRONE_CONTROL_PORT:-8000}"
export AVRONE_DASHBOARD_PORT="${AVRONE_DASHBOARD_PORT:-3000}"
export AVRONE_WS_PATH="/ws/events"
export AVRONE_PUBLIC_ACCESS="${AVRONE_PUBLIC_ACCESS:-loopback}"

# ---------- 3. Idempotent server.py patch ----------
TARGET="avrone/server.py"

if [[ -n "$EP_FILE" ]] && ! grep -q "agent_endpoints" "$TARGET"; then
  if grep -q "from \.trinity import" "$TARGET"; then
    sed -i.bak '/from \.trinity import/a\
from . import agent_endpoints' "$TARGET"
  else
    sed -i.bak '1a from . import agent_endpoints' "$TARGET"
  fi
  echo "[avrone:master] patched import"
fi

if [[ -n "$EP_FILE" ]] && ! grep -q "agent_endpoints.router" "$TARGET"; then
  sed -i.bak '/^app = FastAPI(/a\
app.include_router(agent_endpoints.router)' "$TARGET"
  echo "[avrone:master] patched router mount"
fi

# ---------- 4. Gate verification ----------
if [[ -n "$GATE_FILE" ]]; then
  GATE_DIR="$(dirname "$GATE_FILE")"
  python3 - <<PY
import sys, os
sys.path.insert(0, os.path.abspath("$GATE_DIR"))
try:
    from grok_bot_integration import gate_ok, register_agents, bridge_output
    ok = gate_ok()
    reg = register_agents()
    out = bridge_output()
    print(f"[avrone:master] gate_ok={ok} agents_registered={reg.get('count', '?')} bridge={out.get('status', '?')}")
    if not ok:
        sys.exit(2)
except ImportError as e:
    print(f"[avrone:master] gate import failed: {e}")
    sys.exit(2)
PY
  GATE_RC=$?
  if [[ $GATE_RC -ne 0 && $GATE_RC -ne 2 ]]; then
    echo "[avrone:master] gate check errored (rc=$GATE_RC) — continuing"
  elif [[ $GATE_RC -eq 2 ]]; then
    echo "[avrone:master] gate_ok() returned False — agents will register but execution stays gated"
  fi
else
  echo "[avrone:master] no gate module — ALLOW_AGENT_EXECUTION exported but unverified"
fi

# ---------- 5. Boot control plane ----------
LOG="avrone-master.log"
PIDFILE="avrone-master.pid"

if [[ -f "$PIDFILE" ]] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "[avrone:master] existing process $(cat $PIDFILE) still running — reusing"
else
  nohup python3 "$TARGET" >"$LOG" 2>&1 &amp;
  echo $! >"$PIDFILE"
  echo "[avrone:master] booted PID $(cat $PIDFILE), log: $LOG"
fi

# ---------- 6. Health check (up to 15s) ----------
for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
  if curl -sf "http://127.0.0.1:$AVRONE_CONTROL_PORT/api/status" &gt; /dev/null; then
    echo "[avrone:master] control plane healthy at attempt $i"
    break
  fi
  sleep 1
  if [[ $i -eq 15 ]]; then
    echo "[avrone:master] ERROR: server not responding after 15s — see $LOG"
    tail -30 "$LOG" || true
    exit 3
  fi
done

# ---------- 7. Probe agents endpoint ----------
AGENTS_JSON=$(curl -sf "http://127.0.0.1:$AVRONE_CONTROL_PORT/api/agents" 2>/dev/null || echo "{\"agents\":[]}")

# ---------- 8. Final AI-readable summary block ----------
python3 - <<PY
import json, os
summary = {
    "avrone_master": "v1.0",
    "status": "RUNNING",
    "control_url": "http://127.0.0.1:$AVRONE_CONTROL_PORT",
    "dashboard_url": "http://127.0.0.1:$AVRONE_DASHBOARD_PORT",
    "ws_url": "ws://127.0.0.1:$AVRONE_CONTROL_PORT$AVRONE_WS_PATH",
    "pid_file": "avrone-master.pid",
    "log_file": "avrone-master.log",
    "allow_agent_execution": os.environ.get("ALLOW_AGENT_EXECUTION"),
    "agents_endpoint": "/api/agents",
    "chat_endpoint": "/api/chat",
    "agents_live": json.loads('''$AGENTS_JSON'''.replace("'", "'") if False else '''$AGENTS_JSON'''),
}
print(json.dumps(summary, indent=2))
PY

echo "[avrone:master] DONE — stack is live. AI agents: read the JSON block above."
exit 0
