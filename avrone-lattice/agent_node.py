#!/usr/bin/env python3
"""Agent profile provisioner.

This module creates private per-agent workspaces and declarative runtime metadata.
It does not enable host systemd units, start host processes, or create a fake MCP endpoint.
"""
from __future__ import annotations

import json
import os
import re
import textwrap
import uuid
from pathlib import Path
from typing import Dict, List, Optional

from lattice_core import AgentNode, LatticeMonitor

BASE = Path("/tmp/avrone-lattice/agents")


class AgentNodeProvisioner:
    """Create a named agent node and private workspace without host-side execution."""

    def __init__(self, monitor: LatticeMonitor, base: Path = BASE):
        self.monitor = monitor
        self.base = Path(base).expanduser().resolve()
        self.base.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.base, 0o700)
        self._workdirs_by_name: Dict[str, Path] = {}
        self._tools_by_name: Dict[str, List[str]] = {}

    @staticmethod
    def _write_private(path: Path, content: str, executable: bool = False) -> None:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(path), flags, 0o700 if executable else 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(path, 0o700 if executable else 0o600)
        except Exception:
            try:
                os.unlink(path)
            except OSError:
                pass
            raise

    def provision(
        self,
        name: str,
        role: str,
        *,
        instructions: str,
        parent_id: Optional[str] = None,
        cpu_quota: str = "50%",
        mem_max: str = "512M",
        tasks_max: int = 64,
        skills: List[str] | None = None,
        tools: List[str] | None = None,
    ) -> AgentNode:
        clean_name = name.strip() if isinstance(name, str) else ""
        clean_role = role.strip() if isinstance(role, str) else ""
        if not clean_name or len(clean_name) > 64 or any(ch in clean_name for ch in "\r\n\x00"):
            raise ValueError("Agent name must be 1-64 printable characters on one line.")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", clean_role):
            raise ValueError("Agent role must contain only letters, numbers, underscores or hyphens.")
        if clean_name in self._workdirs_by_name:
            raise ValueError(f"Agent name {clean_name!r} is already registered in this lattice.")
        if not isinstance(instructions, str) or len(instructions) > 4000:
            raise ValueError("Agent instructions must be a string of at most 4000 characters.")

        safe_tools = list(dict.fromkeys(
            item.strip() for item in (tools or [])
            if isinstance(item, str) and item.strip() and len(item.strip()) <= 80
        ))
        safe_skills = list(dict.fromkeys(
            item.strip() for item in (skills or [])
            if isinstance(item, str) and item.strip() and len(item.strip()) <= 80
        ))
        agent_id = uuid.uuid4().hex[:10]
        workdir = self.base / agent_id
        workdir.mkdir(mode=0o700)
        os.chmod(workdir, 0o700)
        profile = {
            "agent_id": agent_id,
            "name": clean_name,
            "role": clean_role,
            "instructions": instructions,
            "skills": safe_skills,
            "tools": safe_tools,
            "parent_id": parent_id,
            "requested_resources": {
                "cpu_quota": str(cpu_quota)[:16],
                "memory_max": str(mem_max)[:16],
                "tasks_max": max(1, min(int(tasks_max), 128)),
            },
            "execution_status": "adapter_required",
            "systemd_status": "unsupported_in_current_runtime",
            "shell_status": "docker_sandbox_required",
            "network_status": "disabled_by_default",
            "mcp_status": "not_started",
        }
        self._write_private(workdir / "agent-profile.json", json.dumps(profile, indent=2) + "\n")
        self._write_private(workdir / "run_agent.py", self._agent_runner_src())
        self._write_private(workdir / "mcp_server.py", self._mcp_src())
        self._write_private(workdir / "terminal_mgr.py", self._terminal_src())

        node = AgentNode(
            agent_id=agent_id,
            name=clean_name,
            role=clean_role,
            instructions=instructions,
            parent_id=parent_id,
            skills=safe_skills,
            tools=safe_tools,
            workdir=str(workdir),
            runtime_status="profile_only",
            runtime_summary=(
                "Private profile and workspace created. No independent process is running; "
                "shell requires a verified Docker adapter, and per-agent systemd/MCP remain unsupported."
            ),
            runtime_capabilities={
                "workspace": "ready",
                "shell": "docker_adapter_required",
                "systemd": "adapter_required",
                "network": "disabled",
                "mcp": "not_started",
            },
            systemd_status="adapter_required",
            shell_status="docker_adapter_required",
            network_status="disabled",
            mcp_status="not_started",
            systemd_unit="",
            cgroup_path="",
            env_vars={"AGENT_ID": agent_id, "AGENT_NAME": clean_name, "AGENT_ROLE": clean_role},
            mcp_endpoint="",
            terminal_session="",
        )
        if parent_id and parent_id in self.monitor.nodes:
            self.monitor.nodes[parent_id].children.append(agent_id)
        self.monitor.register(node)
        self._workdirs_by_name[clean_name] = workdir
        self._tools_by_name[clean_name] = list(safe_tools)
        node.think(
            "profile and private workspace registered; no host service or process started; "
            "restricted runtime adapter remains a verification gate"
        )
        return node

    def workdir_for_agent(self, name: str) -> Path | None:
        return self._workdirs_by_name.get(name)

    def tools_for_agent(self, name: str) -> List[str]:
        """Return the exact tool grants recorded for this agent."""
        return list(self._tools_by_name.get(name, []))

    @staticmethod
    def _agent_runner_src() -> str:
        return textwrap.dedent(
            '''\
            #!/usr/bin/env python3
            """Safe placeholder. Actual agent execution requires the restricted runtime adapter."""
            import json
            print(json.dumps({
                "status": "blocked",
                "reason": "No isolated agent worker adapter is connected.",
            }))
            raise SystemExit(2)
            '''
        )

    @staticmethod
    def _mcp_src() -> str:
        return textwrap.dedent(
            '''\
            #!/usr/bin/env python3
            """MCP placeholder. It advertises no tools until a real scoped server is attached."""
            import json
            import sys

            def handle(request):
                if isinstance(request, dict) and request.get("tool") == "list_tools":
                    return {"tools": [], "status": "adapter_required"}
                return {"error": "No per-agent MCP server is connected.", "status": "adapter_required"}

            if __name__ == "__main__":
                for line in sys.stdin:
                    try:
                        print(json.dumps(handle(json.loads(line))))
                    except Exception:
                        print(json.dumps({"error": "Invalid MCP request."}))
            '''
        )

    @staticmethod
    def _terminal_src() -> str:
        return textwrap.dedent(
            '''\
            #!/usr/bin/env python3
            """Fail-closed terminal adapter; never launches a host shell."""
            class TerminalManager:
                def __init__(self, executor=None, workdir=None):
                    self.executor = executor
                    self.workdir = workdir

                def run(self, command, timeout=30):
                    if self.executor is None or self.workdir is None:
                        return {
                            "status": "blocked",
                            "reason": "No verified per-agent sandbox executor is connected.",
                        }
                    return self.executor.execute(
                        command, workdir=self.workdir, timeout=timeout
                    )
            '''
        )
