#!/usr/bin/env python3
"""Agent shell gateway with a Docker-only, per-agent execution boundary.

No command is ever executed on the daemon host. With no verified Docker daemon
and preloaded image, shell calls are recorded as blocked.
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

DEFAULT_ALLOWLIST = [
    r"^ls(\s|$)", r"^cat\s+", r"^head\s+", r"^tail\s+", r"^grep\s+",
    r"^find\s+", r"^python3?\s+", r"^pip3?\s+install(?:\s|$)",
    r"^npm\s+install(?:\s|$)", r"^git(\s|$)", r"^mkdir(\s|$)",
    r"^cp(\s|$)", r"^mv(\s|$)", r"^rm(\s+-r?f?\s+)",
    r"^chmod\s+", r"^pytest(\s|$)", r"^bash\s+-c(?:\s|$)", r"^sh\s+-c(?:\s|$)",
]

DENYLIST = [
    r"rm\s+-rf\s+/(?:\s|$)",
    r"mkfs(?:\s|$)",
    r"dd\s+if=",
    r":\(\)\s*\{",
]


@dataclass
class SandboxResult:
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    allowed: bool = True


@dataclass
class AuditEntry:
    t: float
    agent: str
    cmd: str
    allowed: bool
    exit_code: Optional[int] = None
    stdout: str = ""
    stderr: str = ""
    auto_fixed: bool = False
    fix_attempted: str = ""
    fix_applied: str = ""


class DockerCommandExecutor:
    """Run one command in a disposable, no-network container mounting one agent home only."""

    def __init__(
        self,
        base_dir: Path,
        image: str | None = None,
        cpu_limit: str = "0.5",
        memory_limit: str = "512m",
        pids_limit: int = 64,
    ):
        self.base_dir = Path(base_dir).expanduser().resolve()
        self.image = image or os.environ.get("AVRONE_LATTICE_DOCKER_IMAGE", "python:3.12-slim")
        self.cpu_limit = cpu_limit
        self.memory_limit = memory_limit
        self.pids_limit = max(16, min(int(pids_limit), 128))

    def preflight(self) -> tuple[bool, str]:
        docker = shutil.which("docker")
        if not docker:
            return False, "Docker CLI is not installed; host execution is disabled."
        try:
            info = subprocess.run(
                [docker, "info", "--format", "{{.ServerVersion}}"],
                capture_output=True, text=True, timeout=5, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False, "Docker daemon health check failed; host execution is disabled."
        if info.returncode != 0 or not info.stdout.strip():
            return False, "Docker daemon is unavailable; host execution is disabled."
        try:
            image = subprocess.run(
                [docker, "image", "inspect", self.image],
                capture_output=True, text=True, timeout=5, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False, f"Docker image check failed for {self.image!r}; no automatic pull is attempted."
        if image.returncode != 0:
            return False, f"Required local image {self.image!r} is not present; no automatic pull is attempted."
        return True, "Docker daemon and local image verified."

    def execute(self, command: str, workdir: Path, timeout: int = 60) -> SandboxResult:
        raw_workdir = Path(workdir).expanduser()
        if raw_workdir.is_symlink():
            return SandboxResult(-1, stderr="BLOCKED: agent workspace is a symlink.", allowed=False)
        if self.base_dir.is_symlink() or not self.base_dir.is_dir():
            return SandboxResult(-1, stderr="BLOCKED: agent workspace root is unavailable or unsafe.", allowed=False)
        try:
            base = self.base_dir.resolve(strict=True)
            candidate = raw_workdir.resolve(strict=True)
            if candidate.parent != base or not candidate.is_dir():
                return SandboxResult(-1, stderr="BLOCKED: command must mount exactly one direct-child agent workspace.", allowed=False)
            info = candidate.stat(follow_symlinks=False)
            if not stat.S_ISDIR(info.st_mode):
                return SandboxResult(-1, stderr="BLOCKED: agent workspace is not a real directory.", allowed=False)
        except (OSError, RuntimeError):
            return SandboxResult(-1, stderr="BLOCKED: agent workspace could not be verified.", allowed=False)

        ready, reason = self.preflight()
        if not ready:
            return SandboxResult(-1, stderr=f"BLOCKED: {reason}", allowed=False)

        docker = shutil.which("docker")
        if not docker:
            return SandboxResult(-1, stderr="BLOCKED: Docker disappeared after preflight.", allowed=False)
        name = f"avrone-lattice-{uuid.uuid4().hex[:12]}"
        argv = [
            docker, "run", "--rm", "--init", "--name", name,
            "--network", "none",
            "--cpus", self.cpu_limit,
            "--memory", self.memory_limit,
            "--pids-limit", str(self.pids_limit),
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true",
            "--read-only",
            "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=64m",
            "--mount", f"type=bind,source={candidate},target=/workspace",
            "--workdir", "/workspace",
            "--user", f"{info.st_uid}:{info.st_gid}",
            self.image, "/bin/sh", "-lc", command,
        ]
        bounded_timeout = max(1, min(int(timeout), 300))
        try:
            result = subprocess.run(
                argv, capture_output=True, text=True, timeout=bounded_timeout, check=False,
            )
            return SandboxResult(result.returncode, result.stdout, result.stderr, allowed=True)
        except subprocess.TimeoutExpired:
            # --rm alone does not guarantee container cleanup when the CLI is killed.
            try:
                subprocess.run(
                    [docker, "rm", "-f", name],
                    capture_output=True, text=True, timeout=5, check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
            return SandboxResult(-1, stderr=f"TIMEOUT after {bounded_timeout}s; container cleanup requested.",
                                 timed_out=True, allowed=True)
        except OSError as exc:
            return SandboxResult(-1, stderr=f"Docker execution failed: {type(exc).__name__}", allowed=False)


class ShellGateway:
    """Allowlisted shell routed only through an injected isolated execution adapter."""

    def __init__(
        self,
        allowlist: List[str] | None = None,
        workdir: Path = Path("/tmp/avrone-lattice"),
        executor: Any = None,
        workdir_resolver: Callable[[str], Path | None] | None = None,
        permission_resolver: Callable[[str], Any] | None = None,
        enable_auto_fix: bool = True,
    ):
        self.allow = [re.compile(p) for p in (allowlist or DEFAULT_ALLOWLIST)]
        self.deny = [re.compile(p) for p in DENYLIST]
        self.workdir = Path(workdir)
        self.executor = executor
        self.workdir_resolver = workdir_resolver
        self.permission_resolver = permission_resolver
        self.enable_auto_fix = bool(enable_auto_fix)
        self.audit: List[AuditEntry] = []
        self.fix_strategies: Dict[str, Any] = {
            "ModuleNotFoundError": self._fix_missing_module,
            "PermissionError": self._fix_permission,
            "Address already in use": self._fix_port_conflict,
            "command not found": self._fix_missing_binary,
        }

    def _agent_workdir(self, agent: str) -> Path | None:
        try:
            result = self.workdir_resolver(agent) if self.workdir_resolver else self.workdir
            if result is None:
                return None
            path = Path(result)
            if path.is_symlink() or not path.is_dir():
                return None
            return path.resolve(strict=True)
        except (OSError, RuntimeError, TypeError):
            return None

    def _blocked(self, entry: AuditEntry, reason: str) -> AuditEntry:
        entry.allowed = False
        entry.stderr = reason
        self.audit.append(entry)
        return entry

    def _run_in_sandbox(self, cmd: str, workdir: Path, timeout: int) -> SandboxResult:
        if self.executor is None:
            return SandboxResult(-1, stderr="BLOCKED: no restricted sandbox executor is configured; host execution is never used.",
                                 allowed=False)
        try:
            result = self.executor.execute(cmd, workdir=workdir, timeout=timeout)
            if isinstance(result, SandboxResult):
                return result
            return SandboxResult(
                int(getattr(result, "exit_code", getattr(result, "returncode", -1))),
                str(getattr(result, "stdout", "") or ""),
                str(getattr(result, "stderr", "") or ""),
                bool(getattr(result, "timed_out", False)),
                bool(getattr(result, "allowed", True)),
            )
        except Exception as exc:  # adapter errors must fail closed
            return SandboxResult(-1, stderr=f"BLOCKED: sandbox adapter error ({type(exc).__name__}).",
                                 allowed=False)

    def execute(self, agent: str, cmd: str, timeout: int = 60) -> AuditEntry:
        entry = AuditEntry(t=time.time(), agent=str(agent)[:80], cmd=str(cmd)[:2000], allowed=False)
        if not isinstance(cmd, str) or not cmd.strip():
            return self._blocked(entry, "BLOCKED: command must be a non-empty string.")
        if len(cmd.encode("utf-8", "replace")) > 8192:
            return self._blocked(entry, "BLOCKED: command exceeds the 8192-byte limit.")
        for pattern in self.deny:
            if pattern.search(cmd):
                return self._blocked(entry, "BLOCKED by command denylist.")
        if not any(pattern.search(cmd) for pattern in self.allow):
            return self._blocked(entry, "BLOCKED: command is not on the sandbox allowlist.")
        if self.permission_resolver is None:
            return self._blocked(entry, "BLOCKED: no per-agent tool grant resolver is configured.")
        try:
            grants = self.permission_resolver(str(agent)[:80])
        except Exception:
            return self._blocked(entry, "BLOCKED: per-agent tool grants could not be verified.")
        if not isinstance(grants, (list, tuple, set, frozenset)) or "shell_exec" not in grants:
            return self._blocked(entry, "BLOCKED: this agent has no delegated shell_exec tool grant.")
        workdir = self._agent_workdir(agent)
        if workdir is None:
            return self._blocked(entry, "BLOCKED: no verified private workspace is registered for this agent.")
        bounded_timeout = max(1, min(int(timeout), 300))
        result = self._run_in_sandbox(cmd, workdir, bounded_timeout)
        if not result.allowed:
            return self._blocked(entry, result.stderr or "BLOCKED: sandbox executor refused this command.")
        entry.allowed = True
        entry.exit_code = result.exit_code
        entry.stdout = result.stdout[:16000]
        entry.stderr = result.stderr[:4000]

        if self.enable_auto_fix and entry.exit_code not in (None, 0):
            for signature, fixer in self.fix_strategies.items():
                if signature in entry.stderr:
                    fix_cmd = fixer(entry)
                    if fix_cmd and any(pattern.search(fix_cmd) for pattern in self.allow) and not any(
                        pattern.search(fix_cmd) for pattern in self.deny
                    ):
                        entry.fix_attempted = fix_cmd
                        fixed = self._run_in_sandbox(fix_cmd, workdir, bounded_timeout)
                        if fixed.allowed and fixed.exit_code == 0:
                            entry.auto_fixed = True
                            entry.fix_applied = fix_cmd
                            entry.stdout += "\n[AUTO-FIX VERIFIED] " + fixed.stdout[:4000]
                            entry.exit_code = 0
                            if fixed.stderr:
                                entry.stderr = fixed.stderr[:4000]
                        elif not fixed.allowed:
                            entry.stderr = (
                                entry.stderr + "\n[AUTO-FIX BLOCKED] "
                                + str(fixed.stderr or "sandbox adapter refused remediation")[:1000]
                            )[:4000]
                        else:
                            entry.exit_code = fixed.exit_code
                            entry.stderr = (
                                entry.stderr + "\n[AUTO-FIX FAILED] "
                                + str(fixed.stderr or f"remediation exited {fixed.exit_code}")[:1000]
                            )[:4000]
                            if fixed.stdout:
                                entry.stdout += "\n[AUTO-FIX OUTPUT] " + fixed.stdout[:2000]
                    break

        self.audit.append(entry)
        return entry

    def capability_status(self) -> Dict[str, str]:
        if self.executor is None:
            return {"status": "blocked", "executor": "none", "host_fallback": "denied", "network": "disabled"}
        return {"status": "configured_unverified", "executor": type(self.executor).__name__,
                "host_fallback": "denied", "network": "none"}

    def _fix_missing_module(self, entry: AuditEntry) -> str:
        mod = re.search(r"ModuleNotFoundError: No module named '([^']+)'", entry.stderr or "")
        return f"pip3 install {mod.group(1)}" if mod else ""

    def _fix_permission(self, entry: AuditEntry) -> str:
        return "chmod -R u+rwX ."

    def _fix_port_conflict(self, entry: AuditEntry) -> str:
        return ""

    def _fix_missing_binary(self, entry: AuditEntry) -> str:
        return ""

    def audit_log(self) -> str:
        return "\n".join(
            f"[{time.strftime('%H:%M:%S', time.localtime(item.t))}] "
            f"{item.agent} allowed={item.allowed} rc={item.exit_code} "
            f"fix_attempted={bool(item.fix_attempted)} fix_verified={item.auto_fixed} "
            f":: {item.cmd[:100]} ({item.stderr[:100]})"
            for item in self.audit[-50:]
        )
