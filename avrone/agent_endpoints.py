"""agent_endpoints.py — Agent creation, naming, memory, and chat-log API.

Wired into server.py via: app.include_router(agent_endpoints.router)
Persists agents to SQLite (avrone_memory.db) with durable namespaces.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/agents", tags=["agents"])

DB_PATH = "avrone_memory.db"

BASE_PROFILES = {
    "Researcher": "Investigates topics, gathers sources, logs findings.",
    "Analyst": "Breaks problems into components, produces structured analysis.",
    "Builder": "Writes and modifies code, runs tests, iterates on failures.",
    "Reviewer": "Audits output for correctness, security, and regressions.",
    "Tutor": "Explains concepts clearly, adapts to the learner's level.",
    "Synthesizer": "Merges multiple agent outputs into coherent conclusions.",
}


class AgentCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    profile: str = Field(..., description="One of the six base profiles")
    instructions: str = Field(..., min_length=1)
    tools: list[str] = Field(default_factory=list)


class AgentOut(BaseModel):
    id: str
    name: str
    profile: str
    instructions: str
    tools: list[str]
    memory_namespace: str
    created_at: str
    status: str


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS agents (
            id TEXT PRIMARY KEY,
            name TEXT UNIQUE NOT NULL,
            profile TEXT NOT NULL,
            instructions TEXT NOT NULL,
            tools TEXT NOT NULL,
            memory_namespace TEXT NOT NULL,
            created_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'registered'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_memory (
            namespace TEXT NOT NULL,
            key TEXT NOT NULL,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (namespace, key)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_chat_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            agent_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


@router.post("", response_model=AgentOut, status_code=201)
def create_agent(body: AgentCreate) -> AgentOut:
    if body.profile not in BASE_PROFILES:
        raise HTTPException(400, f"Unknown profile '{body.profile}'. Choose from {list(BASE_PROFILES)}")
    agent_id = str(uuid.uuid4())
    namespace = f"agent:{body.name.lower().replace(' ', '_')}"
    now = datetime.now(timezone.utc).isoformat()
    conn = _db()
    try:
        conn.execute(
            "INSERT INTO agents (id, name, profile, instructions, tools, memory_namespace, created_at) VALUES (?,?,?,?,?,?,?)",
            (agent_id, body.name, body.profile, body.instructions, json.dumps(body.tools), namespace, now),
        )
        conn.commit()
    except sqlite3.IntegrityError:
        raise HTTPException(409, f"Agent named '{body.name}' already exists")
    finally:
        conn.close()
    return AgentOut(
        id=agent_id, name=body.name, profile=body.profile, instructions=body.instructions,
        tools=body.tools, memory_namespace=namespace, created_at=now, status="registered",
    )


@router.get("", response_model=list[AgentOut])
def list_agents() -> list[AgentOut]:
    conn = _db()
    rows = conn.execute("SELECT * FROM agents ORDER BY created_at").fetchall()
    conn.close()
    return [
        AgentOut(
            id=r["id"], name=r["name"], profile=r["profile"], instructions=r["instructions"],
            tools=json.loads(r["tools"]), memory_namespace=r["memory_namespace"],
            created_at=r["created_at"], status=r["status"],
        )
        for r in rows
    ]


@router.get("/{agent_id}", response_model=AgentOut)
def get_agent(agent_id: str) -> AgentOut:
    conn = _db()
    r = conn.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
    conn.close()
    if not r:
        raise HTTPException(404, "Agent not found")
    return AgentOut(
        id=r["id"], name=r["name"], profile=r["profile"], instructions=r["instructions"],
        tools=json.loads(r["tools"]), memory_namespace=r["memory_namespace"],
        created_at=r["created_at"], status=r["status"],
    )


@router.get("/{agent_id}/logs")
def agent_logs(agent_id: str, limit: int = 50) -> list[dict[str, Any]]:
    conn = _db()
    rows = conn.execute(
        "SELECT role, content, created_at FROM agent_chat_logs WHERE agent_id=? ORDER BY id DESC LIMIT ?",
        (agent_id, limit),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


@router.post("/{agent_id}/chat")
def agent_chat(agent_id: str, body: dict[str, str]) -> dict[str, str]:
    """Append a user message and return the agent's stored instructions as context seed."""
    conn = _db()
    r = conn.execute("SELECT name, instructions FROM agents WHERE id=?", (agent_id,)).fetchone()
    if not r:
        conn.close()
        raise HTTPException(404, "Agent not found")
    now = datetime.now(timezone.utc).isoformat()
    msg = body.get("message", "")
    conn.execute(
        "INSERT INTO agent_chat_logs (agent_id, role, content, created_at) VALUES (?,?,?,?)",
        (agent_id, "user", msg, now),
    )
    conn.commit()
    conn.close()
    return {"agent": r["name"], "context_seed": r["instructions"], "received": msg}
