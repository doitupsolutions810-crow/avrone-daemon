#!/usr/bin/env python3
"""REST API for the Agent Factory — create, name, instruct, spawn, list agents.
Wraps AgentFactory so users (or the Grok-bot bridge) can manage the lattice
through HTTP instead of only in-process calls."""
from __future__ import annotations
import hmac
import json, os, re, time
from urllib.parse import urlsplit, urlunsplit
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


def _safe_dialogue_payload(msg_type: Any, payload: Any) -> Dict[str, Any]:
    """Return only bounded, operator-safe evidence fields; never expose raw agent reasoning."""
    if not isinstance(payload, dict):
        return {}
    kind = getattr(msg_type, "value", str(msg_type))
    allowed_by_kind = {
        "knowledge": {"topic", "source", "url", "title", "repo"},
        "finding": {"topic", "source", "url", "title", "repo", "edge", "rc_after",
                    "blocked", "auto_fix_attempted", "auto_fixed_verified",
                    "auto_fix_failed_or_blocked"},
        "fix": {"edge", "rc_after"},
        "heartbeat": {"status", "state"},
        "task": {"task_id", "status", "summary"},
        "question": {"question_id", "summary"},
        "critique": {"topic", "status", "summary"},
        "eureka": {"topic", "status", "summary", "source", "url"},
    }
    allowed = allowed_by_kind.get(str(kind), {"topic", "status", "summary"})
    safe: Dict[str, Any] = {}
    for key, value in payload.items():
        if key not in allowed:
            continue
        if isinstance(value, str):
            bounded = value[:500]
            # Remove credential-like strings even from otherwise safe evidence fields.
            credential_pattern = re.compile(
                r"bearer\\s+[A-Za-z0-9._~+/-]{8,}|"
                r"(?:api[_-]?key|token|secret|password)\\s*[:=]\\s*[^\\s,;]+",
                re.IGNORECASE,
            )
            bounded = credential_pattern.sub("[REDACTED]", bounded)
            if key == "url":
                try:
                    parsed = urlsplit(bounded)
                    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                            or parsed.username is not None or parsed.password is not None):
                        continue
                    bounded = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
                except Exception:
                    continue
            elif key == "repo" and not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}", bounded):
                continue
            safe[key] = bounded
        elif isinstance(value, bool):
            safe[key] = value
        elif isinstance(value, (int, float)):
            safe[key] = value
    return safe


@app.get("/dialogue/messages")
async def dialogue_messages(last: int = Query(default=50, ge=1, le=100)):
    async with monitor.queue._lock:
        messages = list(monitor.queue._history[-last:])
    return {
        "messages": [
            {
                "id": str(message.msg_id)[:120],
                "sender_id": str(message.sender_id)[:80],
                "sender": str(message.sender_name)[:80],
                "recipient_id": str(message.recipient_id)[:80] if message.recipient_id else None,
                "type": str(getattr(message.msg_type, "value", message.msg_type))[:32],
                "timestamp": message.timestamp,
                "replied_to": str(message.replied_to)[:120] if message.replied_to else None,
                "acknowledged": bool(message.acknowledged),
                "payload": _safe_dialogue_payload(message.msg_type, message.payload),
                "reasoning_visibility": "private",
            }
            for message in messages
        ],
        "limit": last,
        "reasoning_visibility": "private",
    }


@app.get("/monitor/snapshot")
def monitor_snapshot():
    nodes = []
    for node in monitor.nodes.values():
        nodes.append({
            "id": str(node.agent_id)[:80],
            "name": str(node.name)[:80],
            "role": str(node.role)[:48],
            "state": node.state.value,
            "parent_id": str(node.parent_id)[:80] if node.parent_id else None,
            "children": [str(child)[:80] for child in node.children[:100]],
            "tool_grants": [str(tool)[:80] for tool in node.tools[:100]],
            "runtime_status": str(node.runtime_status)[:80],
            "runtime_summary": str(node.runtime_summary)[:300],
            "runtime_capabilities": {
                str(key)[:64]: str(value)[:120]
                for key, value in list(node.runtime_capabilities.items())[:32]
            },
            "edge_cases_tested": max(0, int(node.edge_cases_tested)),
            "fixes_applied": max(0, int(node.fixes_applied)),
            "recoveries": max(0, int(node.recoveries)),
            "eurekas": max(0, int(node.eureka_count)),
            "messages_sent": max(0, int(node.messages_sent)),
            "messages_received": max(0, int(node.messages_received)),
            "reasoning_visibility": "private",
        })
    events = []
    for event in list(monitor.events)[-100:]:
        if not isinstance(event, dict):
            continue
        events.append({
            "timestamp": event.get("t"),
            "event": str(event.get("event", "event"))[:80],
            "agent": str(event.get("agent", ""))[:80],
            "role": str(event.get("role", ""))[:48],
        })
    return {
        "uptime_s": round(max(0.0, time.time() - monitor.started), 1),
        "node_count": len(nodes),
        "message_count": len(monitor.queue._history),
        "eureka_count": sum(node["eurekas"] for node in nodes),
        "edge_cases_tested": sum(node["edge_cases_tested"] for node in nodes),
        "fixes_applied": sum(node["fixes_applied"] for node in nodes),
        "recoveries": sum(node["recoveries"] for node in nodes),
        "agents": nodes,
        "events": events,
        "reasoning_visibility": "private",
    }


@app.get("/dialogue/knowledge")
async def knowledge_index():
    async with monitor.queue._lock:
        return {
            "topics": {
                str(topic)[:200]: [str(message_id)[:120] for message_id in ids[-100:]]
                for topic, ids in list(monitor.queue._knowledge_index.items())[:100]
            },
            "message_count": len(monitor.queue._history),
            "reasoning_visibility": "private",
        }
