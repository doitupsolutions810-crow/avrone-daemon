"""Enforce the execution boundary for commands initiated by agents.

LocalRunner is host execution, not a sandbox. Agent tools may use it only when the
operator explicitly opts in with AVRONE_AGENT_HOST_EXECUTION=allow. Docker-backed
agent commands require a confined agent home and either persistent per-agent
containers or per-command isolated containers.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping

from . import agentcontainer, agentfs
from .config import switch_word


def host_execution_override(env: Mapping[str, str] | None = None) -> bool:
    """True only for the explicit, intentionally unsafe host-execution opt-in."""
    source = os.environ if env is None else env
    return switch_word(source.get("AVRONE_AGENT_HOST_EXECUTION"), "deny") == "allow"


def agent_execution_block_reason(ctx: Any) -> str | None:
    """Return a user-facing refusal unless this agent has a verified isolation route.

    Configuration alone is not enough: a Docker runner must have a valid per-agent
    workspace and an execution mode that actually mounts only that agent's home.
    The runner provisions the persistent container lazily on the first command.
    """
    core = getattr(ctx, "core", None)
    runner = getattr(core, "runner", None)
    settings = getattr(core, "settings", None)
    kind = str(getattr(runner, "kind", "unknown") or "unknown").lower()

    if kind == "local":
        if host_execution_override():
            return None
        return (
            "ERROR: agent execution is blocked because LocalRunner executes with the daemon's "
            "host OS identity. Start AVRONE with Docker-backed per-agent homes, or explicitly "
            "set AVRONE_AGENT_HOST_EXECUTION=allow only in a deliberately isolated development environment."
        )
    if kind != "docker":
        return (
            f"ERROR: agent execution is blocked because the active runner {kind!r} has no verified "
            "per-agent isolation adapter."
        )
    agent_dir = getattr(ctx, "agent_dir", None)
    workspace = getattr(runner, "workspace", None) or getattr(settings, "workspace", None)
    if not isinstance(workspace, (str, Path)) or not isinstance(agent_dir, (str, Path)):
        return (
            "ERROR: agent execution is blocked because this agent has no confined private workspace. "
            "Enable AVRONE_AGENT_FS and retry after the agent workspace is provisioned."
        )
    if not agentfs.is_agent_dir(Path(workspace), Path(agent_dir)):
        return (
            "ERROR: agent execution is blocked because its workspace is not a verified "
            "workspace/agents/<id> directory."
        )
    if not (agentcontainer.container_mode() == "persistent" or agentfs.docker_isolate()):
        return (
            "ERROR: agent execution is blocked because Docker is using the shared node container. "
            "Enable the default AVRONE_AGENT_CONTAINER=persistent mode or AVRONE_AGENT_DOCKER_ISOLATE=1."
        )
    userns_mode = str(getattr(runner, "userns_mode", "unknown") or "unknown").strip().lower()
    if userns_mode not in {"rootful", "rootless"}:
        return (
            "ERROR: agent execution is blocked because Docker user-namespace mode is not verified; "
            "private bind mounts cannot be assigned a safe container identity."
        )
    return None
    return (
