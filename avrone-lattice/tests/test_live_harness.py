#!/usr/bin/env python3
"""Security and edge-case tests for the AVRONE lattice harness."""
import asyncio
import json
import os
import re
import subprocess
import sys
import stat
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from shell_gateway import (
    DockerCommandExecutor,
    SandboxResult,
    ShellGateway,
)
from research_tools import ResearchTools
from lattice_core import LatticeMonitor, AgentNode, NodeState
from session_runner import EDGE_CASES, SessionRunner
from agent_factory import AgentFactory
from agent_node import AgentNodeProvisioner


class FakeSandboxExecutor:
    """In-memory sandbox double. It never launches host processes or opens the network."""

    def __init__(self, install_success=False):
        self.calls = []
        self.install_success = install_success

    def execute(self, command, workdir, timeout=60):
        self.calls.append((command, Path(workdir), timeout))
        # Match the remediation command first: it contains the same module name
        # as the failing import and must not be mistaken for another import attempt.
        if command.startswith("pip3 install "):
            if self.install_success:
                return SandboxResult(0, "package installed in sandbox\n", "")
            return SandboxResult(1, "", "network disabled in fake sandbox")
        if "not_a_real_module_xyz" in command:
            return SandboxResult(
                1, "", "ModuleNotFoundError: No module named 'not_a_real_module_xyz'"
            )
        if "print(42)" in command:
            return SandboxResult(0, "42\n", "")
        return SandboxResult(0, "sandbox-ok\n", "")


def test_shell_gateway_blocks_denylist_before_adapter():
    sg = ShellGateway(workdir=Path("/tmp/avrone-lattice-test"))
    e = sg.execute("test", "rm -rf /")
    assert not e.allowed and "denylist" in e.stderr.lower()


def test_shell_gateway_fails_closed_without_executor(tmp_path):
    workdir = tmp_path / "agent-a"
    workdir.mkdir()
    sg = ShellGateway(workdir=workdir, permission_resolver=lambda _agent: ["shell_exec"])
    e = sg.execute("test", "python3 -c 'print(42)'")
    assert not e.allowed
    assert "no restricted sandbox executor" in e.stderr
    assert e.exit_code is None


def test_shell_gateway_routes_python_through_injected_sandbox(tmp_path):
    workdir = tmp_path / "agent-a"
    workdir.mkdir()
    executor = FakeSandboxExecutor()
    sg = ShellGateway(
        workdir=workdir,
        executor=executor,
        permission_resolver=lambda _agent: ["shell_exec"],
    )
    e = sg.execute("test", "python3 -c 'print(42)'")
    assert e.allowed and e.exit_code == 0 and "42" in e.stdout
    assert len(executor.calls) == 1
    assert executor.calls[0][1] == workdir


def test_shell_gateway_auto_fix_uses_same_sandbox_adapter_and_requires_success(tmp_path):
    workdir = tmp_path / "agent-a"
    workdir.mkdir()
    executor = FakeSandboxExecutor(install_success=True)
    sg = ShellGateway(
        workdir=workdir,
        executor=executor,
        permission_resolver=lambda _agent: ["shell_exec"],
    )
    e = sg.execute("test", "python3 -c 'import not_a_real_module_xyz'", timeout=30)
    assert e.allowed and e.exit_code == 0
    assert e.fix_attempted == "pip3 install not_a_real_module_xyz"
    assert e.auto_fixed and e.fix_applied == e.fix_attempted
    assert all(call[1] == workdir for call in executor.calls)


def test_shell_gateway_failed_auto_fix_is_not_counted_as_applied(tmp_path):
    workdir = tmp_path / "agent-a"
    workdir.mkdir()
    executor = FakeSandboxExecutor(install_success=False)
    sg = ShellGateway(
        workdir=workdir,
        executor=executor,
        permission_resolver=lambda _agent: ["shell_exec"],
    )
    e = sg.execute("test", "python3 -c 'import not_a_real_module_xyz'", timeout=30)
    assert e.allowed and e.exit_code == 1
    assert e.fix_attempted == "pip3 install not_a_real_module_xyz"
    assert e.auto_fixed is False
    assert e.fix_applied == ""
    assert "AUTO-FIX FAILED" in e.stderr


def test_shell_allowlist_whitespace_patterns_are_real_regexes():
    assert any(re.search(pattern, "python3 -c 'print(42)'") for pattern in sg_allowlist())
    assert any(re.search(pattern, "git status") for pattern in sg_allowlist())


def sg_allowlist():
    from shell_gateway import DEFAULT_ALLOWLIST
    return DEFAULT_ALLOWLIST


def test_docker_executor_fails_closed_without_docker(monkeypatch, tmp_path):
    monkeypatch.setattr("shell_gateway.shutil.which", lambda _name: None)
    base = tmp_path / "agents"
    base.mkdir(mode=0o700)
    agent_home = base / "agent-a"
    agent_home.mkdir(mode=0o700)
    executor = DockerCommandExecutor(base_dir=base)
    result = executor.execute("python3 -V", workdir=agent_home)
    assert not result.allowed and "Docker CLI is not installed" in result.stderr


def test_docker_executor_hardens_container_and_mounts_one_agent_home(monkeypatch, tmp_path):
    import shell_gateway

    base = tmp_path / "agents"
    base.mkdir(mode=0o700)
    agent_home = base / "agent-a"
    agent_home.mkdir(mode=0o700)
    monkeypatch.setattr(shell_gateway.shutil, "which", lambda _name: "/usr/bin/docker")
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        if argv[1:3] == ["info", "--format"]:
            return subprocess.CompletedProcess(argv, 0, "27.0.1\n", "")
        if argv[1:3] == ["image", "inspect"]:
            return subprocess.CompletedProcess(argv, 0, "sha256:local\n", "")
        return subprocess.CompletedProcess(argv, 0, "sandbox-ok\n", "")

    monkeypatch.setattr(shell_gateway.subprocess, "run", fake_run)
    result = DockerCommandExecutor(base_dir=base).execute("python3 -V", workdir=agent_home, timeout=5)
    assert result.allowed and result.exit_code == 0
    argv = calls[-1][0]
    assert argv[1:3] == ["run", "--rm"]
    assert argv[argv.index("--network") + 1] == "none"
    assert argv[argv.index("--pids-limit") + 1] == "64"
    assert "--cap-drop" in argv and "ALL" in argv
    assert "--read-only" in argv
    assert "--security-opt" in argv and "no-new-privileges:true" in argv
    mount = argv[argv.index("--mount") + 1]
    assert f"source={agent_home.resolve()}" in mount and "target=/workspace" in mount
    assert not any("docker.sock" in item for item in argv)
    assert "--privileged" not in argv


def test_docker_executor_refuses_parent_or_sibling_mount(monkeypatch, tmp_path):
    import shell_gateway
    monkeypatch.setattr(shell_gateway.shutil, "which", lambda _name: "/usr/bin/docker")
    base = tmp_path / "agents"
    base.mkdir()
    first = base / "agent-a"
    second = base / "agent-b"
    first.mkdir()
    second.mkdir()

    def fake_run(argv, **kwargs):
        if argv[1:3] == ["info", "--format"]:
            return subprocess.CompletedProcess(argv, 0, "27.0.1\n", "")
        if argv[1:3] == ["image", "inspect"]:
            return subprocess.CompletedProcess(argv, 0, "sha256:local\n", "")
        raise AssertionError("docker run must not be reached for an invalid workspace")

    monkeypatch.setattr(shell_gateway.subprocess, "run", fake_run)
    executor = DockerCommandExecutor(base_dir=base)
    assert not executor.execute("id", workdir=base).allowed
    nested = first / "nested"
    nested.mkdir()
    assert not executor.execute("id", workdir=nested).allowed
    # Only a direct child is accepted; the ShellGateway's resolver binds each agent
    # identity to its own home so one name cannot mount a sibling's directory.
    outsider = tmp_path / "outside"
    outsider.mkdir()
    assert not executor.execute("id", workdir=outsider).allowed


def test_agent_provisioning_is_private_and_does_not_start_host_systemd(tmp_path):
    monitor = LatticeMonitor()
    provisioner = AgentNodeProvisioner(monitor, base=tmp_path / "agents")
    node = provisioner.provision(
        "Atlas", "researcher", instructions="Collect evidence and cite sources."
    )
    workdir = Path(node.workdir)
    assert node.runtime_status == "profile_only"
    assert node.systemd_status == "adapter_required"
    assert node.systemd_unit == "" and node.cgroup_path == ""
    assert node.mcp_status == "not_started" and node.mcp_endpoint == ""
    assert not list(workdir.glob("*.service"))
    assert stat.S_IMODE(workdir.stat().st_mode) == 0o700
    profile = workdir / "agent-profile.json"
    assert stat.S_IMODE(profile.stat().st_mode) == 0o600
    assert json.loads(profile.read_text())["instructions"] == "Collect evidence and cite sources."
    assert provisioner.workdir_for_agent("Atlas") == workdir


def test_generated_terminal_manager_never_starts_a_host_shell():
    source = AgentNodeProvisioner._terminal_src()
    assert "Popen" not in source
    assert "shell=True" not in source
    assert "adapter is connected" in source or "executor is None" in source


def test_generated_profile_is_data_not_interpolated_python():
    source = AgentNodeProvisioner._agent_runner_src()
    assert "INSTRUCTIONS = " not in source
    assert "adapter" in source.lower()


def test_quick_session_smoke_is_bounded_and_never_claims_shell_when_blocked(tmp_path):
    async def _run():
        runner = SessionRunner(duration_s=2, workdir=str(tmp_path / "lattice"))
        return runner, await runner.run()
    runner, result = asyncio.run(_run())
    assert result["node_count"] >= 4
    assert result["edge_cases_injected"] >= 1
    assert result["shell_audit_entries"] >= 1
    assert "duration_s" in result
    assert result["shell_capability"]["host_fallback"] == "denied"
    assert result["runtime_summary"]["systemd_per_agent"] == "unsupported_in_current_runtime"
    assert all(node["runtime_status"] == "profile_only" for node in result["agents_created"])


def test_research_unreachable():
    rt = ResearchTools()
    result = rt.scrape_url("http://127.0.0.1:1/nope")
    assert "error" in result


def test_edge_case_catalog_nonempty():
    assert len(EDGE_CASES) >= 10
    kinds = {ec["kind"] for ec in EDGE_CASES}
    assert "shell" in kinds and "research" in kinds


def test_monitor_registers_and_snapshots():
    monitor = LatticeMonitor()
    node = AgentNode(agent_id="abc", name="T", role="tester", instructions="x")
    monitor.register(node)
    node.think("hello")
    node.eureka("found it", {"k": 1})
    snapshot = monitor.snapshot()
    assert snapshot["node_count"] == 1 and snapshot["eurekas"] == 1


def test_agent_factory_merges_legacy_instructions_and_explicit_tool_overrides():
    class RecordingProvisioner:
        def __init__(self):
            self.kwargs = None

        def provision(self, **kwargs):
            self.kwargs = kwargs
            return AgentNode(
                agent_id="factory-test", name=kwargs["name"], role=kwargs["role"],
                instructions=kwargs["instructions"], parent_id=kwargs["parent_id"],
                skills=kwargs["skills"], tools=kwargs["tools"],
            )

    monitor = LatticeMonitor()
    provisioner = RecordingProvisioner()
    factory = AgentFactory(monitor, provisioner)
    node = factory.create(
        name="Atlas-Test", role="researcher",
        instructions="Collect live sources and cite every claim.",
        custom_instructions="Use professional English and record evidence.",
        skills=["web_search", "scrape_url"], tools=["web_search", "github_search"],
    )
    assert "You are a researcher." in node.instructions
    assert "Collect live sources and cite every claim." in node.instructions
    assert "Use professional English and record evidence." in node.instructions
    assert provisioner.kwargs["skills"] == ["web_search", "scrape_url"]
    assert provisioner.kwargs["tools"] == ["web_search", "github_search"]
    assert len(factory.created) == 1


def test_shell_gateway_binds_agent_identity_to_its_own_workspace(tmp_path):
    base = tmp_path / "agents"
    base.mkdir(mode=0o700)
    atlas = base / "atlas"
    forge = base / "forge"
    atlas.mkdir(mode=0o700)
    forge.mkdir(mode=0o700)
    executor = FakeSandboxExecutor()
    sg = ShellGateway(
        workdir=base,
        executor=executor,
        workdir_resolver=lambda name: {"Atlas": atlas, "Forge": forge}.get(name),
        permission_resolver=lambda name: {"Atlas": ["shell_exec"], "Forge": []}.get(name, []),
    )
    assert sg.execute("Atlas", "python3 -c 'print(42)'").allowed
    assert executor.calls[-1][1] == atlas
    before = len(executor.calls)
    denied = sg.execute("Forge", "python3 -c 'print(42)'")
    assert not denied.allowed and "no delegated shell_exec" in denied.stderr
    assert len(executor.calls) == before
    unknown = sg.execute("Unknown", "python3 -c 'print(42)'")
    assert not unknown.allowed and "no delegated shell_exec" in unknown.stderr
    assert len(executor.calls) == before



def test_child_agent_tool_grants_cannot_exceed_parent(tmp_path):
    monitor = LatticeMonitor()
    provisioner = AgentNodeProvisioner(monitor, base=tmp_path / "agents")
    factory = AgentFactory(monitor, provisioner)
    parent = factory.create(
        name="Root", role="analyst",
        custom_instructions="Read only.",
        tools=["read_file"],
    )
    child = factory.spawn_child("Root", "Child", "builder")
    assert child is not None
    assert set(child.tools).issubset(set(parent.tools))
    assert child.tools == ["read_file"]
    assert provisioner.tools_for_agent("Child") == ["read_file"]
    assert "shell_exec" not in child.tools
    assert "write_file" not in child.tools


def test_agent_profile_persists_own_skill_and_tool_grants(tmp_path):
    monitor = LatticeMonitor()
    provisioner = AgentNodeProvisioner(monitor, base=tmp_path / "agents")
    node = provisioner.provision(
        "Scope-Test", "reviewer", instructions="Review evidence.",
        skills=["audit"], tools=["read_file", "github_search"],
    )
    profile = json.loads((Path(node.workdir) / "agent-profile.json").read_text())
    assert profile["skills"] == ["audit"]
    assert profile["tools"] == ["read_file", "github_search"]
    assert provisioner.tools_for_agent("Scope-Test") == ["read_file", "github_search"]


def test_shell_gateway_fails_closed_without_per_agent_shell_grant(tmp_path):
    workdir = tmp_path / "agent-a"
    workdir.mkdir()
    executor = FakeSandboxExecutor()
    sg = ShellGateway(
        workdir=workdir,
        executor=executor,
        permission_resolver=lambda _agent: ["read_file"],
    )
    result = sg.execute("agent-a", "python3 -c 'print(42)'")
    assert not result.allowed
    assert "no delegated shell_exec" in result.stderr
    assert executor.calls == []



def test_research_act_does_not_call_ungranted_adapters(tmp_path):
    class RecordingResearch:
        def __init__(self):
            self.calls = []

        def web_search(self, query, limit):
            self.calls.append(("web_search", query))
            return [{"url": "https://example.com", "title": "Example"}]

        def github_search(self, query, kind, per_page):
            self.calls.append(("github_search", query))
            return [{"html_url": "https://github.com/example/repo", "full_name": "example/repo"}]

        def scrape_url(self, url, max_chars):
            self.calls.append(("scrape_url", url))
            return {"url": url, "content": "excerpt"}

    async def run():
        runner = SessionRunner(duration_s=1, workdir=str(tmp_path / "lattice"))
        recorder = RecordingResearch()
        runner.research = recorder

        read_only = runner.factory.create(name="ReadOnly", role="researcher", tools=["read_file"])
        await runner._research_act_live(read_only)
        assert recorder.calls == []

        web_only = runner.factory.create(name="WebOnly", role="researcher", tools=["web_search"])
        await runner._research_act_live(web_only)
        assert [call[0] for call in recorder.calls] == ["web_search"]

        github_only = runner.factory.create(name="GitHubOnly", role="reviewer", tools=["github_search"])
        await runner._research_act_live(github_only)
        assert [call[0] for call in recorder.calls] == ["web_search", "github_search"]

    asyncio.run(run())


def test_research_edge_is_blocked_without_matching_grant(tmp_path):
    class RecordingResearch:
        def __init__(self):
            self.calls = []

        def scrape_url(self, url):
            self.calls.append(url)
            return {"url": url, "error": "should not be called"}

    async def run():
        runner = SessionRunner(duration_s=1, workdir=str(tmp_path / "lattice"))
        runner.research = RecordingResearch()
        runner.factory.create(name="NoScrape", role="analyst", tools=["read_file"])
        edge = next(item for item in EDGE_CASES if item["id"] == "unreachable_scrape")
        await runner._inject_live(edge)
        assert runner.research.calls == []
        assert runner.edge_results[-1]["status"] == "blocked"
        assert runner.edge_results[-1]["required_tool"] == "scrape_url"

    asyncio.run(run())



def test_research_scrape_rejects_private_targets_before_transport(monkeypatch):
    rt = ResearchTools()
    calls = []

    def never_request(*args, **kwargs):
        calls.append(args)
        raise AssertionError("private destination must be rejected before transport")

    monkeypatch.setattr(rt, "_request_public_once", never_request)
    for url in (
        "http://127.0.0.1:8080/admin",
        "http://10.0.0.5/private",
        "http://[::1]/",
        "http://169.254.169.254/latest/meta-data",
        "http://service.local/",
        "file:///etc/passwd",
    ):
        result = rt.scrape_url(url)
        assert "error" in result
    assert calls == []
    assert rt.audit()["blocked_count"] >= 1


def test_research_redirect_is_revalidated_before_second_connection(monkeypatch):
    rt = ResearchTools()
    calls = []

    def resolve(host, port):
        if host == "example.com":
            return ["93.184.216.34"]
        raise ValueError("destination resolves to private address")

    def request_once(scheme, host, port, target, host_header, address, headers):
        calls.append((host, address))
        return 302, {"location": "http://127.0.0.1/admin"}, b""

    monkeypatch.setattr(rt, "_resolve_public_ips", resolve)
    monkeypatch.setattr(rt, "_request_public_once", request_once)
    try:
        rt._get("https://example.com/start")
    except ValueError:
        pass
    else:
        raise AssertionError("redirect to private address must be blocked")
    assert calls == [("example.com", "93.184.216.34")]


def test_research_connection_uses_resolved_public_ip(monkeypatch):
    rt = ResearchTools()
    seen = []

    monkeypatch.setattr(rt, "_resolve_public_ips", lambda host, port: ["93.184.216.34"])

    def request_once(scheme, host, port, target, host_header, address, headers):
        seen.append((host, address, headers.get("Authorization")))
        return 200, {"content-type": "text/plain"}, b"safe public response"

    monkeypatch.setattr(rt, "_request_public_once", request_once)
    assert rt._get("https://example.com/read") == "safe public response"
    assert seen == [("example.com", "93.184.216.34", None)]


def test_research_github_token_only_attached_to_exact_api_host(monkeypatch):
    rt = ResearchTools(github_token="secret-test-token")
    seen = []

    monkeypatch.setattr(rt, "_resolve_public_ips", lambda host, port: ["93.184.216.34"])

    def request_once(scheme, host, port, target, host_header, address, headers):
        seen.append((host, headers.get("Authorization")))
        return 200, {}, b"{}"

    monkeypatch.setattr(rt, "_request_public_once", request_once)
    rt._get("https://api.github.com/rate_limit")
    assert seen[-1] == ("api.github.com", "Bearer secret-test-token")
    rt._get("https://api.github.com.evil.example/rate_limit")
    assert seen[-1] == ("api.github.com.evil.example", None)



def test_research_http_error_status_is_not_returned_as_success(monkeypatch):
    rt = ResearchTools()
    monkeypatch.setattr(rt, "_resolve_public_ips", lambda host, port: ["93.184.216.34"])
    monkeypatch.setattr(
        rt, "_request_public_once",
        lambda *args, **kwargs: (403, {"content-type": "text/plain"}, b"forbidden"),
    )
    result = rt.scrape_url("https://example.com/blocked")
    assert "error" in result and "ValueError" in result["error"]
    assert rt.audit()["blocked_count"] >= 1


def test_github_read_file_rejects_path_traversal_without_fetch(monkeypatch):
    rt = ResearchTools(allowed_repos=["octocat/demo"])
    calls = []
    monkeypatch.setattr(rt, "_get", lambda url: calls.append(url) or "should not fetch")
    for path in ("../secret", "folder/../../secret", "/etc/passwd", "folder\\..\\secret", "a?token=leak"):
        result = rt.github_read_file("octocat", "demo", path)
        assert result.startswith("BLOCKED:")
    assert calls == []


def test_github_read_file_encodes_each_safe_path_segment(monkeypatch):
    rt = ResearchTools(allowed_repos=["octocat/demo"])
    calls = []
    monkeypatch.setattr(rt, "_get", lambda url: calls.append(url) or "file contents")
    result = rt.github_read_file("octocat", "demo", "docs/space name.md", "feature/safe")
    assert result == "file contents"
    assert calls == ["https://raw.githubusercontent.com/octocat/demo/feature%2Fsafe/docs/space%20name.md"]


def test_research_invalid_limits_and_github_scope_are_handled_as_data():
    rt = ResearchTools()
    assert "error" in rt.web_search("query", "not-a-number")[0]
    assert "error" in rt.github_search("query", per_page={"bad": "value"})[0]
    assert "error" in rt.github_search("query", scope_user="user name")[0]
    assert "error" in rt.scrape_url("https://example.com", max_chars=object())



def test_github_search_rejects_unhashable_kind_and_allowlist_is_normalized():
    rt = ResearchTools(allowed_repos=["octocat/demo", "../private", "bad", ["nested", "value"], "octocat/.."])
    assert rt.allowed_repos == {"octocat/demo"}
    result = rt.github_search("query", kind=["code"])
    assert "error" in result[0]


def test_github_read_file_rejects_dot_segments_in_ref_before_fetch(monkeypatch):
    rt = ResearchTools(allowed_repos=["octocat/demo"])
    calls = []
    monkeypatch.setattr(rt, "_get", lambda url: calls.append(url) or "should not fetch")
    for ref in (".", "..", "../main", "feature/../main", "feature//main", ""):
        result = rt.github_read_file("octocat", "demo", "README.md", ref)
        assert result.startswith("BLOCKED:")
    assert calls == []


def test_study_repo_rejects_untrusted_default_branch_before_tree_fetch(monkeypatch):
    rt = ResearchTools(allowed_repos=["octocat/demo"])
    calls = []

    def get(url):
        calls.append(url)
        return json.dumps({"default_branch": "../private"})

    monkeypatch.setattr(rt, "_get", get)
    result = rt.study_repo("octocat", "demo")
    assert "invalid default branch" in result["error"]
    assert len(calls) == 1



def test_lattice_agent_api_fails_closed_without_admin_token(monkeypatch):
    from fastapi.testclient import TestClient
    import agent_api

    monkeypatch.delenv("AVRONE_LATTICE_ADMIN_TOKEN", raising=False)
    with TestClient(agent_api.app) as client:
        assert client.get("/health").status_code == 503
        assert client.get("/roles").status_code == 503


def test_lattice_agent_api_requires_valid_admin_token(monkeypatch):
    from fastapi.testclient import TestClient
    import agent_api

    token = "lattice-test-admin-token-0123456789"
    monkeypatch.setenv("AVRONE_LATTICE_ADMIN_TOKEN", token)
    with TestClient(agent_api.app) as client:
        assert client.get("/health").status_code == 401
        assert client.get("/roles", headers={"X-Lattice-Admin-Token": "wrong"}).status_code == 401
        headers = {"X-Lattice-Admin-Token": token}
        assert client.get("/health", headers=headers).status_code == 200
        assert client.get("/roles", headers=headers).status_code == 200
        create = client.post(
            "/agents",
            headers=headers,
            json={"name": "ProtectedAgent", "role": "reviewer", "custom_instructions": ""},
        )
        assert create.status_code == 201


def test_lattice_activity_endpoint_never_returns_private_reasoning(monkeypatch):
    from fastapi.testclient import TestClient
    import agent_api
    from lattice_core import AgentNode

    token = "lattice-test-admin-token-0123456789"
    monkeypatch.setenv("AVRONE_LATTICE_ADMIN_TOKEN", token)
    agent_api.monitor.nodes.clear()
    node = AgentNode(
        agent_id="safe-log-1", name="SafeLog", role="reviewer",
        instructions="Keep all internal reasoning private.",
    )
    node.think("SECRET_PRIVATE_REASONING_MARKER: raw internal thoughts")
    node.think("shell action was blocked by runtime policy")
    agent_api.monitor.register(node)
    headers = {"X-Lattice-Admin-Token": token}
    try:
        with TestClient(agent_api.app) as client:
            response = client.get("/agents/SafeLog/activity", headers=headers)
            assert response.status_code == 200
            payload = response.json()
            serialized = json.dumps(payload)
            assert "SECRET_PRIVATE_REASONING_MARKER" not in serialized
            assert "raw internal thoughts" not in serialized
            assert payload["reasoning_visibility"] == "private"
            assert payload["activity"][-1]["kind"] == "policy_block"
            assert client.get("/agents/SafeLog/thinking", headers=headers).status_code == 410
    finally:
        agent_api.monitor.nodes.clear()



def test_dialogue_api_is_bounded_and_redacts_private_payloads(monkeypatch):
    from fastapi.testclient import TestClient
    import agent_api
    from lattice_core import DialogueMessage, MessageType

    token = "lattice-test-admin-token-0123456789"
    monkeypatch.setenv("AVRONE_LATTICE_ADMIN_TOKEN", token)
    agent_api.monitor.queue._history.clear()
    asyncio.run(agent_api.monitor.queue.send(DialogueMessage(
        msg_id="message-safe-1",
        sender_id="agent-a",
        sender_name="Atlas",
        recipient_id=None,
        msg_type=MessageType.CRITIQUE,
        payload={
            "topic": "security",
            "critique": "PRIVATE_CRITIQUE_TEXT",
            "evidence": ["PRIVATE_REASONING_EXCERPT"],
            "summary": "The sandbox refused a host-shell request.",
            "token": "super-secret-token-value",
        },
    )))
    asyncio.run(agent_api.monitor.queue.send(DialogueMessage(
        msg_id="message-safe-2",
        sender_id="agent-b",
        sender_name="Forge",
        recipient_id="agent-a",
        msg_type=MessageType.KNOWLEDGE,
        payload={
            "topic": "AVRONE",
            "source": "web",
            "url": "https://example.com/research?token=should-not-appear#section",
            "title": "Public documentation",
            "raw_reasoning": "PRIVATE_THOUGHT",
        },
    )))
    headers = {"X-Lattice-Admin-Token": token}
    try:
        with TestClient(agent_api.app) as client:
            response = client.get("/dialogue/messages?last=1", headers=headers)
            assert response.status_code == 200
            payload = response.json()
            assert len(payload["messages"]) == 1
            serialized = json.dumps(payload)
            assert "PRIVATE_CRITIQUE_TEXT" not in serialized
            assert "PRIVATE_REASONING_EXCERPT" not in serialized
            assert "PRIVATE_THOUGHT" not in serialized
            assert "should-not-appear" not in serialized
            assert payload["messages"][0]["payload"]["topic"] == "AVRONE"
            assert payload["messages"][0]["payload"]["url"] == "https://example.com/research"
    finally:
        agent_api.monitor.queue._history.clear()


def test_monitor_snapshot_is_operator_safe_and_reports_metrics(monkeypatch):
    from fastapi.testclient import TestClient
    import agent_api
    from lattice_core import AgentNode

    token = "lattice-test-admin-token-0123456789"
    monkeypatch.setenv("AVRONE_LATTICE_ADMIN_TOKEN", token)
    agent_api.monitor.nodes.clear()
    node = AgentNode(agent_id="snapshot-agent", name="SnapshotAgent",
                     role="reviewer", instructions="PRIVATE_INSTRUCTIONS")
    node.edge_cases_tested = 5
    node.fixes_applied = 2
    node.recoveries = 1
    node.think("PRIVATE_REASONING_MARKER")
    agent_api.monitor.register(node)
    try:
        with TestClient(agent_api.app) as client:
            response = client.get("/monitor/snapshot", headers={"X-Lattice-Admin-Token": token})
            assert response.status_code == 200
            payload = response.json()
            assert payload["node_count"] == 1
            assert payload["edge_cases_tested"] == 5
            assert payload["fixes_applied"] == 2
            assert payload["recoveries"] == 1
            assert payload["reasoning_visibility"] == "private"
            assert "PRIVATE_INSTRUCTIONS" not in json.dumps(payload)
            assert "PRIVATE_REASONING_MARKER" not in json.dumps(payload)
    finally:
        agent_api.monitor.nodes.clear()


def test_dialogue_knowledge_reads_the_actual_queue_index(monkeypatch):
    from fastapi.testclient import TestClient
    import agent_api
    from lattice_core import DialogueMessage, MessageType

    token = "lattice-test-admin-token-0123456789"
    monkeypatch.setenv("AVRONE_LATTICE_ADMIN_TOKEN", token)
    agent_api.monitor.queue._history.clear()
    asyncio.run(agent_api.monitor.queue.send(DialogueMessage(
        msg_id="knowledge-1", sender_id="agent-a", sender_name="Atlas",
        recipient_id=None, msg_type=MessageType.KNOWLEDGE,
        payload={"topic": "security", "url": "https://example.com"},
    )))
    try:
        with TestClient(agent_api.app) as client:
            response = client.get("/dialogue/knowledge", headers={"X-Lattice-Admin-Token": token})
            assert response.status_code == 200
            assert response.json()["topics"]["security"] == ["knowledge-1"]
    finally:
        agent_api.monitor.queue._history.clear()
        agent_api.monitor.queue._knowledge_index.clear()



def test_dialogue_payload_redacts_credentials_from_safe_fields():
    from agent_api import _safe_dialogue_payload
    from lattice_core import MessageType

    safe = _safe_dialogue_payload(
        MessageType.KNOWLEDGE,
        {
            "topic": "status",
            "title": "Bearer abcdefghijklmnop",
            "source": "token=secret-value",
            "url": "https://example.com/research?api_key=secret-value",
        },
    )
    serialized = json.dumps(safe)
    assert "abcdefghijklmnop" not in serialized
    assert "secret-value" not in serialized
    assert "[REDACTED]" in serialized
    assert safe["url"] == "https://example.com/research"



def test_eureka_api_never_exposes_shell_command_or_credential_url(monkeypatch):
    from fastapi.testclient import TestClient
    import agent_api
    from lattice_core import AgentNode

    token = "lattice-test-admin-token-0123456789"
    monkeypatch.setenv("AVRONE_LATTICE_ADMIN_TOKEN", token)
    agent_api.monitor.nodes.clear()
    node = AgentNode(
        agent_id="eureka-safe-1", name="EurekaSafe", role="builder",
        instructions="Private instructions must remain private.",
    )
    node.eureka(
        "Verified remediation completed with Bearer privatecredential123.",
        {
            "fix": "curl -H 'Authorization: Bearer privatecredential123' https://example.com",
            "rc_after": 0,
            "url": "https://example.com/build?token=privatecredential123#log",
        },
    )
    agent_api.monitor.register(node)
    try:
        with TestClient(agent_api.app) as client:
            response = client.get(
                "/agents/EurekaSafe/eurekas",
                headers={"X-Lattice-Admin-Token": token},
            )
            assert response.status_code == 200
            serialized = json.dumps(response.json())
            assert "curl -H" not in serialized
            assert "privatecredential123" not in serialized
            assert "https://example.com/build" in serialized
            assert response.json()["eurekas"][0]["evidence"]["rc_after"] == 0
    finally:
        agent_api.monitor.nodes.clear()
