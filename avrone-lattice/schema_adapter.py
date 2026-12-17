#!/usr/bin/env python3
"""Schema adapter: makes the lattice Agent API speak the AVRONE A12LR
bridge_output contract so both HUDs (lattice + activation branch) render
the same agent tree. Maps AgentNode fields onto the six-agent registry
schema from grok_bot_integration.py."""
from __future__ import annotations
import json, os, time
from typing import Any, Dict, List

from lattice_core import LatticeMonitor, AgentState
from agent_factory import AgentFactory

# Canonical lattice the activation branch's bridge expects.
CANONICAL_LATTICE = "Control12"


def _state_map(state: AgentState) -> str:
    return {
        AgentState.SPAWNING: "registered",
        AgentState.THINKING: "thinking",
        AgentState.EXECUTING: "executing",
        AgentState.COMMUNICATING: "communicating",
        AgentState.EUREKA: "eureka",
        AgentState.FAILED: "failed",
        AgentState.RECOVERING: "recovering",
    }.get(state, "unknown")


def to_registry_agent(node) -> Dict[str, Any]:
    """Map one AgentNode to the A12LR registry entry shape."""
    entry = {
        "id": node.agent_id,
        "name": node.name,
        "role": node.role,
        "provider": "lattice-native",
        "status": _state_map(node.state),
        "lattice": CANONICAL_LATTICE,
        "eureka_count": node.eureka_count,
        "skills": node.skills,
        "tools": node.tools,
        "parent": node.parent_id,
        "children": node.children,
        "systemd_unit": node.systemd_unit,
        "mcp_endpoint": node.mcp_endpoint,
    }
    if node.terminal_session_id:
        entry["terminal_session"] = node.terminal_session_id
    return entry


def bridge_output(monitor: LatticeMonitor, factory: AgentFactory) -> Dict[str, Any]:
    """Produce the kg.production-training-result/v2 payload the activation
    branch's bridge_output() emits, populated from live lattice nodes."""
    agents = [to_registry_agent(n) for n in monitor.nodes.values()]
    return {
        "schema": "kg.production-training-result/v2",
        "status": "DEPLOYMENT_COMPLETE" if agents else "GATE_PENDING",
        "ts": time.time(),
        "control704": {
            "access": "lattice adapter bridge",
            "priority": "high",
            "identity": "Avrone Lattice Agent API",
            "lattice": f"Avrone Due'Krey / {CANONICAL_LATTICE}-lattice-op",
        },
        "integration": {
            "source": "avrone-lattice/agent_api.py + agent_factory.py",
            "factory_created": len(factory.created),
            "roles_available": list(__import__("agent_factory", fromlist=["ROLE_PRESETS"]).ROLE_PRESETS.keys()),
        },
        "agents": {
            "status": "AGENTS_REGISTERED",
            "count": len(agents),
            "agents": agents,
        },
        "dialogue": {
            "queue_bound": getattr(monitor.dialogue, "queue_bound", None),
            "knowledge_topics": len(getattr(monitor.dialogue, "knowledge_index", {})),
        },
        "next_operator_action": "curl -s localhost:8000/agents | jq",
    }


def attach_to_app(app, monitor: LatticeMonitor, factory: AgentFactory):
    """Mount /api/bridge-output onto the FastAPI agent_api app."""
    from fastapi import APIRouter
    router = APIRouter(prefix="/api")

    @router.get("/bridge-output")
    def bridge_output_route():
        return bridge_output(monitor, factory)

    @router.get("/registry")
    def registry_route():
        return [to_registry_agent(n) for n in monitor.nodes.values()]

    app.include_router(router)
    return app
