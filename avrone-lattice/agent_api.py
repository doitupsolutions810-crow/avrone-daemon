#!/usr/bin/env python3
"""REST API for the Agent Factory — create, name, instruct, spawn, list agents.
Wraps AgentFactory so users (or the Grok-bot bridge) can manage the lattice
through HTTP instead of only in-process calls."""
from __future__ import annotations
import json, time
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from lattice_core import LatticeMonitor
from agent_node import AgentNodeProvisioner
from agent_factory import AgentFactory, ROLE_PRESETS

app = FastAPI(title="Avrone Lattice Agent API", version="0.1.0")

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


@app.get("/agents/{name}/thinking")
def agent_thinking(name: str, last: int = 20):
    node = next((n for n in monitor.nodes.values() if n.name == name), None)
    if not node:
        raise HTTPException(404, f"agent '{name}' not found")
    return {"name": name, "thoughts": node.thinking_log[-last:]}


@app.get("/agents/{name}/eurekas")
def agent_eurekas(name: str):
    node = next((n for n in monitor.nodes.values() if n.name == name), None)
    if not node:
        raise HTTPException(404, f"agent '{name}' not found")
    return {"name": name, "eurekas": node.discoveries}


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
