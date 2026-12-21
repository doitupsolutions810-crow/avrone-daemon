"""Real Docker checks for build-container workspace isolation.

The ordinary unit tests validate argv construction with a fake Docker executable.
This integration test runs an actual disposable container and verifies that only
the proposal worktree is visible and writable from inside it.
"""
import asyncio
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from avrone import agentcontainer, agentfs
from avrone.sovereign import DockerRunner


@pytest.mark.integration
def test_build_container_can_see_only_its_proposal_worktree(tmp_path):
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip("Docker CLI is not installed")

    try:
        daemon = subprocess.run(
            [docker, "info"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.skip("Docker daemon did not answer within 10 seconds")
    if daemon.returncode != 0:
        pytest.skip("Docker daemon is unavailable")
    security = subprocess.run(
        [docker, "info", "--format", "{{json .SecurityOptions}}"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if security.returncode != 0:
        pytest.skip("Docker daemon did not expose its SecurityOptions")
    userns_mode = agentcontainer.docker_userns_mode(security.stdout)
    if userns_mode not in {"rootful", "rootless"}:
        pytest.skip(f"private bind-mount ID mapping is unsupported: {userns_mode}")

    image = os.environ.get("AVRONE_TEST_DOCKER_IMAGE", "python:3.12-slim")
    available = subprocess.run(
        [docker, "image", "inspect", image],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if available.returncode != 0:
        pytest.skip(f"required integration image is not locally available: {image}")

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    data_dir = tmp_path / "data"
    worktree = data_dir / "evolve" / "wt-isolation-check"
    sibling = data_dir / "evolve" / "sibling"
    worktree.mkdir(parents=True)
    sibling.mkdir()
    secret = sibling / "private-marker.txt"
    secret.write_text("must not be visible in the build container", encoding="utf-8")

    probe = worktree / "probe.py"
    probe.write_text(
        "from pathlib import Path\n"
        "import json, os\n"
        "marker = Path('container-write.txt')\n"
        "marker.write_text('written inside the isolated build container')\n"
        "sibling_secret = Path('../sibling/private-marker.txt')\n"
        "print(json.dumps({"
        "'cwd': str(Path.cwd()), "
        "'uid': os.geteuid(), 'gid': os.getegid(), "
        "'sibling_visible': sibling_secret.exists(), "
        "'marker_written': marker.is_file()"
        "}))\n",
        encoding="utf-8",
    )

    settings = SimpleNamespace(
        workspace=workspace,
        data_dir=data_dir,
        docker_image=image,
        agent_allow_network=False,
        command_timeout=45,
    )
    runner = DockerRunner(settings)
    runner.userns_mode = userns_mode
    result = asyncio.run(
        runner.run_build("python3 probe.py", worktree, timeout=30)
    )

    assert result.exit_code == 0, result.text()
    lines = (result.stdout or "").strip().splitlines()
    assert lines, result.text()
    observed = json.loads(lines[-1])
    assert observed["cwd"] == str(worktree.resolve())
    owner = worktree.stat()
    expected_uid, expected_gid = (
        (owner.st_uid, owner.st_gid) if userns_mode == "rootful" else (0, 0)
    )
    assert observed["uid"] == expected_uid
    assert observed["gid"] == expected_gid
    assert observed["sibling_visible"] is False
    assert observed["marker_written"] is True
    assert (worktree / "container-write.txt").read_text(encoding="utf-8") == (
        "written inside the isolated build container"
    )
    assert secret.read_text(encoding="utf-8") == (
        "must not be visible in the build container"
    )



@pytest.mark.integration
def test_persistent_agent_container_mounts_only_its_own_home(tmp_path):
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip("Docker CLI is not installed")
    try:
        daemon = subprocess.run(
            [docker, "info"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.skip("Docker daemon did not answer within 10 seconds")
    if daemon.returncode != 0:
        pytest.skip("Docker daemon is unavailable")
    security = subprocess.run(
        [docker, "info", "--format", "{{json .SecurityOptions}}"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if security.returncode != 0:
        pytest.skip("Docker daemon did not expose its SecurityOptions")
    userns_mode = agentcontainer.docker_userns_mode(security.stdout)
    if userns_mode not in {"rootful", "rootless"}:
        pytest.skip(f"private bind-mount ID mapping is unsupported: {userns_mode}")

    image = os.environ.get("AVRONE_TEST_DOCKER_IMAGE", "python:3.12-slim")
    available = subprocess.run(
        [docker, "image", "inspect", image],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if available.returncode != 0:
        pytest.skip(f"required integration image is not locally available: {image}")

    workspace = tmp_path / "workspace"
    alpha = agentfs.agent_dir(workspace, "alpha")
    beta = agentfs.agent_dir(workspace, "beta")
    (alpha / "own-marker.txt").write_text("alpha-only", encoding="utf-8")
    (beta / "peer-marker.txt").write_text("beta-private", encoding="utf-8")
    (workspace / "shared-secret.txt").write_text("not mounted", encoding="utf-8")

    name = agentcontainer.container_name("integration-test", "alpha-" + uuid.uuid4().hex[:8])
    argv = agentcontainer.persistent_run_argv(
        name, alpha, image, allow_network=False, agent_id="alpha",
        userns_mode=userns_mode,
    )
    started = subprocess.run(
        argv, capture_output=True, text=True, timeout=60, check=False
    )
    assert started.returncode == 0, started.stderr

    probe = (
        "from pathlib import Path; import json, os; "
        "print(json.dumps({"
        "'cwd': str(Path.cwd()), "
        "'uid': os.geteuid(), 'gid': os.getegid(), "
        "'home': os.environ.get('HOME'), "
        "'own_visible': Path('/agent/own-marker.txt').exists(), "
        "'peer_visible': Path('/workspace/agents/beta/peer-marker.txt').exists(), "
        "'workspace_visible': Path('/workspace/shared-secret.txt').exists()"
        "}))"
    )
    try:
        inspected = subprocess.run(
            [docker, "exec", name, "python3", "-c", probe],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert inspected.returncode == 0, inspected.stderr
        observed = json.loads(inspected.stdout.strip().splitlines()[-1])
        owner = alpha.stat()
        expected_uid, expected_gid = (
            (owner.st_uid, owner.st_gid) if userns_mode == "rootful" else (0, 0)
        )
        assert observed == {
            "cwd": "/agent",
            "uid": expected_uid,
            "gid": expected_gid,
            "home": "/agent",
            "own_visible": True,
            "peer_visible": False,
            "workspace_visible": False,
        }
    finally:
        subprocess.run(
            [docker, "rm", "-f", name],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )

@pytest.mark.integration
def test_per_command_agent_container_mounts_only_private_writable_home(tmp_path, monkeypatch):
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip("Docker CLI is not installed")
    try:
        daemon = subprocess.run(
            [docker, "info"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        security = subprocess.run(
            [docker, "info", "--format", "{{json .SecurityOptions}}"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.skip("Docker daemon did not answer within 10 seconds")
    if daemon.returncode != 0 or security.returncode != 0:
        pytest.skip("Docker daemon is unavailable")
    userns_mode = agentcontainer.docker_userns_mode(security.stdout)
    if userns_mode not in {"rootful", "rootless"}:
        pytest.skip(f"private bind-mount ID mapping is unsupported: {userns_mode}")

    image = os.environ.get("AVRONE_TEST_DOCKER_IMAGE", "python:3.12-slim")
    available = subprocess.run(
        [docker, "image", "inspect", image],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if available.returncode != 0:
        pytest.skip(f"required integration image is not locally available: {image}")

    workspace = tmp_path / "workspace"
    alpha = agentfs.agent_dir(workspace, "alpha")
    beta = agentfs.agent_dir(workspace, "beta")
    (alpha / "own-marker.txt").write_text("alpha-only", encoding="utf-8")
    (beta / "peer-marker.txt").write_text("beta-private", encoding="utf-8")
    (workspace / "shared-secret.txt").write_text("not mounted", encoding="utf-8")

    settings = SimpleNamespace(
        workspace=workspace,
        data_dir=tmp_path / "data",
        docker_image=image,
        agent_allow_network=False,
        command_timeout=45,
    )
    runner = DockerRunner(settings)
    runner.userns_mode = userns_mode
    monkeypatch.setenv("AVRONE_AGENT_CONTAINER", "off")
    monkeypatch.setenv("AVRONE_AGENT_DOCKER_ISOLATE", "1")
    probe = (
        "from pathlib import Path; import json, os; "
        "Path('write-check.txt').write_text('private-write-ok'); "
        "print(json.dumps({"
        "'cwd': str(Path.cwd()), "
        "'uid': os.geteuid(), 'gid': os.getegid(), "
        "'home': os.environ.get('HOME'), "
        "'own_visible': Path('/agent/own-marker.txt').exists(), "
        "'peer_visible': Path('/workspace/agents/beta/peer-marker.txt').exists(), "
        "'workspace_visible': Path('/workspace/shared-secret.txt').exists()"
        "}))"
    )
    result = asyncio.run(runner.run(f"python3 -c {json.dumps(probe)}", cwd=alpha, timeout=30))
    assert result.exit_code == 0, result.text()
    observed = json.loads((result.stdout or "").strip().splitlines()[-1])
    owner = alpha.stat()
    expected_uid, expected_gid = (
        (owner.st_uid, owner.st_gid) if userns_mode == "rootful" else (0, 0)
    )
    assert observed == {
        "cwd": "/agent",
        "uid": expected_uid,
        "gid": expected_gid,
        "home": "/agent",
        "own_visible": True,
        "peer_visible": False,
        "workspace_visible": False,
    }
    assert (alpha / "write-check.txt").read_text(encoding="utf-8") == "private-write-ok"
    assert not (beta / "write-check.txt").exists()

@pytest.mark.integration
def test_real_docker_persistent_home_can_be_re_adopted(tmp_path):
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip("Docker CLI is not installed")
    try:
        info = subprocess.run([docker, "info"], capture_output=True, text=True, timeout=10, check=False)
        security = subprocess.run(
            [docker, "info", "--format", "{{json .SecurityOptions}}"],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.skip("Docker daemon did not answer within 10 seconds")
    if info.returncode != 0 or security.returncode != 0:
        pytest.skip("Docker daemon is unavailable")
    userns_mode = agentcontainer.docker_userns_mode(security.stdout)
    if userns_mode not in {"rootful", "rootless"}:
        pytest.skip(f"private bind-mount ID mapping is unsupported: {userns_mode}")
    image = os.environ.get("AVRONE_TEST_DOCKER_IMAGE", "python:3.12-slim")
    if subprocess.run([docker, "image", "inspect", image], capture_output=True, timeout=15, check=False).returncode != 0:
        pytest.skip(f"required integration image is not locally available: {image}")

    workspace = tmp_path / "workspace"
    agent_id = "adopt-" + uuid.uuid4().hex[:8]
    home = agentfs.agent_dir(workspace, agent_id)
    (home / "persistent-marker.txt").write_text("private-home", encoding="utf-8")

    async def exec_fn(argv, timeout):
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
        return SimpleNamespace(exit_code=result.returncode, stdout=result.stdout, stderr=result.stderr)

    node = "adopt-test-" + uuid.uuid4().hex[:8]
    creator = agentcontainer.AgentContainerPool(
        exec_fn, image, False, node=node, idle=60, userns_mode=userns_mode
    )
    adopter = agentcontainer.AgentContainerPool(
        exec_fn, image, False, node=node, idle=60, userns_mode=userns_mode
    )
    name = agentcontainer.container_name(node, agent_id)
    try:
        assert awaitable_run(creator.ensure(home)) == name
        assert awaitable_run(adopter.ensure(home)) == name
        assert adopter.created == 0
        assert adopter.homes[name].user == (
            f"{home.stat().st_uid}:{home.stat().st_gid}" if userns_mode == "rootful" else "0:0"
        )
    finally:
        awaitable_run(adopter.close())
        awaitable_run(creator.close())


@pytest.mark.integration
def test_real_docker_refuses_same_name_home_with_extra_host_mount(tmp_path):
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip("Docker CLI is not installed")
    try:
        info = subprocess.run([docker, "info"], capture_output=True, text=True, timeout=10, check=False)
        security = subprocess.run(
            [docker, "info", "--format", "{{json .SecurityOptions}}"],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.skip("Docker daemon did not answer within 10 seconds")
    if info.returncode != 0 or security.returncode != 0:
        pytest.skip("Docker daemon is unavailable")
    userns_mode = agentcontainer.docker_userns_mode(security.stdout)
    if userns_mode not in {"rootful", "rootless"}:
        pytest.skip(f"private bind-mount ID mapping is unsupported: {userns_mode}")
    image = os.environ.get("AVRONE_TEST_DOCKER_IMAGE", "python:3.12-slim")
    if subprocess.run([docker, "image", "inspect", image], capture_output=True, timeout=15, check=False).returncode != 0:
        pytest.skip(f"required integration image is not locally available: {image}")

    workspace = tmp_path / "workspace"
    agent_id = "tamper-" + uuid.uuid4().hex[:8]
    home = agentfs.agent_dir(workspace, agent_id)
    node = "tamper-test-" + uuid.uuid4().hex[:8]
    name = agentcontainer.container_name(node, agent_id)
    owner_args = agentcontainer.mount_user_args(home, userns_mode)
    argv = agentcontainer.persistent_run_argv(
        name, home, image, allow_network=False, agent_id=agent_id, userns_mode=userns_mode
    )
    image_index = argv.index(image)
    argv[image_index:image_index] = ["-v", f"{workspace.resolve()}:/workspace-extra"]
    started = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
    assert started.returncode == 0, started.stderr

    async def exec_fn(args, timeout):
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
        return SimpleNamespace(exit_code=result.returncode, stdout=result.stdout, stderr=result.stderr)

    pool = agentcontainer.AgentContainerPool(
        exec_fn, image, False, node=node, idle=60, userns_mode=userns_mode
    )
    try:
        with pytest.raises(agentcontainer.ForeignContainer, match="unverified mounts or security settings"):
            awaitable_run(pool.ensure(home))
        inspect = subprocess.run(
            [docker, "inspect", "--format", "{{.State.Running}}", name],
            capture_output=True, text=True, timeout=15, check=False,
        )
        assert inspect.returncode == 0 and inspect.stdout.strip() == "true"
        assert not pool.homes
    finally:
        subprocess.run([docker, "rm", "-f", name], capture_output=True, text=True, timeout=20, check=False)


def awaitable_run(coroutine):
    return asyncio.run(coroutine)

