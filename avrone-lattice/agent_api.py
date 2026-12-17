#!/usr/bin/env python3
"""REST API for the Agent Factory — create, name, instruct, spawn, list agents.
Wraps AgentFactory so users (or the Grok-bot bridge) can manage the lattice
through HTTP instead of only in-process calls."""
from __future__ import annotations
import hmac
import json, os, time
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from lattice_core import LatticeMonitor
from agent_node import AgentNodeProvisioner
from agent_factory import AgentFactory, ROLE_PRESETS

def require_lattice_access(
    request: Request,
    x_lattice_admin_token: str | None = Header(default=None),
) -> None:
    """Fail closed until a dedicated lattice admin token is configured."""
    expected = os.getenv("AVRONE_LATTICE_ADMIN_TOKEN", "")
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Lattice API is disabled until AVRONE_LATTICE_ADMIN_TOKEN is configured.",
        )
    supplied = x_lattice_admin_token if isinstance(x_lattice_admin_token, str) else ""
    if not supplied or not hmac.compare_digest(expected.encode("utf-8"), supplied.encode("utf-8")):
        raise HTTPException(status_code=401, detail="Valid lattice admin token required.")


app = FastAPI(
    title="Avrone Lattice Agent API",
    version="0.1.0",
    dependencies=[Depends(require_lattice_access)],
)

monitor = LatticeMonitor()
provisioner = AgentNodeProvisioner(monitor)
factory = AgentFactory(monitor, provisioner)


class CreateAgentRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    role: str = "researcher"
    custom_instructions: str = ""
    parent_name: Optional[str] = None


class SpawnChildRequest(BaseModel):
    parent_name: str
    child_name: str = Field(..., min_length=1, max_length=64)
    role: str = "researcher"
    custom_instructions: str = ""


class AgentOut(BaseModel):
    name: str
    role: str
    id: str
    state: str
    eurekas: int
    parent: Optional[str]
    children: List[str]


@app.get("/health")
def health():
    return {"status": "ok", "nodes": len(monitor.nodes), "ts": time.time()}


@app.get("/roles")
def roles():
    return {k: {"skills": v["skills"], "tools": v["tools"]} for k, v in ROLE_PRESETS.items()}


@app.post("/agents", response_model=AgentOut, status_code=201)
def create_agent(req: CreateAgentRequest):
    parent_id = None
    if req.parent_name:
        parent = next((n for n in monitor.nodes.values() if n.name == req.parent_name), None)
        if not parent:
            raise HTTPException(404, f"parent '{req.parent_name}' not found")
        parent_id = parent.agent_id
    try:
        node = factory.create(name=req.name, role=req.role,
                              custom_instructions=req.custom_instructions,
                              parent_id=parent_id)
    except Exception as e:
        raise HTTPException(400, str(e))
    return AgentOut(name=node.name, role=node.role, id=node.agent_id,
                    state=node.state.value, eurekas=node.eureka_count,
                    parent=node.parent_id, children=node.children)


@app.post("/agents/spawn", response_model=AgentOut, status_code=201)
def spawn_child(req: SpawnChildRequest):
    child = factory.spawn_child(parent_name=req.parent_name, child_name=req.child_name,
                                role=req.role,
                                custom_instructions=req.custom_instructions)
    if not child:
        raise HTTPException(404, f"parent '{req.parent_name}' not found")
    return AgentOut(name=child.name, role=child.role, id=child.agent_id,
                    state=child.state.value, eurekas=child.eureka_count,
                    parent=child.parent_id, children=child.children)


@app.get("/agents", response_model=List[AgentOut])
def list_agents():
    return [AgentOut(**a) for a in factory.list_agents()]


@app.get("/agents/{name}", response_model=AgentOut)
def get_agent(name: str):
    node = next((n for n in monitor.nodes.values() if n.name == name), None)
    if not node:
        raise HTTPException(404, f"agent '{name}' not found")
    return AgentOut(name=node.name, role=node.role, id=node.agent_id,
                    state=node.state.value, eurekas=node.eureka_count,
                    parent=node.parent_id, children=node.children)


def _safe_activity_summary(thought: Any) -> tuple[str, str]:
    """Map internal activity text to a bounded operator event without returning raw reasoning."""
    text_value = thought if isinstance(thought, str) else ""
    lowered = text_value.lower()
    if "profile and private workspace registered" in lowered:
        return "workspace", "Private agent profile and workspace registered."
    if "shell action was blocked" in lowered or "no delegated shell_exec" in lowered:
        return "policy_block", "Shell action blocked by the agent execution policy."
    if "python ok" in lowered:
        return "runtime_check", "Python runtime check passed."
    if "python failed" in lowered:
        return "runtime_check", "Python runtime check failed; remediation is not assumed."
    if "spawned child" in lowered:
        return "delegation", "Child agent created with capabilities constrained by parent grants."
    if "workspace listing" in lowered:
        return "workspace", "Agent workspace inspection completed."
    if "evidence" in lowered or "source" in lowered:
        return "research", "Research or evidence-handling activity recorded."
    return "work_step", "Agent work step recorded; private reasoning is not exposed."


@app.get("/agents/{name}/activity")
def agent_activity(name: str, last: int = Query(default=20, ge=1, le=100)):
    node = next((n for n in monitor.nodes.values() if n.name == name), None)
    if not node:
        raise HTTPException(404, f"agent '{name}' not found")
    events = []
    for entry in list(node.thinking_log)[-last:]:
        kind, summary = _safe_activity_summary(
            entry.get("thought") if isinstance(entry, dict) else ""
        )
        events.append({
            "timestamp": entry.get("t") if isinstance(entry, dict) else None,
            "kind": kind,
            "summary": summary,
        })
    return {
        "name": name,
        "state": node.state.value,
        "runtime_status": node.runtime_status,
        "runtime_summary": node.runtime_summary,
        "edge_cases_tested": node.edge_cases_tested,
        "fixes_applied": node.fixes_applied,
        "recoveries": node.recoveries,
        "activity": events,
        "reasoning_visibility": "private",
    }


@app.get("/agents/{name}/thinking")
def agent_thinking_retired(name: str):
    node = next((n for n in monitor.nodes.values() if n.name == name), None)
    if not node:
        raise HTTPException(404, f"agent '{name}' not found")
    raise HTTPException(
        status_code=410,
        detail="Private reasoning is not exposed. Use /agents/{name}/activity for operator-safe events.",
    )


@app.get("/agents/{name}/eurekas")
def agent_eurekas(name: str, last: int = Query(default=20, ge=1, le=50)):
    node = next((n for n in monitor.nodes.values() if n.name == name), None)
    if not node:
        raise HTTPException(404, f"agent '{name}' not found")
    allowed_keys = {"fix", "rc_after", "files", "source", "url", "test", "status", "count", "result", "sha"}
    safe = []
    for item in node.discoveries[-last:]:
        evidence = item.get("evidence", {}) if isinstance(item, dict) else {}
        if not isinstance(evidence, dict):
            evidence = {}
        bounded = {}
        for key, value in evidence.items():
            if key not in allowed_keys:
                continue
            if isinstance(value, (str, int, float, bool)):
                bounded[key] = value[:500] if isinstance(value, str) else value
            elif isinstance(value, list):
                bounded[key] = [str(value_item)[:200] for value_item in value[:20]]
        safe.append({
            "timestamp": item.get("t"),
            "agent": item.get("agent", node.name),
            "discovery": str(item.get("discovery", ""))[:500],
            "evidence": bounded,
        })
    return {"name": name, "eurekas": safe, "reasoning_visibility": "private"}


@app.delete("/agents/{name}")
def remove_agent(name: str):
    node = next((n for n in monitor.nodes.values() if n.name == name), None)
    if not node:
        raise HTTPException(404, f"agent '{name}' not found")
    # detach from parent
    if node.parent_id and node.parent_id in monitor.nodes:
        parent = monitor.nodes[node.parent_id]
        parent.children = [c for c in parent.children if c != node.agent_id]
    del monitor.nodes[node.agent_id]
    return {"removed": name, "id": node.agent_id}


@app.get("/dialogue/knowledge")
def knowledge_index():
    return monitor.dialogue.knowledge_index if hasattr(monitor, "dialogue") else []
