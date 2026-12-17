"""Private activation entrypoint and launcher contract tests."""
from pathlib import Path
import os
import subprocess

ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT / "bin" / "avrone_master.sh"
ACTIVATE = ROOT / "bin" / "activate_avrone_runtime.sh"


def test_activation_scripts_have_valid_bash_syntax():
    for path in (MASTER, ACTIVATE):
        result = subprocess.run(
            ["bash", "-n", str(path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr


def test_master_launcher_has_no_source_patching_or_host_bypass():
    source = MASTER.read_text(encoding="utf-8")
    assert "sed -i" not in source
    assert "ALLOW_AGENT_EXECUTION=true" not in source
    assert 'AVRONE_RUNNER="${AVRONE_RUNNER:-docker}"' in source
    assert 'AVRONE_AGENT_HOST_EXECUTION="deny"' in source
    assert 'AVRONE_AGENT_ALLOW_NETWORK="${AVRONE_AGENT_ALLOW_NETWORK:-false}"' in source
    assert "per-agent destination allowlists unsupported" in source
    assert 'AVRONE_PUBLIC_ACCESS="loopback"' in source
    assert '"status": "running"' in source
    assert "Agent profile API did not respond" in source


def test_master_launcher_refuses_local_runner_before_launching_process():
    env = dict(os.environ)
    env["AVRONE_RUNNER"] = "local"
    result = subprocess.run(
        ["bash", str(MASTER)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode != 0
    assert "requires AVRONE_RUNNER=docker" in result.stderr
    assert "ALLOW_AGENT_EXECUTION" not in result.stdout + result.stderr


def test_activation_entrypoint_delegates_to_reviewed_launcher():
    source = ACTIVATE.read_text(encoding="utf-8")
    assert 'exec "$ROOT/bin/avrone_master.sh" "$@"' in source
    assert "ALLOW_AGENT_EXECUTION" not in source
    assert "sed -i" not in source
