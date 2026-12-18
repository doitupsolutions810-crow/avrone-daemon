"""Read-only runtime capability and mitigation registry.

The registry describes what this node can actually provide, what is merely configured,
and which limitations require an adapter. It never probes external services or exposes
credential values. Consumers must not treat "configured" as "healthy".
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Mapping

from .config import parse_bool, switch_word


def _entry(status: str, enabled: bool, summary: str, mitigation: str,
           success_criteria: str, evidence: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "status": status,
        "enabled": bool(enabled),
        "summary": summary,
        "mitigation": mitigation,
        "success_criteria": success_criteria,
        "evidence": evidence or {},
    }


def capability_snapshot(core: Any, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Return a secret-free, non-probing description of the live node's capabilities."""
    env = os.environ if env is None else env
    settings = getattr(core, "settings", None)
    runner_obj = getattr(core, "runner", None)
    runner_kind = str(getattr(runner_obj, "kind", "unknown") or "unknown").lower()
    runner_requested = str(getattr(settings, "runner", env.get("AVRONE_RUNNER", "auto")) or "auto")
    shell_enabled = bool(getattr(settings, "agents_can_shell", False))
    network_enabled = bool(getattr(settings, "allow_network", False))
    # Newer nodes separate server-side research from direct agent-container egress.
    # Older nodes inherit the old shared network policy; report that honestly.
    agent_network_separate = hasattr(settings, "agent_allow_network")
    agent_network_enabled = bool(getattr(settings, "agent_allow_network", network_enabled))
    agent_fs = parse_bool(env.get("AVRONE_AGENT_FS"), True)
    docker_isolate = parse_bool(env.get("AVRONE_AGENT_DOCKER_ISOLATE"), False)
    agent_container = switch_word(env.get("AVRONE_AGENT_CONTAINER"), "persistent") == "persistent"
    per_agent_isolation = runner_kind == "docker" and (docker_isolate or agent_container)
    host_execution_override = switch_word(env.get("AVRONE_AGENT_HOST_EXECUTION"), "deny") == "allow"

    try:
        tools = core.tools.list()
    except Exception:  # read-only status must remain available during partial bootstrap
        tools = []
    tools = [item for item in tools if isinstance(item, dict)]
    tool_names = {str(item.get("name") or "") for item in tools}
    mcp_tools = sum(1 for item in tools if str(item.get("source") or "").startswith("mcp:"))
    fleet = getattr(core, "fleet", None)
    fleet_enabled = bool(getattr(fleet, "enabled", False))

    if not shell_enabled:
        shell_status, shell_summary = "disabled", "Agent shell execution is disabled by node policy."
    elif runner_kind != "docker":
        shell_status, shell_summary = "unsafe_host", (
            "The active runner executes on the host; a per-agent working directory is not an isolation boundary. "
            + ("The explicit unsafe AVRONE_AGENT_HOST_EXECUTION override is active."
               if host_execution_override else "Agent host execution remains blocked unless an operator explicitly enables the unsafe override.")
        )
    elif per_agent_isolation:
        shell_status, shell_summary = "configured_unverified", (
            "A per-agent Docker mode is configured. Dedicated homes are provisioned on first use; this read-only snapshot does not verify each agent container."
        )
    else:
        shell_status, shell_summary = "degraded", (
            "Docker is active, but agents share the node's long-lived execution container; filesystems are separated, process isolation is not per-agent."
        )

    if runner_kind == "docker":
        sandbox_status = "ready"
        sandbox_summary = "Docker execution is active for the AVRONE node."
    elif runner_kind == "local":
        sandbox_status = "unsafe_host"
        sandbox_summary = "LocalRunner executes with the daemon's host OS identity."
    else:
        sandbox_status = "unverified"
        sandbox_summary = "The active execution boundary is not recognized."

    if not network_enabled:
        network_status = "disabled"
        network_summary = "Server-side search and fetch tools are blocked by the node network policy."
    else:
        network_status = "shared_policy"
        network_summary = "Server-side search/fetch tools have node-level network access; direct agent-container egress is reported separately."

    if not agent_network_enabled:
        agent_network_status = "disabled"
        if agent_network_separate:
            agent_network_summary = "Direct shell/container egress is disabled; agents can still use server-side search, fetch and approved MCP tools."
        else:
            agent_network_summary = "This runtime has no separate agent-egress switch; direct egress inherits the current node-wide network policy."
    else:
        agent_network_status = "shared_policy"
        if agent_network_separate:
            agent_network_summary = "Direct agent-container egress is enabled for the node; destination allowlists are not enforced per agent."
        else:
            agent_network_summary = "Direct agent-container egress inherits the node-wide network setting; destination allowlists are not enforced per agent."

    model_mode = str(getattr(settings, "llm_mode", "unknown"))
    provider = str(getattr(settings, "provider", "unknown"))
    model = str(getattr(settings, "llm_model", ""))
    if model_mode == "mock":
        model_status = "mock"
        model_summary = "Model calls use the mock backend; no live model connection is implied."
    else:
        model_status = "configured_unverified"
        model_summary = "A live provider is configured; this snapshot does not perform a connectivity probe."

    if mcp_tools:
        mcp_status = "registered_unverified"
        mcp_summary = f"{mcp_tools} remote MCP tool(s) are registered; live server health is not probed here."
    else:
        mcp_status = "unconfigured"
        mcp_summary = "No remote MCP tools are currently registered."

    if "web_search" in tool_names and network_enabled:
        search_status = "available_unverified"
        search_summary = "The web-search tool is registered; this snapshot does not perform a search."
    elif not network_enabled:
        search_status = "blocked"
        search_summary = "Search is blocked by the node-wide network policy."
    else:
        search_status = "unavailable"
        search_summary = "The web-search tool is not registered."

    capabilities = {
        "agent_shell": _entry(
            shell_status, shell_enabled,
            shell_summary,
            "Use Docker-backed per-agent homes or isolated command containers. If only LocalRunner is active, explicitly disable agent shell until an isolated runner is available.",
            "Each agent command runs in a verified restricted sandbox; an unsafe host fallback is never selected.",
            {"runner": runner_kind, "runner_requested": runner_requested,
             "agent_filesystem": agent_fs, "persistent_agent_container": agent_container,
             "docker_command_isolation": docker_isolate,
             "host_execution_override": host_execution_override},
        ),
        "node_sandbox": _entry(
            sandbox_status, runner_kind == "docker", sandbox_summary,
            "Install and verify the Docker daemon. In auto mode, fail closed rather than falling back to LocalRunner.",
            "The effective runner is Docker and its startup/health check succeeds.",
            {"runner": runner_kind, "runner_requested": runner_requested},
        ),
        "per_agent_filesystem": _entry(
            "configured_unverified" if agent_fs else "disabled", agent_fs,
            "Per-agent filesystem homes are configured; an individual home is created and checked when an agent first uses it."
            if agent_fs else "Per-agent filesystem homes are disabled.",
            "Enable AVRONE_AGENT_FS and retain quota enforcement; do not treat filesystem separation as process isolation.",
            "Each agent has a confined workspace and path/quota tests pass.",
            {"enabled": agent_fs},
        ),
        "per_agent_container": _entry(
            "configured_unverified" if per_agent_isolation else ("unavailable" if runner_kind != "docker" else "opt_in"),
            per_agent_isolation,
            "Per-agent Docker isolation is configured; the dedicated home or isolated command container is verified only when provisioned on first use."
            if per_agent_isolation else (
                "Docker is active, but dedicated per-agent containers are not enabled."
                if runner_kind == "docker" else "Per-agent Docker containers require an active Docker runner."
            ),
            "The persistent per-agent mode is the default; set AVRONE_AGENT_CONTAINER=off only for an explicitly approved legacy shared-container deployment. Verify resource limits and first-use container cleanup.",
            "Each agent's execution mounts only its own home, uses enforced CPU/memory/PID quotas, and cannot access sibling homes.",
            {"persistent_mode": agent_container, "isolated_commands": docker_isolate},
        ),
        "systemd_per_agent": _entry(
            "unsupported", False,
            "The current per-agent Docker home does not boot systemd; it runs a bounded agent-home process.",
            "Use a systemd-capable VM/container adapter only where a workload truly requires services; otherwise use the existing supervised process lifecycle.",
            "A dedicated service manager is available inside the agent runtime and lifecycle/restart tests pass.",
        ),
        "per_agent_network_egress": _entry(
            "unsupported", False,
            "Network access is currently controlled at node/container scope, not by a per-agent destination allowlist.",
            "Keep network disabled by default for agents that do not need it; for research agents, use an egress proxy/firewall adapter with per-agent policy and DNS/IP rebinding defenses.",
            "A network policy test proves allowlisted destinations succeed and all other destinations fail for each agent.",
            {"node_network_enabled": network_enabled},
        ),
        "network_access": _entry(
            network_status, network_enabled, network_summary,
            "Prefer disabled networking. When needed, route through a monitored egress proxy and preserve the per-agent identity.",
            "A controlled connectivity test confirms the configured destinations and denies unapproved egress.",
        ),        "agent_container_network": _entry(
            agent_network_status, agent_network_enabled, agent_network_summary,
            "Keep AVRONE_AGENT_ALLOW_NETWORK=false and use server-side search/fetch/MCP tools. If direct egress is required, use a policy-enforcing proxy with per-agent identity rather than enabling broad Docker networking.",
            "A per-agent network-policy test proves only approved destinations are reachable, while unapproved destinations, DNS rebinding, private addresses and metadata endpoints are denied.",
            {"separate_setting": agent_network_separate, "server_network_enabled": network_enabled,
             "agent_network_enabled": agent_network_enabled},
        ),
        "model_provider": _entry(
            model_status, model_mode != "mock", model_summary,
            "Select a configured provider/model adapter; use mock mode for offline testing and never label mock output as live research.",
            "A bounded, authenticated model health probe succeeds and records provider/model without exposing credentials.",
            {"mode": model_mode, "provider": provider, "model": model},
        ),
        "web_search": _entry(
            search_status, search_status == "available_unverified", search_summary,
            "Configure a search provider or use a permitted fetch/scrape adapter; preserve source URLs and retrieval timestamps.",
            "A real query returns attributable sources and passes network-failure, hostile-content and timeout tests.",
        ),
        "mcp": _entry(
            mcp_status, mcp_tools > 0, mcp_summary,
            "Register only allowlisted MCP servers, scope tools per agent, validate schemas and cap response sizes/timeouts.",
            "MCP self-test succeeds; tool permissions, server health, timeout and secret-redaction tests pass.",
            {"registered_tools": mcp_tools},
        ),
        "github_research": _entry(
            "adapter_required", False,
            "GitHub research is provided by an external connector/adapter, not inferred from this daemon's tool list.",
            "Configure a read-only GitHub token or connected connector; keep pushes, merges and repository writes approval-gated.",
            "Read-only repository, commit, PR and workflow queries return current, source-linked evidence.",
        ),
        "fleet": _entry(
            "configured_unverified" if fleet_enabled else "unconfigured",
            fleet_enabled,
            "Fleet coordination is configured; peer health is not probed by this read-only snapshot."
            if fleet_enabled else "Fleet coordination is not configured on this node.",
            "Configure signed fleet identity, peer allowlists and authenticated health checks before delegating across nodes.",
            "A signed peer handshake and bounded cross-node task round-trip succeed.",
        ),
        "agent_dialogue": _entry(
            "available" if {"agent_message", "agent_peers"}.issubset(tool_names) else "pending",
            {"agent_message", "agent_peers"}.issubset(tool_names),
            "Typed same-run peer dialogue tools are registered." if {"agent_message", "agent_peers"}.issubset(tool_names)
            else "Typed same-run dialogue is not registered in this runtime revision.",
            "Enable the typed same-run inbox and event API; retain run-bound recipients, bounded queues and delivery-state events.",
            "Agents can discover same-run peers, exchange typed messages and replay queued/received/dropped events without exposing private reasoning.",
            {"peer_discovery_tool": "agent_peers" in tool_names, "message_tool": "agent_message" in tool_names},
        ),
    }
    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mitigation_method": ["detect", "classify", "route", "verify", "checkpoint"],
        "runner": {"requested": runner_requested, "active": runner_kind},
        "capabilities": capabilities,
        "summary": {
            "ready": sum(1 for item in capabilities.values() if item["status"] in {"ready", "available"}),
            "degraded": sum(1 for item in capabilities.values() if item["status"] in {"degraded", "shared_policy", "configured_unverified", "registered_unverified", "available_unverified", "opt_in", "pending"}),
            "blocked_or_unsupported": sum(1 for item in capabilities.values() if item["status"] in {"blocked", "unsafe_host", "unsupported", "unavailable", "unconfigured"}),
            "registered_tools": len(tool_names),
            "registered_mcp_tools": mcp_tools,
        },
    }
