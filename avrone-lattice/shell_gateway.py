#!/usr/bin/env python3
"""Shell gateway: allowlisted command execution with audit trail and auto-fix."""
from __future__ import annotations
import subprocess, time, json, re, shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Dict, Any, Optional

DEFAULT_ALLOWLIST = [
    r"^ls(\\s|$)", r"^cat\\s+", r"^head\\s+", r"^tail\\s+", r"^grep\\s+",
    r"^find\\s+", r"^python3?\\s+", r"^pip3?\\s+install", r"^npm\\s+install",
    r"^git(\\s|$)", r"^curl\\s+", r"^wget\\s+", r"^mkdir(\\s|$)", r"^cp(\\s|$)",
    r"^mv(\\s|$)", r"^rm(\\s+-r?f?\\s+)", r"^chmod(\\s+$)", r"^systemctl(\\s|$)",
    r"^docker(\\s|$)", r"^pytest(\\s|$)", r"^bash\\s+-c", r"^sh\\s+-c",
]

DENYLIST = [r"rm\\s+-rf\\s+/", r"mkfs", r"dd\\s+if=", r":(){ :|:& };:"]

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
    fix_applied: str = ""

class ShellGateway:
    """Enable shell access for agents with safety rails and self-healing."""
    def __init__(self, allowlist: List[str] = None, workdir: Path = Path("/tmp/avrone-lattice")):
        self.allow = [re.compile(p) for p in (allowlist or DEFAULT_ALLOWLIST)]
        self.deny = [re.compile(p) for p in DENYLIST]
        self.workdir = workdir
        self.audit: List[AuditEntry] = []
        self.fix_strategies: Dict[str, Any] = {
            "ModuleNotFoundError": self._fix_missing_module,
            "PermissionError": self._fix_permission,
            "Address already in use": self._fix_port_conflict,
            "command not found": self._fix_missing_binary,
        }

    def execute(self, agent: str, cmd: str, timeout: int = 60) -> AuditEntry:
        entry = AuditEntry(t=time.time(), agent=agent, cmd=cmd, allowed=False)
        for d in self.deny:
            if d.search(cmd):
                entry.stderr = "BLOCKED by denylist"; self.audit.append(entry); return entry
        if not any(a.search(cmd) for a in self.allow):
            entry.stderr = "BLOCKED: not on allowlist"; self.audit.append(entry); return entry
        entry.allowed = True
        try:
            r = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                               timeout=timeout, cwd=self.workdir)
            entry.exit_code, entry.stdout, entry.stderr = r.returncode, r.stdout, r.stderr
        except subprocess.TimeoutExpired:
            entry.stderr = "TIMEOUT"; entry.exit_code = -1
        # auto-fix loop
        if entry.exit_code != 0:
            for sig, fixer in self.fix_strategies.items():
                if sig in (entry.stderr or ""):
                    fix_cmd = fixer(entry)
                    if fix_cmd:
                        entry.auto_fixed = True; entry.fix_applied = fix_cmd
                        try:
                            r2 = subprocess.run(fix_cmd, shell=True, capture_output=True,
                                                text=True, timeout=timeout, cwd=self.workdir)
                            entry.stdout += "\n[AUTO-FIX] " + r2.stdout
                            entry.exit_code = r2.returncode
                        except Exception as e:
                            entry.stderr += f"\n[AUTO-FIX FAILED] {e}"
                    break
        self.audit.append(entry)
        return entry

    def _fix_missing_module(self, e: AuditEntry) -> str:
        mod = re.search(r"ModuleNotFoundError: No module named '([^']+)'", e.stderr or "")
        return f"pip3 install {mod.group(1)}" if mod else ""
    def _fix_permission(self, e: AuditEntry) -> str:
        return f"chmod -R u+rwX {self.workdir}"
    def _fix_port_conflict(self, e: AuditEntry) -> str:
        return "fuser -k $(lsof -t -i:$(grep -oP 'port \\K[0-9]+' <<< '%s')) 2>/dev/null || true" % e.cmd
    def _fix_missing_binary(self, e: AuditEntry) -> str:
        return ""

    def audit_log(self) -> str:
        return "\n".join(f"[{time.strftime('%H:%M:%S', time.localtime(a.t))}] "
                         f"{a.agent} allowed={a.allowed} rc={a.exit_code} "
                         f"fix={a.auto_fixed} :: {a.cmd[:100]}" for a in self.audit[-50:])
