#!/usr/bin/env python3
"""Avrone Lattice Core — monitors agent orchestration, tracks thinking logs,
propagates discoveries, and surfaces eureka moments across the node graph."""
from __future__ import annotations
import asyncio, json, time, uuid, logging
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Set
from collections import defaultdict, deque

log = logging.getLogger("avrone.lattice")

class NodeState(str, Enum):
    SPAWNING = "spawning"
    IDLE = "idle"
    THINKING = "thinking"
    EXECUTING = "executing"
    COMMUNICATING = "communicating"
    EUREKA = "eureka"
    FAILED = "failed"
    RECOVERING = "recovering"

class MessageType(str, Enum):
    TASK = "task"
    FINDING = "finding"
    QUESTION = "question"
    FIX = "fix"
    EUREKA = "eureka"
    KNOWLEDGE = "knowledge"
    HEARTBEAT = "heartbeat"
    CRITIQUE = "critique"

@dataclass
class AgentNode:
    agent_id: str
    name: str
    role: str
    instructions: str
    state: NodeState = NodeState.SPAWNING
    parent_id: Optional[str] = None
    children: List[str] = field(default_factory=list)
    skills: List[str] = field(default_factory=list)
    tools: List[str] = field(default_factory=list)
    memory_keys: List[str] = field(default_factory=list)
    eureka_count: int = 0
    messages_sent: int = 0
    messages_received: int = 0
    fixes_applied: int = 0
    edge_cases_tested: int = 0
    last_active: float = field(default_factory=time.time)
    thinking_log: deque = field(default_factory=lambda: deque(maxlen=500))
    discoveries: List[Dict[str, Any]] = field(default_factory=list)
    systemd_unit: str = ""
    cgroup_path: str = ""
    env_vars: Dict[str, str] = field(default_factory=dict)
    mcp_endpoint: str = ""
    terminal_session: str = ""
    workdir: str = ""
    runtime_status: str = "profile_only"
    runtime_summary: str = "Agent profile registered; separate worker, systemd and MCP adapters are not attached."
    runtime_capabilities: Dict[str, str] = field(default_factory=dict)
    systemd_status: str = "adapter_required"
    shell_status: str = "docker_adapter_required"
    network_status: str = "disabled"
    mcp_status: str = "not_started"
    recoveries: int = 0

    def think(self, thought: str):
        entry = {"t": time.time(), "thought": thought}
        self.thinking_log.append(entry)
        self.last_active = time.time()
        self.state = NodeState.THINKING
        log.info(f"[{self.name}] THINK: {thought[:120]}")

    def eureka(self, discovery: str, evidence: Dict[str, Any]):
        self.state = NodeState.EUREKA
        self.eureka_count += 1
        rec = {"t": time.time(), "discovery": discovery, "evidence": evidence,
               "agent": self.name, "id": self.agent_id}
        self.discoveries.append(rec)
        log.info(f"[{self.name}] EUREKA #{self.eureka_count}: {discovery[:160]}")
        return rec

@dataclass
class DialogueMessage:
    msg_id: str
    sender_id: str
    sender_name: str
    recipient_id: Optional[str]  # None = broadcast
    msg_type: MessageType
    payload: Dict[str, Any]
    timestamp: float = field(default_factory=time.time)
    replied_to: Optional[str] = None
    acknowledged: bool = False

class DialogueQueue:
    """Typed inter-agent message bus with knowledge propagation and critique routing."""
    def __init__(self):
        self._queues: Dict[str, deque] = defaultdict(lambda: deque(maxlen=1000))
        self._broadcast: deque = deque(maxlen=2000)
        self._history: List[DialogueMessage] = []
        self._knowledge_index: Dict[str, List[str]] = defaultdict(list)
        self._lock = asyncio.Lock()

    async def send(self, msg: DialogueMessage):
        async with self._lock:
            self._history.append(msg)
            if msg.recipient_id:
                self._queues[msg.recipient_id].append(msg)
            else:
                self._broadcast.append(msg)
                for q in self._queues.values():
                    q.append(msg)
            if msg.msg_type == MessageType.KNOWLEDGE:
                topic = msg.payload.get("topic", "general")
                self._knowledge_index[topic].append(msg.msg_id)

    async def receive(self, agent_id: str, n: int = 10) -> List[DialogueMessage]:
        async with self._lock:
            out = []
            q = self._queues[agent_id]
            while q and len(out) < n:
                out.append(q.popleft())
            b = self._broadcast
            # deliver unread broadcasts
            for m in list(b)[-n:]:
                if m.sender_id != agent_id:
                    out.append(m)
            return out

    def knowledge_on(self, topic: str) -> List[str]:
        return self._knowledge_index.get(topic, [])

class LatticeMonitor:
    """Watches the full node graph: states, dialogue flow, eurekas, failures."""
    def __init__(self):
        self.nodes: Dict[str, AgentNode] = {}
        self.queue = DialogueQueue()
        self.events: deque = deque(maxlen=5000)
        self.started = time.time()

    def register(self, node: AgentNode):
        self.nodes[node.agent_id] = node
        self.events.append({"t": time.time(), "event": "node_registered",
                            "agent": node.name, "role": node.role})

    def snapshot(self) -> Dict[str, Any]:
        return {
            "uptime_s": round(time.time() - self.started, 1),
            "node_count": len(self.nodes),
            "states": {n.name: n.state.value for n in self.nodes.values()},
            "eurekas": sum(n.eureka_count for n in self.nodes.values()),
            "messages": len(self.queue._history),
            "discoveries": [d for n in self.nodes.values() for d in n.discoveries[-3:]],
            "top_thinkers": sorted(
                [(n.name, len(n.thinking_log)) for n in self.nodes.values()],
                key=lambda x: -x[1])[:5],
        }

    def render_collusion_log(self, limit: int = 40) -> str:
        lines = ["=== AGENT COLLUSION LOG ===", f"nodes={len(self.nodes)} msgs={len(self.queue._history)}"]
        for m in self.queue._history[-limit:]:
            lines.append(f"[{time.strftime('%H:%M:%S', time.localtime(m.timestamp))}] "
                         f"{m.sender_name} -> {m.recipient_id or 'ALL'} "
                         f"({m.msg_type.value}): {json.dumps(m.payload)[:140]}")
        return "\n".join(lines)
