"""Sovereign OS: the environment agents live and work in.

On launch AVRONE establishes this environment first (workspace, runner,
health check) so hard requests never fail on a missing sandbox. Commands run
in a Docker container when Docker is available (the "VM environment"),
otherwise in a local subprocess confined to the workspace directory.
"""
from __future__ import annotations

import asyncio
import math
import os
import sys
import re
import signal
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import agentcontainer, agentfs
from .config import Settings


# round 67: the old pattern knew CSI, OSC and a few two-byte escapes only, so tput sgr0's "\x1b(B",
# DECSC/DECRC "\x1b7"/"\x1b8", keypad "\x1b=", the 8-bit CSI U+009B and a trailing lone ESC
# reached the transcript (and any terminal that renders it) raw, and a DCS/APC string (sixel,
# tmux passthrough) lost only its introducer, leaving its payload as junk text. ECMA-48 in full:
_ANSI_RE = re.compile(
    r"(?:\x1b[PX^_]|[\x90\x98\x9e\x9f])(?:[^\x1b\x9c]*(?:\x1b\\|\x9c)|[^\x1b\x9c\n]*)"  # DCS/SOS/PM/APC
    #   string; one never terminated is dropped to its line end only, so it can't eat the error below
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"                                # CSI (7- and 8-bit)
    r"|(?:\x1b\]|\x9d)[^\x07\x1b\x9c\n]*(?:\x07|\x1b\\|\x9c)?"            # OSC (to BEL/ST, or line end)
    r"|\x1b[ -/]+[0-~]"                                                # nF: charset "(B", "#8", "%G"
    r"|\x1b[0-~]"                                                      # Fp/Fe/Fs: "7", "8", "=", "c"
    r"|\x1b[ -/]*(?![ -~])"                                             # a lone/cut-off ESC (+ partial nF)
    r"|[\x80-\x9f]")                                                    # any other C1 control (a lone 8-bit CSI)
_SIGNALS = {int(v): v.name for v in signal.Signals}
OUTPUT_HEAD_BYTES = 1024 * 1024   # per stream, kept in memory from the start ...
OUTPUT_TAIL_BYTES = 256 * 1024    # ... plus the last 256 KB; the middle is counted, not kept
CMD_ECHO_MAX = 400


def _pipe_grace() -> float:
    # round 85: "nan" was min(10, nan) = 10 s of grace; blank/quoted/fullwidth handled by env_num
    from .config import env_num
    v = env_num("AVRONE_SHELL_PIPE_GRACE")
    return 0.5 if v is None else max(0.0, min(10.0, v))


def clean_output(s: str) -> str:
    """Terminal noise out, content in: ANSI colour/cursor codes dropped, and a line redrawn with
    carriage returns (pip/npm/curl progress bars) collapsed to what the terminal finally showed."""
    if not s:
        return s
    s = _ANSI_RE.sub("", s).replace("\r\n", "\n")
    if "\r" in s:
        s = "\n".join(seg.rstrip("\r").rsplit("\r", 1)[-1] for seg in s.split("\n"))
        # round 67: collapsing a redrawn line can join the halves of an escape ("\x1b\r[m")
        s = _ANSI_RE.sub("", s)
    return s


def _head_tail(s: str, budget: int) -> str:
    """Keep the start and the end of `s` (errors and summaries live at the end)."""
    if len(s) <= budget:
        return s
    marker = "\n...[{} chars cut]...\n"
    room = budget - len(marker.format(len(s)))
    if room < 40:
        return s[:max(0, budget)]
    head = room * 2 // 5
    tail = room - head
    return s[:head] + marker.format(len(s) - head - tail) + s[len(s) - tail:]


MAX_COMMAND_TIMEOUT_S = 24 * 3600
DEFAULT_COMMAND_TIMEOUT_S = 120


def _norm_timeout(t: Any, default: Any = None) -> int | float:
    """A usable timeout in seconds. Before: 10**400 or "5" raised AFTER the process was spawned
    (the child and its pipe readers leaked), inf meant never time out, NaN/negative/tiny values
    killed the command at once and reported it as a TIMEOUT."""
    for v in (t, default, DEFAULT_COMMAND_TIMEOUT_S):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        try:
            f = float(v)
        except OverflowError:
            return MAX_COMMAND_TIMEOUT_S
        if math.isnan(f) or f <= 0:
            continue
        f = min(f, float(MAX_COMMAND_TIMEOUT_S))
        return int(f) if f.is_integer() else f  # "timed out after 5s", as before
    return DEFAULT_COMMAND_TIMEOUT_S


def exit_label(code: int, timed_out: bool = False) -> str:
    if not isinstance(code, int) or isinstance(code, bool):
        code = -1
    if timed_out:
        return f"exit {code} TIMEOUT"
    if code < -1 and -code in _SIGNALS:
        return f"exit {code} {_SIGNALS[-code]}"
    if 128 < code < 160 and code - 128 in _SIGNALS:
        name = _SIGNALS[code - 128]
        hint = ", often out of memory" if name == "SIGKILL" else ""
        return f"exit {code} = killed by {name}{hint}"
    return f"exit {code}"


async def _reap(proc) -> None:
    """Kill a child (and, when it leads its own session, its whole process group: `cmd &`
    grandchildren included) that may already have exited, then wait for it. Never raises."""
    pid = getattr(proc, "pid", None)
    if isinstance(pid, int) and getattr(proc, "_avrone_pgroup", False):
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    try:
        await proc.wait()
    except Exception:  # noqa: BLE001 - reaping is best effort
        pass



def _surrogate_at(argv: list[str]) -> str | None:
    """'U+D800 at position N of argument K' for the first lone surrogate in argv, else None."""
    for k, a in enumerate(argv):
        for i, ch in enumerate(a):
            if 0xD800 <= ord(ch) <= 0xDFFF:
                return f"U+{ord(ch):04X} at position {i}"
    return None


def _escape_surrogates(text: str) -> str:
    return "".join(f"\\u{ord(c):04x}" if 0xD800 <= ord(c) <= 0xDFFF else c for c in text)

class _Capture:
    """Bounded reader for one pipe: head + rolling tail, middle counted. A command that prints
    forever (`yes`, a chatty server) can no longer grow the server's memory without limit."""

    def __init__(self) -> None:
        self.head = bytearray()
        self.tail = bytearray()
        self.total = 0

    def feed(self, chunk: bytes) -> None:
        self.total += len(chunk)
        room = OUTPUT_HEAD_BYTES - len(self.head)
        if room > 0:
            self.head += chunk[:room]
            chunk = chunk[room:]
        if chunk:
            self.tail += chunk
            if len(self.tail) > OUTPUT_TAIL_BYTES:
                del self.tail[:len(self.tail) - OUTPUT_TAIL_BYTES]

    def text(self) -> str:
        cut = self.total - len(self.head) - len(self.tail)
        if cut <= 0:
            return (bytes(self.head) + bytes(self.tail)).decode(errors="replace")
        return (self.head.decode(errors="replace") + f"\n...[{cut} bytes of output not kept]...\n"
                + self.tail.decode(errors="replace"))


async def _exited(proc) -> None:
    """Wait for the process itself to exit. `proc.wait()` also waits for its pipes to close, so
    `server &` (a grandchild holding stdout) used to stall every command until the timeout."""
    delay = 0.005
    while proc.returncode is None:
        await asyncio.sleep(delay)
        delay = min(delay * 2, 0.05)


async def _pump(stream, cap: _Capture) -> None:
    if stream is None:
        return
    while True:
        chunk = await stream.read(65536)
        if not chunk:
            return
        cap.feed(chunk)


@dataclass
class CommandResult:
    cmd: str
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False

    def text(self, limit: int = 6000) -> str:
        """Model-facing view: the command echo is clipped (a heredoc can't eat the budget),
        terminal noise is cleaned, and when it must cut it keeps the head and the tail of each
        stream with stderr guaranteed a share, since the error is usually at the end."""
        try:  # a negative limit used to return the whole text uncut
            limit = max(0, int(limit))
        except OverflowError:  # inf: no cut
            limit = sys.maxsize
        except (TypeError, ValueError):
            limit = 6000
        cmd = self.cmd if len(self.cmd) <= CMD_ECHO_MAX else (
            self.cmd[:CMD_ECHO_MAX - 60] + f" ...[command clipped, {len(self.cmd)} chars]")
        label = exit_label(self.exit_code, self.timed_out)
        if self.exit_code == 125 and not self.timed_out and ("Error response from daemon" in self.stderr
                                                             or self.stderr.startswith("docker:")):
            label += " = docker failed before the command ran"
        header = f"$ {cmd}\n[{label}]\n"
        out, err = clean_output(self.stdout), clean_output(self.stderr)
        err_block = ("\n[stderr]\n" + err) if err else ""
        full = header + out + err_block
        if len(full) <= limit:
            return full
        budget = limit - len(header)
        if budget < 200:  # tiny limits: plain head cut, as before
            return full[:limit] + "\n...[truncated]"
        err_b = min(len(err_block), budget // 3) if err_block else 0
        out_b = budget - err_b
        if len(out) < out_b:
            err_b += out_b - len(out)
            out_b = len(out)
        body = _head_tail(out, out_b)
        if err_block:
            body += "\n[stderr]\n" + _head_tail(err, max(0, err_b - len("\n[stderr]\n")))
        return (header + body)[:limit] + "\n...[truncated]"


class Runner:
    kind = "base"

    def __init__(self, settings: Settings):
        self.s = settings
        self.workspace: Path = settings.workspace

    async def start(self) -> None: ...
    async def stop(self) -> None: ...

    async def run(self, cmd: str, timeout: int | None = None, cwd: Path | None = None) -> CommandResult:
        raise NotImplementedError

    def _agent_cwd(self, cwd: Path | None) -> Path | None:
        """Validate a per-agent cwd: it must be one confined workspace/agents/<id> dir."""
        if cwd is None:
            return None
        if not agentfs.is_agent_dir(self.workspace, cwd):
            raise agentfs.AgentFSError(f"cwd {cwd} is not a confined agent dir under the workspace")
        return Path(cwd).resolve()

    def agent_env(self, agent_cwd: Path, in_container: str | None = None) -> dict[str, str]:
        return {"AVRONE_AGENT_DIR": in_container or str(agent_cwd),
                "AVRONE_SHARED_WORKSPACE": agentfs.CONTAINER_WORKSPACE if in_container else str(self.workspace.resolve())}

    async def _exec(self, argv: list[str], cmd: str, timeout: int, cwd: Path | None = None,
                    env: dict[str, str] | None = None) -> CommandResult:
        timeout = _norm_timeout(timeout, getattr(self.s, "command_timeout", None))
        if any("\x00" in a for a in argv):
            return CommandResult(cmd.replace("\x00", "\\0"), -1, "", "refused: command contains a NUL byte")
        if _surrogate_at(argv) is not None:
            bad = _surrogate_at([cmd]) or _surrogate_at(argv)
            # round 127: a lone UTF-16 surrogate (valid JSON "\ud800") used to fail inside exec with
            # "could not start command: UnicodeEncodeError: 'utf-8' codec can't encode ..." and the
            # result echoed the raw surrogate back into the transcript
            return CommandResult(_escape_surrogates(cmd), -1, "",
                                 f"refused: command contains a lone UTF-16 surrogate ({bad}), which is not "
                                 "valid text. Remove or replace that character and run it again.")
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, cwd=str(cwd) if cwd else None, env={**os.environ, **env} if env else None,
                stdin=asyncio.subprocess.DEVNULL,  # never read (or hang on) the server's own stdin
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                start_new_session=True)  # own process group: timeout/cancel kills `cmd &` children too
        except (OSError, ValueError) as e:  # E2BIG, missing cwd/binary, bad env: a result, not a crash
            return CommandResult(cmd, -1, "", f"could not start command: {type(e).__name__}: {e}"[:500])
        proc._avrone_pgroup = True
        cap_out, cap_err = _Capture(), _Capture()
        readers = [asyncio.ensure_future(_pump(proc.stdout, cap_out)),
                   asyncio.ensure_future(_pump(proc.stderr, cap_err))]
        note = ""
        try:
            try:
                await asyncio.wait_for(_exited(proc), timeout=timeout)
            except asyncio.TimeoutError:
                await _reap(proc)
                await asyncio.wait(readers, timeout=1.0)
                for t in readers:
                    t.cancel()
                err = cap_err.text()
                err = (err + "\n" if err and not err.endswith("\n") else err) + f"command timed out after {timeout}s"
                return CommandResult(cmd, -1, cap_out.text(), err, timed_out=True)
            # the command exited; a background child (`server &`) may still hold the pipes open.
            # Give the readers a moment, then return instead of waiting for that child forever.
            _done, pending = await asyncio.wait(readers, timeout=_pipe_grace())
            if pending:
                for t in pending:
                    t.cancel()
                tr = getattr(proc, "_transport", None)
                if tr is not None:  # release our pipe ends now instead of leaking them to GC
                    try:
                        tr.close()
                    except Exception:  # noqa: BLE001
                        pass
                note = ("\n[note: a background process still holds the output pipe; "
                        "redirect its output to a file (cmd > log 2>&1 &) to see it]")
        except asyncio.CancelledError:
            # a cancelled run (evolve_cancel, client gone, squad shutdown) must not leave the child running
            for t in readers:
                t.cancel()
            await asyncio.shield(_reap(proc))
            raise
        err = cap_err.text() + note if (cap_err.total or note) else ""
        return CommandResult(cmd, proc.returncode or 0, cap_out.text(), err.lstrip("\n") if not cap_err.total else err)


class LocalRunner(Runner):
    kind = "local"

    async def start(self) -> None:
        self.workspace.mkdir(parents=True, exist_ok=True)

    async def run(self, cmd: str, timeout: int | None = None, cwd: Path | None = None) -> CommandResult:
        agent_cwd = self._agent_cwd(cwd)
        if agent_cwd is None:  # non-agent command: unchanged, runs at the workspace root
            return await self._exec(["bash", "-lc", cmd], cmd, timeout or self.s.command_timeout, cwd=self.workspace)
        return await self._exec(["bash", "-lc", cmd], cmd, timeout or self.s.command_timeout, cwd=agent_cwd,
                                env=self.agent_env(agent_cwd))


class DockerRunner(Runner):
    """One long-lived container per AVRONE instance; workspace is bind-mounted at /workspace."""
    kind = "docker"

    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.container = f"avrone-env-{uuid.uuid4().hex[:8]}"
        self.agent_pool: agentcontainer.AgentContainerPool | None = None  # AVRONE_AGENT_CONTAINER=persistent
        self.userns_mode = "unknown"  # set only by the daemon SecurityOptions probe in start()
        self.restarts = 0
        # Restart fence (round 66): N commands that hit the dead shared container at once each ran
        # `docker rm -f` + `docker run --name <same>`; later removers deleted the container an
        # earlier one had just started, and overlapping runs hit a name conflict, so most of them
        # failed. One restart per generation; the rest wait on the lock and just retry.
        self._restart_lock = asyncio.Lock()
        self._gen = 0

    def _pool(self) -> agentcontainer.AgentContainerPool:
        if self.agent_pool is None:
            async def _run(argv: list[str], timeout: int) -> CommandResult:
                return await self._exec(argv, " ".join(argv), timeout)
            self.agent_pool = agentcontainer.AgentContainerPool(
                _run, self.s.docker_image, getattr(self.s, "agent_allow_network", False),
                userns_mode=self.userns_mode,
            )
        return self.agent_pool

    async def start(self) -> None:
        # Private bind mounts are meaningful only when the daemon runs on this host. A remote
        # Docker context would interpret workspace paths and numeric UIDs on another machine.
        try:
            context_argv = agentcontainer.docker_context_probe_argv()
        except (TypeError, ValueError):
            context_argv = []
        if not context_argv:
            endpoint = ""
        elif context_argv is None:
            endpoint = os.environ.get("DOCKER_HOST", "").strip()
        else:
            context = await self._exec(context_argv, "docker context selection", 30)
            if getattr(context, "exit_code", 1) != 0:
                endpoint = ""
            elif os.environ.get("DOCKER_CONTEXT", "").strip():
                endpoint = agentcontainer.parse_docker_context_endpoint(context.stdout)
            else:
                context_name = agentcontainer.parse_docker_context_name(context.stdout)
                if context_name:
                    inspected = await self._exec(
                        agentcontainer.docker_context_inspect_argv(context_name),
                        "docker context endpoint", 30,
                    )
                    endpoint = (
                        agentcontainer.parse_docker_context_endpoint(inspected.stdout)
                        if getattr(inspected, "exit_code", 1) == 0 else ""
                    )
                else:
                    endpoint = ""
        if not agentcontainer.docker_endpoint_is_local(endpoint):
            self.userns_mode = "unknown"
            raise RuntimeError(
                "Could not start Docker sandbox: a verified local Docker endpoint is required "
                "for private host bind mounts; remote or unknown Docker endpoints are refused"
            )
        # Bind-mount permissions depend on Docker's UID map. Probe before creating any agent
        # containers; unknown/remapped modes are denied by mount_user_args instead of widening
        # host directory permissions or restoring DAC-bypass capabilities.
        probe = await self._exec(
            ["docker", "info", "--format", "{{json .SecurityOptions}}"],
            "docker info security options", 30,
        )
        self.userns_mode = (
            agentcontainer.docker_userns_mode(probe.stdout)
            if getattr(probe, "exit_code", 1) == 0 else "unknown"
        )
        if self.agent_pool is not None:
            # A test/adapter may have materialized the pool before start(); never leave it
            # using the constructor's unprobed mode after the daemon's authoritative probe.
            self.agent_pool.userns_mode = self.userns_mode
        self.workspace.mkdir(parents=True, exist_ok=True)
        try:
            mount = agentfs.bind_args(self.workspace, "/workspace")
            image = agentcontainer.check_image(self.s.docker_image)  # round 60: "--privileged" was a flag
        except (agentfs.AgentFSError, ValueError) as e:
            raise RuntimeError(f"Could not start environment container: {e}") from None
        argv = ["docker", "run", "-d", "--rm", "--name", self.container, *mount, "-w", "/workspace"]
        if not self.s.allow_network:
            argv += ["--network", "none"]
        argv += [image, "sleep", "infinity"]
        res = await self._exec(argv, " ".join(argv), 300)
        if res.exit_code != 0:
            raise RuntimeError(f"Could not start environment container: {res.stderr}")

    async def stop(self) -> None:
        if self.agent_pool is not None:
            await self.agent_pool.close()
        await self._exec(["docker", "rm", "-f", self.container], "docker rm", 30)

    def exec_argv(self, cmd: str, agent_cwd: Path | None = None, timeout: float | None = None,
                  run_name: str | None = None) -> list[str]:
        """argv for one command. Agent commands run in their own dir.

        Default: `docker exec -w /workspace/agents/<id>` in the shared container (the agent dir
        is the same host dir via the /workspace bind mount). With AVRONE_AGENT_DOCKER_ISOLATE=1:
        a throwaway `docker run --rm` that mounts ONLY that agent dir, as `-v <dir>:/agent`.
        With `timeout`, the command carries its own in-container deadline (agentcontainer.GUARD);
        `run_name` names the throwaway container so a timed-out one can be removed."""
        tail = agentcontainer.launcher(cmd, timeout)
        if agent_cwd is None:
            return ["docker", "exec", self.container, *tail]
        if agentfs.docker_isolate():
            mnt = agentfs.CONTAINER_AGENT_MOUNT
            argv = ["docker", "run", "--rm"]
            if run_name:
                argv += ["--name", run_name]
            argv += [
                *agentcontainer.mount_user_args(agent_cwd, self.userns_mode),
                *agentfs.agent_volume_args(agent_cwd), "-w", mnt,
                "-e", f"AVRONE_AGENT_DIR={mnt}", "-e", f"HOME={mnt}",
            ]
            # same hardening as the persistent agent home (cap_drop ALL, no-new-privileges,
            # mem/cpu/pids limits, --network none unless AVRONE_ALLOW_NETWORK)
            argv += agentcontainer.hardening_args(getattr(self.s, "agent_allow_network", False))
            return argv + [agentcontainer.check_image(self.s.docker_image), *tail]
        inner = agentfs.container_agent_path(self.workspace, agent_cwd)
        argv = ["docker", "exec", "-w", inner]
        for k, v in self.agent_env(agent_cwd, in_container=inner).items():
            argv += ["-e", f"{k}={v}"]
        return argv + [self.container, *tail]

    async def _remove(self, name: str) -> None:
        try:
            await self._exec(["docker", "rm", "-f", name], "docker rm", 30)
        except Exception:  # noqa: BLE001 - cleanup is best effort
            pass

    async def run_build(self, cmd: str, cwd: Path, timeout: int | None = None) -> CommandResult:
        """Run evolve/build code in a disposable container with only its worktree mounted."""
        requested = Path(cwd).absolute()
        try:
            data_evolve = (Path(self.s.data_dir) / "evolve").resolve(strict=True)
            real = requested.resolve(strict=True)
            valid_name = real.name.startswith("wt-") or real.name.startswith(".tmp-wt-")
            if (requested != real or real.parent != data_evolve or not valid_name
                    or not real.is_dir() or real.is_symlink() or data_evolve.is_symlink()):
                return CommandResult(cmd, -1, "", "refused: build path is not a confined evolve worktree")
            mount = agentfs.bind_args(real, str(real))
            image = agentcontainer.check_image(self.s.docker_image)
            user_args = agentcontainer.mount_user_args(real, self.userns_mode)
        except (OSError, RuntimeError, ValueError, agentfs.AgentFSError) as exc:
            return CommandResult(cmd, -1, "", f"refused: invalid build worktree ({type(exc).__name__})")
        t = _norm_timeout(timeout, self.s.command_timeout)
        name = f"avrone-build-{uuid.uuid4().hex[:12]}"
        argv = [
            "docker", "run", "--rm", "--name", name,
            *agentcontainer.hardening_args(getattr(self.s, "agent_allow_network", False)),
            *user_args,
            "--read-only", "--tmpfs", "/tmp:rw,nosuid,nodev,size=512m",
            *mount, "-w", str(real), "-e", "HOME=/tmp",
            "-e", f"AVRONE_AGENT_DIR={real}", image,
            *agentcontainer.launcher(cmd, t),
        ]
        try:
            res = await self._exec(argv, f"isolated build: {cmd[:300]}", t)
        except asyncio.CancelledError:
            await asyncio.shield(self._remove(name))
            raise
        if getattr(res, "timed_out", False):
            await self._remove(name)
        return res

    async def run(self, cmd: str, timeout: int | None = None, cwd: Path | None = None) -> CommandResult:
        agent_cwd = self._agent_cwd(cwd)
        t = _norm_timeout(timeout, self.s.command_timeout)
        if agent_cwd is not None and agentcontainer.container_mode() == "persistent":
            # long-lived per-agent home container (only the agent dir mounted at /agent), reused
            pool = self._pool()
            name = await pool.ensure(agent_cwd)
            pool.begin(name)  # round 60: a busy home is never idle-reaped mid-command
            try:
                res = await self._exec(agentcontainer.exec_argv(name, cmd, t), cmd, t)
            finally:
                pool.end(name)
            if agentcontainer.container_gone(res, name):  # the home died under us: recreate once
                await pool.forget(name)
                self.restarts += 1
                name = await pool.ensure(agent_cwd)
                pool.begin(name)
                try:
                    res = await self._exec(agentcontainer.exec_argv(name, cmd, t), cmd, t)
                finally:
                    pool.end(name)
            return res
        if agent_cwd is not None and agentfs.docker_isolate():
            run_name = f"avrone-run-{uuid.uuid4().hex[:12]}"
            try:
                res = await self._exec(self.exec_argv(cmd, agent_cwd, t, run_name), cmd, t)
            except asyncio.CancelledError:
                await asyncio.shield(self._remove(run_name))
                raise
            if getattr(res, "timed_out", False):  # killing the docker client leaves a --rm container running
                await self._remove(run_name)
            return res
        gen = self._gen
        res = await self._exec(self.exec_argv(cmd, agent_cwd, t), cmd, t)
        if agentcontainer.container_gone(res, self.container):
            # the shared environment container died (daemon restart, OOM): bring it back once
            async with self._restart_lock:
                if self._gen == gen:  # nobody restarted it since this command was sent
                    self.restarts += 1
                    await self._remove(self.container)
                    try:
                        await self.start()
                    except Exception as e:  # noqa: BLE001
                        res.stderr = (res.stderr.rstrip("\n")
                                      + f"\n[could not restart the environment container: {e}]")[:2000]
                        return res
                    self._gen += 1
            res = await self._exec(self.exec_argv(cmd, agent_cwd, t), cmd, t)
        return res


async def establish(settings: Settings) -> Runner:
    """Pick and boot the runner, then health-check it.

    Auto mode is sandbox-only: it requires a working Docker runner and never degrades to
    LocalRunner, because LocalRunner executes commands with the daemon's host OS identity.
    Host execution remains available only when the operator explicitly selects AVRONE_RUNNER=local.
    """
    requested = settings.runner
    choice = requested
    if choice == "auto":
        if not shutil.which("docker"):
            raise RuntimeError(
                "Docker sandbox is unavailable; refusing unsafe LocalRunner fallback. "
                "Install and start Docker, or set AVRONE_RUNNER=local explicitly to accept "
                "host execution (not isolated)."
            )
        choice = "docker"
    if choice not in {"docker", "local"}:
        raise RuntimeError(
            f"Unsupported AVRONE_RUNNER={requested!r}; choose auto, docker, or local"
        )

    runner: Runner = DockerRunner(settings) if choice == "docker" else LocalRunner(settings)
    try:
        await runner.start()
    except Exception:
        # A runner can fail after partially creating resources. Cleanup is best-effort; never
        # replace the original startup error and never silently change execution boundaries.
        try:
            await runner.stop()
        except Exception:  # noqa: BLE001
            pass
        raise

    check = await runner.run("echo ready", timeout=60)
    if check.exit_code != 0:
        try:
            await runner.stop()
        except Exception:  # noqa: BLE001
            pass
        message = f"Environment health check failed: {check.text()}"
        if requested == "auto":
            message += "; refusing unsafe LocalRunner fallback"
        raise RuntimeError(message)
    return runner
