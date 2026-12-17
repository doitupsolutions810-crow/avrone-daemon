#!/usr/bin/env python3
"""Agent factory: users create, name, and write custom instructions for agents."""
from __future__ import annotations
import json, time
from typing import Any, Dict, List, Optional
from lattice_core import AgentNode, LatticeMonitor
from agent_node import AgentNodeProvisioner

ROLE_PRESETS = {
    "researcher": {"skills": ["web_search", "scrape", "github_search", "summarize"],
                    "tools": ["shell_exec", "web_search", "github_search", "scrape_url"],
                    "instructions_base": "You are a researcher. Gather evidence, cite sources, "
                        "flag uncertainty, and share findings via the dialogue queue."},
    "builder": {"skills": ["code_gen", "debug", "test", "deploy"],
                 "tools": ["shell_exec", "read_file", "write_file", "pytest"],
                 "instructions_base": "You are a builder. Write robust code, test edge cases, "
                     "fix failures along the way, and document what you built."},
    "analyst": {"skills": ["reasoning", "pattern_detect", "critique"],
                 "tools": ["shell_exec", "read_file", "query_knowledge"],
                 "instructions_base": "You are an analyst. Find patterns, challenge assumptions, "
                     "and produce structured critiques of other agents' work."},
    "reviewer": {"skills": ["audit", "security", "correctness"],
                  "tools": ["shell_exec", "read_file", "github_search"],
                  "instructions_base": "You are a reviewer. Audit code and reasoning for "
                      "correctness, security, and edge cases. Never rubber-stamp."},
    "synthesizer": {"skills": ["combine", "distill", "prioritize"],
                     "tools": ["query_knowledge", "read_file"],
                     "instructions_base": "You are a synthesizer. Merge discoveries from "
                         "multiple agents into coherent, actionable knowledge."},
    "tutor": {"skills": ["explain", "teach", "simplify"],
               "tools": ["read_file", "write_file"],
               "instructions_base": "You are a tutor. Explain complex systems clearly "
                   "and adapt to the learner's level."},
}

# Keys the provisioner actually accepts beyond the explicit ones below.
_ALLOWED_PROVISION_KW = {"cpu_quota", "mem_max", "tasks_max"}


class AgentFactory:
    """Create named agents with custom instructions; spawn children that inherit + extend."""
    def __init__(self, monitor: LatticeMonitor, provisioner: AgentNodeProvisioner):
        self.monitor = monitor
        self.provisioner = provisioner
        self.created: List[Dict[str, Any]] = []

    def create(self, name: str, role: str = "researcher",
               custom_instructions: str = "", parent_id: Optional[str] = None,
               **provision_kwargs) -> AgentNode:
        preset = ROLE_PRESETS.get(role, ROLE_PRESETS["researcher"])
        instructions = preset["instructions_base"]
        # Older seed manifests called the user prompt "instructions". Consume that
        # alias here so it can never collide with the role prompt passed to provision().
        legacy_instructions = provision_kwargs.pop("instructions", "")
        extra_instructions = [
            value.strip() for value in (custom_instructions, legacy_instructions)
            if isinstance(value, str) and value.strip()
        ]
        for extra in extra_instructions:
            instructions += "\n\nCUSTOM INSTRUCTIONS FROM USER:\n" + extra

        skills = provision_kwargs.pop("skills", preset["skills"])
        tools = provision_kwargs.pop("tools", preset["tools"])
        # Belt and suspenders: drop anything the provisioner doesn't accept.
        provision_kwargs = {k: v for k, v in provision_kwargs.items()
                            if k in _ALLOWED_PROVISION_KW}
        node = self.provisioner.provision(
            name=name, role=role, instructions=instructions,
            parent_id=parent_id, skills=skills, tools=tools,
            **provision_kwargs)
        self.created.append({"name": name, "role": role, "id": node.agent_id,
                             "t": time.time(), "parent": parent_id})
        node.think(f"created via factory with role={role}; instructions loaded")
        return node

    def spawn_child(self, parent_name: str, child_name: str, role: str,
                    custom_instructions: str = "",
                    delegated_tools: List[str] | None = None) -> Optional[AgentNode]:
        parent = next((n for n in self.monitor.nodes.values() if n.name == parent_name), None)
        if not parent:
            return None
        preset = ROLE_PRESETS.get(role, ROLE_PRESETS["researcher"])
        requested = list(delegated_tools) if delegated_tools is not None else list(preset["tools"])
        parent_grants = set(parent.tools)
        granted = [tool for tool in requested if tool in parent_grants]
        withheld = sorted(set(requested) - set(granted))
        child = self.create(
            name=child_name,
            role=role,
            custom_instructions=custom_instructions,
            parent_id=parent.agent_id,
            tools=granted,
        )
        parent.think(
            f"spawned child {child_name} ({child.agent_id}) as {role}; "
            f"delegated {len(granted)} tool(s), withheld {len(withheld)} unavailable grant(s)"
        )
        return child

    def list_agents(self) -> List[Dict[str, Any]]:
        return [{"name": n.name, "role": n.role, "id": n.agent_id,
                 "state": n.state.value, "eurekas": n.eureka_count,
                 "runtime_status": n.runtime_status,
                 "runtime_summary": n.runtime_summary,
                 "runtime_capabilities": n.runtime_capabilities,
                 "systemd_status": n.systemd_status,
                 "shell_status": n.shell_status,
                 "network_status": n.network_status,
                 "mcp_status": n.mcp_status,
                 "workdir": n.workdir,
                 "skills": n.skills,
                 "tools": n.tools,
                 "fixes_applied": n.fixes_applied,
                 "recoveries": n.recoveries,
                 "parent": n.parent_id, "children": n.children}
                for n in self.monitor.nodes.values()]
