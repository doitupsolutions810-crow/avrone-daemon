"""Private, persistent agent-profile API for the AVRONE control plane.

All routes inherit the daemon's local/admin access policy. Profiles are durable
records; a stored profile or chat message is not represented as a running agent.
"""
from __future__ import annotations

import json
import os
import sqlite3
import stat
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field


def _require_local_access(
    request: Request,
    x_admin_token: str | None = Header(default=None),
) -> None:
    # Import lazily to avoid a module cycle: server mounts this router at import time,
    # while the dependency is only evaluated after the app has finished importing.
    from .server import require_local
    require_local(request, x_admin_token)


router = APIRouter(
    prefix="/api/agents",
    tags=["agents"],
    dependencies=[Depends(_require_local_access)],
)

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
    profile: str = Field(..., min_length=1, max_length=32)
    instructions: str = Field(..., min_length=1, max_length=4000)
    tools: list[str] = Field(default_factory=list, max_length=64)


class AgentChat(BaseModel):
    message: str = Field(..., min_length=1, max_length=20000)


class AgentOut(BaseModel):
    id: str
    name: str
    profile: str
    instructions: str
    tools: list[str]
    memory_namespace: str
    created_at: str
    status: str


def _database_path() -> Path:
    """Use a private database directory below AVRONE_DATA_DIR; never the process cwd."""
    from .config import settings

    directory = Path(settings.data_dir) / "agents"
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if directory.is_symlink() or not directory.is_dir():
            raise OSError("agent database directory is not a real directory")
        os.chmod(directory, 0o700)
        path = directory / "avrone_agents.sqlite3"
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
        fd = os.open(path, flags, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise OSError("agent database must be a regular single-link file")
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        return path
    except OSError as exc:
        raise HTTPException(500, "Agent database storage is unavailable or unsafe") from exc


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_database_path()), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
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
    conn.execute(
        "CREATE INDEX IF NOT EXISTS agent_chat_logs_agent_id_idx ON agent_chat_logs(agent_id, id)"
    )
    conn.commit()
    return conn


@router.post("", response_model=AgentOut, status_code=201)
def create_agent(body: AgentCreate) -> AgentOut:
    if body.profile not in BASE_PROFILES:
        raise HTTPException(400, f"Unknown profile '{body.profile}'. Choose from {list(BASE_PROFILES)}")
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Agent name must contain a non-whitespace character")
    agent_id = str(uuid.uuid4())
    namespace = f"agent:{agent_id}"
    now = datetime.now(timezone.utc).isoformat()
    conn = _db()
    try:
        conn.execute(
            "INSERT INTO agents (id, name, profile, instructions, tools, memory_namespace, created_at) VALUES (?,?,?,?,?,?,?)",
            (agent_id, name, body.profile, body.instructions, json.dumps(body.tools), namespace, now),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, f"Agent named '{name}' already exists") from exc
    finally:
        conn.close()
    return AgentOut(
        id=agent_id, name=name, profile=body.profile, instructions=body.instructions,
        tools=body.tools, memory_namespace=namespace, created_at=now, status="registered",
    )


@router.get("", response_model=list[AgentOut])
def list_agents() -> list[AgentOut]:
    conn = _db()
    try:
        rows = conn.execute("SELECT * FROM agents ORDER BY created_at").fetchall()
        return [
            AgentOut(
                id=row["id"], name=row["name"], profile=row["profile"], instructions=row["instructions"],
                tools=json.loads(row["tools"]), memory_namespace=row["memory_namespace"],
                created_at=row["created_at"], status=row["status"],
            )
            for row in rows
        ]
    finally:
        conn.close()


@router.get("/{agent_id}", response_model=AgentOut)
def get_agent(agent_id: str) -> AgentOut:
    conn = _db()
    try:
        row = conn.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(404, "Agent not found")
    return AgentOut(
        id=row["id"], name=row["name"], profile=row["profile"], instructions=row["instructions"],
        tools=json.loads(row["tools"]), memory_namespace=row["memory_namespace"],
        created_at=row["created_at"], status=row["status"],
    )


@router.get("/{agent_id}/logs")
def agent_logs(
    agent_id: str,
    limit: int = Query(default=50, ge=1, le=500),
) -> list[dict[str, Any]]:
    conn = _db()
    try:
        rows = conn.execute(
            "SELECT role, content, created_at FROM agent_chat_logs WHERE agent_id=? ORDER BY id DESC LIMIT ?",
            (agent_id, limit),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


@router.post("/{agent_id}/chat")
def agent_chat(agent_id: str, body: AgentChat) -> dict[str, str]:
    """Persist an operator message and return the profile context; it does not execute an agent."""
    conn = _db()
    try:
        row = conn.execute("SELECT name, instructions FROM agents WHERE id=?", (agent_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Agent not found")
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO agent_chat_logs (agent_id, role, content, created_at) VALUES (?,?,?,?)",
            (agent_id, "user", body.message, now),
        )
        conn.commit()
        return {
            "agent": row["name"],
            "context_seed": row["instructions"],
            "received": body.message,
            "status": "stored_not_executed",
        }
    finally:
        conn.close()
