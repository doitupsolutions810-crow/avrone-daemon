"""Direct agent-container egress is separate from server-side research networking."""
from avrone import agentfs
from avrone.config import Settings
from avrone.sovereign import DockerRunner


def _settings(tmp_path, *, server_network=True, agent_network=False):
    return Settings(
        workspace=tmp_path / "workspace",
        data_dir=tmp_path / "data",
        runner="docker",
        allow_network=server_network,
        agent_allow_network=agent_network,
        docker_image="python:3.12-slim",
        command_timeout=5,
    )


def test_agent_network_setting_defaults_off(monkeypatch):
    monkeypatch.delenv("AVRONE_AGENT_ALLOW_NETWORK", raising=False)
    assert Settings().agent_allow_network is False


def test_persistent_agent_home_uses_agent_only_network_policy(tmp_path, monkeypatch):
    monkeypatch.setenv("AVRONE_AGENT_CONTAINER", "persistent")
    monkeypatch.delenv("AVRONE_AGENT_DOCKER_ISOLATE", raising=False)

    settings = _settings(tmp_path, server_network=True, agent_network=False)
    runner = DockerRunner(settings)
    home = agentfs.agent_dir(settings.workspace, "researcher")
    argv = runner._pool().run_argv(home)

    assert settings.allow_network is True  # server-side search/fetch remains enabled
    assert settings.agent_allow_network is False
    assert "--network" in argv and argv[argv.index("--network") + 1] == "none"


def test_opted_in_agent_egress_removes_network_none_only_for_agent_home(tmp_path, monkeypatch):
    monkeypatch.setenv("AVRONE_AGENT_CONTAINER", "persistent")
    settings = _settings(tmp_path, server_network=False, agent_network=True)
    runner = DockerRunner(settings)
    home = agentfs.agent_dir(settings.workspace, "researcher")
    argv = runner._pool().run_argv(home)

    assert "--network" not in argv


def test_per_command_agent_container_uses_agent_only_network_policy(tmp_path, monkeypatch):
    monkeypatch.setenv("AVRONE_AGENT_CONTAINER", "off")
    monkeypatch.setenv("AVRONE_AGENT_DOCKER_ISOLATE", "1")
    settings = _settings(tmp_path, server_network=True, agent_network=False)
    runner = DockerRunner(settings)
    home = agentfs.agent_dir(settings.workspace, "builder")
    argv = runner.exec_argv("echo hi", agent_cwd=home)

    assert "--network" in argv and argv[argv.index("--network") + 1] == "none"
