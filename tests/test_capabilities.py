"""Capability mitigation registry contract tests."""
from types import SimpleNamespace

from avrone.capabilities import capability_snapshot


def _core(runner="docker", *, shell=True, network=False, agent_network=None, mode="live", tools=()):
    values = dict(
        runner="auto", agents_can_shell=shell, allow_network=network,
        llm_mode=mode, provider="ollama", llm_model="qwen2.5:3b",
    )
    if agent_network is not None:
        values["agent_allow_network"] = agent_network
    settings = SimpleNamespace(**values)
    return SimpleNamespace(
        settings=settings,
        runner=SimpleNamespace(kind=runner),
        tools=SimpleNamespace(list=lambda: list(tools)),
        fleet=SimpleNamespace(enabled=False),
    )


def test_default_docker_mode_configures_per_agent_home_but_requires_first_use_verification():
    report = capability_snapshot(_core("docker"), env={})
    shell = report["capabilities"]["agent_shell"]
    assert shell["status"] == "configured_unverified"
    assert shell["enabled"] is True
    assert report["capabilities"]["per_agent_container"]["status"] == "configured_unverified"
    assert "verified only when provisioned on first use" in report["capabilities"]["per_agent_container"]["summary"]


def test_explicit_legacy_shared_container_mode_is_degraded():
    report = capability_snapshot(_core("docker"), env={"AVRONE_AGENT_CONTAINER": "off"})
    shell = report["capabilities"]["agent_shell"]
    assert shell["status"] == "degraded"
    assert report["capabilities"]["per_agent_container"]["status"] == "opt_in"
    assert "process isolation is not per-agent" in shell["summary"]


def test_persistent_agent_home_enables_per_agent_runtime():
    report = capability_snapshot(_core("docker"), env={"AVRONE_AGENT_CONTAINER": "persistent"})
    assert report["capabilities"]["per_agent_container"]["status"] == "configured_unverified"
    assert report["capabilities"]["agent_shell"]["status"] == "configured_unverified"


def test_isolated_command_mode_enables_confined_shell():
    report = capability_snapshot(_core("docker"), env={"AVRONE_AGENT_DOCKER_ISOLATE": "1"})
    assert report["capabilities"]["agent_shell"]["status"] == "configured_unverified"


def test_local_runner_is_reported_as_unsafe_host_execution():
    report = capability_snapshot(_core("local"), env={})
    assert report["capabilities"]["node_sandbox"]["status"] == "unsafe_host"
    assert report["capabilities"]["agent_shell"]["status"] == "unsafe_host"



def test_unsafe_host_override_is_visible_without_reclassifying_host_as_sandbox():
    report = capability_snapshot(
        _core("local"), env={"AVRONE_AGENT_HOST_EXECUTION": "allow"}
    )
    shell = report["capabilities"]["agent_shell"]
    assert shell["status"] == "unsafe_host"
    assert shell["evidence"]["host_execution_override"] is True
    assert "unsafe AVRONE_AGENT_HOST_EXECUTION override is active" in shell["summary"]


def test_unknown_host_override_value_stays_off_in_capability_evidence():
    report = capability_snapshot(
        _core("local"), env={"AVRONE_AGENT_HOST_EXECUTION": "enabled"}
    )
    shell = report["capabilities"]["agent_shell"]
    assert shell["status"] == "unsafe_host"
    assert shell["evidence"]["host_execution_override"] is False


def test_disabled_shell_and_network_are_not_reported_as_available():
    report = capability_snapshot(_core("docker", shell=False, network=False), env={})
    assert report["capabilities"]["agent_shell"]["status"] == "disabled"
    assert report["capabilities"]["network_access"]["status"] == "disabled"
    assert report["capabilities"]["web_search"]["status"] == "blocked"


def test_systemd_and_per_agent_egress_are_explicitly_unsupported():
    report = capability_snapshot(_core("docker"), env={})
    assert report["capabilities"]["systemd_per_agent"]["status"] == "unsupported"
    assert report["capabilities"]["per_agent_network_egress"]["status"] == "unsupported"


def test_mcp_and_agent_dialogue_are_detected_from_registered_tools():
    tools = [
        {"name": "mcp__research__search", "source": "mcp:research"},
        {"name": "agent_message", "source": "builtin"},
        {"name": "agent_peers", "source": "builtin"},
    ]
    report = capability_snapshot(_core("docker", tools=tools), env={})
    assert report["capabilities"]["mcp"]["status"] == "registered_unverified"
    assert report["capabilities"]["mcp"]["evidence"]["registered_tools"] == 1
    assert report["capabilities"]["agent_dialogue"]["status"] == "available"


def test_mock_provider_is_not_misreported_as_a_live_connection():
    report = capability_snapshot(_core("docker", mode="mock"), env={})
    assert report["capabilities"]["model_provider"]["status"] == "mock"
    assert "no live model connection" in report["capabilities"]["model_provider"]["summary"]


def test_snapshot_has_explicit_mitigation_and_success_criteria():
    report = capability_snapshot(_core("docker"), env={})
    assert report["mitigation_method"] == ["detect", "classify", "route", "verify", "checkpoint"]
    for capability in report["capabilities"].values():
        assert capability["mitigation"]
        assert capability["success_criteria"]


def test_new_runtime_keeps_research_network_without_direct_shell_egress():
    report = capability_snapshot(
        _core("docker", network=True, agent_network=False,
              tools=[{"name": "web_search", "source": "builtin"}]),
        env={},
    )
    caps = report["capabilities"]
    assert caps["network_access"]["status"] == "shared_policy"
    assert caps["web_search"]["status"] == "available_unverified"
    assert caps["agent_container_network"]["status"] == "disabled"
    assert caps["agent_container_network"]["enabled"] is False
    assert "server-side search" in caps["agent_container_network"]["summary"]


def test_explicit_agent_egress_is_reported_as_shared_not_allowlisted():
    report = capability_snapshot(_core("docker", network=True, agent_network=True), env={})
    caps = report["capabilities"]
    assert caps["agent_container_network"]["status"] == "shared_policy"
    assert caps["agent_container_network"]["enabled"] is True
    assert "not enforced per agent" in caps["agent_container_network"]["summary"]
    assert caps["per_agent_network_egress"]["status"] == "unsupported"


def test_older_runtime_reports_shared_network_policy_without_claiming_separation():
    report = capability_snapshot(_core("docker", network=True), env={})
    entry = report["capabilities"]["agent_container_network"]
    assert entry["status"] == "shared_policy"
    assert entry["evidence"]["separate_setting"] is False
