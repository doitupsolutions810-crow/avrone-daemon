"""Regression contracts for per-agent execution boundaries and build containers."""
import asyncio

import pytest
from pathlib import Path
from types import SimpleNamespace

from avrone import agentfs
from avrone.agentexec import agent_execution_block_reason
from avrone.sovereign import CommandResult, DockerRunner


def _ctx(tmp_path: Path, kind: str = "docker"):
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    directory = agentfs.agent_dir(workspace, "alpha")
    runner = SimpleNamespace(kind=kind, workspace=workspace, userns_mode="rootful")
    settings = SimpleNamespace(workspace=workspace)
    return SimpleNamespace(
        core=SimpleNamespace(runner=runner, settings=settings),
        agent_dir=directory,
        agent_id="alpha",
        name="Alpha",
    )


def test_local_runner_blocks_agent_commands_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("AVRONE_AGENT_HOST_EXECUTION", "deny")
    ctx = _ctx(tmp_path, "local")
    reason = agent_execution_block_reason(ctx)
    assert reason and "host OS identity" in reason


def test_local_runner_requires_explicit_unsafe_opt_in(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path, "local")
    monkeypatch.setenv("AVRONE_AGENT_HOST_EXECUTION", "allow")
    assert agent_execution_block_reason(ctx) is None


def test_docker_persistent_agent_home_is_allowed(tmp_path, monkeypatch):
    monkeypatch.setenv("AVRONE_AGENT_CONTAINER", "persistent")
    monkeypatch.setenv("AVRONE_AGENT_DOCKER_ISOLATE", "0")
    ctx = _ctx(tmp_path, "docker")
    assert agent_execution_block_reason(ctx) is None


def test_docker_per_command_isolation_is_allowed(tmp_path, monkeypatch):
    monkeypatch.setenv("AVRONE_AGENT_CONTAINER", "off")
    monkeypatch.setenv("AVRONE_AGENT_DOCKER_ISOLATE", "1")
    ctx = _ctx(tmp_path, "docker")
    assert agent_execution_block_reason(ctx) is None


def test_shared_node_container_mode_is_blocked(tmp_path, monkeypatch):
    monkeypatch.setenv("AVRONE_AGENT_CONTAINER", "off")
    monkeypatch.setenv("AVRONE_AGENT_DOCKER_ISOLATE", "0")
    ctx = _ctx(tmp_path, "docker")
    reason = agent_execution_block_reason(ctx)
    assert reason and "shared node container" in reason


def test_docker_runner_needs_a_confined_agent_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("AVRONE_AGENT_CONTAINER", "persistent")
    ctx = _ctx(tmp_path, "docker")
    ctx.agent_dir = tmp_path / "outside"
    assert "not a verified workspace/agents" in agent_execution_block_reason(ctx)


def test_build_runner_mounts_only_the_proposal_worktree(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    data_dir = tmp_path / "data"
    worktree = data_dir / "evolve" / "wt-test"
    worktree.mkdir(parents=True)
    settings = SimpleNamespace(
        workspace=workspace,
        data_dir=data_dir,
        docker_image="python:3.12-slim",
        allow_network=False,
        command_timeout=60,
    )
    runner = DockerRunner(settings)
    runner.userns_mode = "rootful"
    seen = {}

    async def fake_exec(argv, command, timeout, cwd=None, env=None):
        seen["argv"] = argv
        return CommandResult(command, 0, "ok", "")

    monkeypatch.setattr(runner, "_exec", fake_exec)
    result = asyncio.run(runner.run_build("python -m pytest -q", worktree, timeout=10))
    assert result.exit_code == 0
    argv = seen["argv"]
    assert argv[:3] == ["docker", "run", "--rm"]
    assert f"{worktree.resolve()}:{worktree.resolve()}" in argv
    assert "--cap-drop" in argv and "ALL" in argv
    assert "--security-opt" in argv and "no-new-privileges" in argv
    assert "--read-only" in argv and "--tmpfs" in argv
    assert "--network" in argv and "none" in argv
    owner = worktree.stat()
    assert argv[argv.index("--user") + 1] == f"{owner.st_uid}:{owner.st_gid}"
    assert "HOME=/tmp" in argv
    assert str(workspace.resolve()) not in " ".join(argv)


def test_build_runner_refuses_paths_outside_evolve_area(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    data_dir = tmp_path / "data"
    outside = tmp_path / "outside"
    outside.mkdir()
    (data_dir / "evolve").mkdir(parents=True)
    settings = SimpleNamespace(
        workspace=workspace,
        data_dir=data_dir,
        docker_image="python:3.12-slim",
        allow_network=False,
        command_timeout=60,
    )
    runner = DockerRunner(settings)
    called = False

    async def fake_exec(*args, **kwargs):
        nonlocal called
        called = True
        return CommandResult("x", 0, "", "")

    monkeypatch.setattr(runner, "_exec", fake_exec)
    result = asyncio.run(runner.run_build("touch marker", outside, timeout=10))
    assert result.exit_code != 0 and "confined evolve worktree" in result.stderr
    assert called is False



def test_unknown_runner_kind_is_blocked(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path, "podman")
    monkeypatch.setenv("AVRONE_AGENT_HOST_EXECUTION", "allow")
    reason = agent_execution_block_reason(ctx)
    assert reason and "has no verified per-agent isolation adapter" in reason


def test_build_runner_refuses_symlinked_worktree(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    data_dir = tmp_path / "data"
    evolve = data_dir / "evolve"
    real_worktree = evolve / "wt-real"
    real_worktree.mkdir(parents=True)
    symlinked_worktree = evolve / "wt-link"
    try:
        symlinked_worktree.symlink_to(real_worktree, target_is_directory=True)
    except OSError as exc:
        import pytest
        pytest.skip(f"directory symlinks are unavailable: {exc}")

    settings = SimpleNamespace(
        workspace=workspace,
        data_dir=data_dir,
        docker_image="python:3.12-slim",
        allow_network=False,
        command_timeout=60,
    )
    runner = DockerRunner(settings)
    called = False

    async def fake_exec(*args, **kwargs):
        nonlocal called
        called = True
        return CommandResult("x", 0, "", "")

    monkeypatch.setattr(runner, "_exec", fake_exec)
    result = asyncio.run(
        runner.run_build("touch marker", symlinked_worktree, timeout=10)
    )
    assert result.exit_code != 0
    assert "confined evolve worktree" in result.stderr
    assert called is False



@pytest.mark.parametrize("value", ["", "true", "yes", "1", "enabled", "allow-host", "deny"])
def test_host_execution_override_accepts_only_explicit_allow(tmp_path, monkeypatch, value):
    ctx = _ctx(tmp_path, "local")
    monkeypatch.setenv("AVRONE_AGENT_HOST_EXECUTION", value)
    reason = agent_execution_block_reason(ctx)
    assert reason and "host OS identity" in reason


def test_host_execution_override_normalizes_explicit_allow(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path, "local")
    monkeypatch.setenv("AVRONE_AGENT_HOST_EXECUTION", '  "ALLOW"  ')
    assert agent_execution_block_reason(ctx) is None

def test_build_runner_rootless_uses_default_mapped_uid(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    data_dir = tmp_path / "data"
    worktree = data_dir / "evolve" / "wt-rootless"
    worktree.mkdir(parents=True)
    settings = SimpleNamespace(
        workspace=workspace, data_dir=data_dir, docker_image="python:3.12-slim",
        allow_network=False, command_timeout=60,
    )
    runner = DockerRunner(settings)
    runner.userns_mode = "rootless"
    seen = {}

    async def fake_exec(argv, command, timeout, cwd=None, env=None):
        seen["argv"] = argv
        return CommandResult(command, 0, "ok", "")

    monkeypatch.setattr(runner, "_exec", fake_exec)
    result = asyncio.run(runner.run_build("python -m pytest -q", worktree, timeout=10))
    assert result.exit_code == 0
    argv = seen["argv"]
    assert argv[argv.index("--user") + 1] == "0:0"
    assert "HOME=/tmp" in argv


def test_build_runner_refuses_remapped_or_unknown_userns_before_docker(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    data_dir = tmp_path / "data"
    worktree = data_dir / "evolve" / "wt-unmapped"
    worktree.mkdir(parents=True)
    settings = SimpleNamespace(
        workspace=workspace, data_dir=data_dir, docker_image="python:3.12-slim",
        allow_network=False, command_timeout=60,
    )
    runner = DockerRunner(settings)
    runner.userns_mode = "remapped"
    called = False

    async def fake_exec(*args, **kwargs):
        nonlocal called
        called = True
        return CommandResult("unused", 0, "", "")

    monkeypatch.setattr(runner, "_exec", fake_exec)
    result = asyncio.run(runner.run_build("touch marker", worktree, timeout=10))
    assert result.exit_code != 0
    assert "invalid build worktree (AgentFSError)" in result.stderr
    assert called is False

@pytest.mark.parametrize("mode", ["unknown", "remapped", "", None])
def test_docker_runner_blocks_agent_commands_when_userns_is_unverified(tmp_path, monkeypatch, mode):
    monkeypatch.setenv("AVRONE_AGENT_CONTAINER", "persistent")
    monkeypatch.setenv("AVRONE_AGENT_DOCKER_ISOLATE", "0")
    ctx = _ctx(tmp_path, "docker")
    ctx.core.runner.userns_mode = mode
    reason = agent_execution_block_reason(ctx)
    assert reason and "Docker user-namespace mode is not verified" in reason

