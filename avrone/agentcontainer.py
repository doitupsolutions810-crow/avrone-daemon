"""Persistent, per-agent containers ("agent homes") for the Docker runner.

    AVRONE_AGENT_CONTAINER   off | persistent   (default persistent)

With ``persistent`` and the Docker runner active, every agent that runs a command gets ONE
long-lived, named container

    avrone-agent-<node>-<agent_id>

that mounts ONLY that agent's own dir (``workspace/agents/<id>``) at ``/agent``. It is created
lazily on the agent's first command, reused for every later command and run (state in /agent and
the container's own filesystem survive between commands), and reaped (``docker rm -f``) once it
has been idle for AVRONE_AGENT_IDLE_SECS. It is hardened like a throwaway sandbox:

    --cap-drop ALL  --security-opt no-new-privileges  --pids-limit 512
    --memory <AVRONE_AGENT_MEM_MB>m (default 512)   --cpus <AVRONE_AGENT_CPUS> (default 1.0)
    --network none unless AVRONE_ALLOW_NETWORK

Every docker argv is built by a PURE function here (``persistent_run_argv`` / ``exec_argv`` /
``inspect_argv`` / ``rm_argv``) so it is unit-testable without Docker. ``AgentContainerPool``
drives them through an injected async ``exec`` callable and an injected clock.

Set AVRONE_AGENT_CONTAINER=off to keep the legacy shared-container behaviour (or use
AVRONE_AGENT_DOCKER_ISOLATE=1 for an isolated container per command).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import stat
import socket
from urllib.parse import urlsplit
import unicodedata
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping

from . import agentfs, textsafe


def _text(v: Any) -> str:
    """A docker result field as text. Round 73: bytes went through str(), so b"" became "b''" (not
    empty) and container_gone never fired for a byte-returning exec_fn."""
    if isinstance(v, (bytes, bytearray)):
        return bytes(v).decode("utf-8", "replace")
    return "" if v is None else str(v)

DEFAULT_MEM_MB, MIN_MEM_MB, MAX_MEM_MB = 512, 64, 65536
DEFAULT_CPUS, MIN_CPUS, MAX_CPUS = 1.0, 0.1, 64.0
DEFAULT_IDLE_SECS, MIN_IDLE_SECS = 600.0, 5.0
PIDS_LIMIT = 512
NAME_PREFIX = "avrone-agent"
_NAME_BAD = re.compile(r"[^a-z0-9_.-]+")


def container_mode() -> str:
    """'persistent' or 'off' (anything unrecognised is off: fails closed to v0.16 behaviour)."""
    from .config import switch_word
    v = switch_word(os.environ.get("AVRONE_AGENT_CONTAINER"), "persistent")
    return "persistent" if v == "persistent" else "off"


def _num(name: str, default: float, lo: float, hi: float) -> float:
    from .config import env_num  # round 86: '"2"' was the default, fullwidth digits counted
    raw = env_num(name)
    v = default if raw is None else raw
    if v != v or v <= 0:  # NaN / non-positive
        v = default
    return max(lo, min(hi, v))


def _clamp_num(v: Any, default: Any, lo: float, hi: float, cast: Callable[[float], Any]) -> Any:
    """An explicit mem/cpu value: NaN, 0, negative, junk or huge used to reach docker verbatim
    ("--cpus nan", "--memory 0m" = unlimited, OverflowError on inf)."""
    if isinstance(v, bool):  # round 73: True read as 1.0 (the minimum), not "use the default"
        return default
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return default
    if f != f or f <= 0:
        return default
    return cast(max(lo, min(hi, f)))


def mem_mb() -> int:
    return int(_num("AVRONE_AGENT_MEM_MB", DEFAULT_MEM_MB, MIN_MEM_MB, MAX_MEM_MB))


def cpus() -> float:
    return round(_num("AVRONE_AGENT_CPUS", DEFAULT_CPUS, MIN_CPUS, MAX_CPUS), 2)


def idle_secs() -> float:
    return _num("AVRONE_AGENT_IDLE_SECS", DEFAULT_IDLE_SECS, MIN_IDLE_SECS, 7 * 86400.0)


def local_node_id() -> str:
    # round 89: NFKC first, so a fullwidth "ＭＡＣ１" is "mac1" rather than collapsing to "node"
    raw = (os.environ.get("AVRONE_NODE_ID") or "").strip() or socket.gethostname()
    raw = unicodedata.normalize("NFKC", raw)
    return _NAME_BAD.sub("-", raw.lower()).strip("-.")[:40] or "node"


def container_name(node: str, agent_id: str) -> str:
    """Docker-safe, deterministic name for one agent's home container."""
    n = _NAME_BAD.sub("-", str(node).lower()).strip("-.")[:40] or "node"
    return f"{NAME_PREFIX}-{n}-{agentfs.sanitize_agent_id(agent_id)}"


DOCKER_CONTEXT_FORMAT = "{{json .Endpoints.docker.Host}}"


def docker_context_probe_argv(env: Mapping[str, str] | None = None) -> list[str] | None:
    """Return the first context probe, or None when DOCKER_HOST is the active override.

    Docker precedence: DOCKER_CONTEXT overrides DOCKER_HOST. Without either override, first
    resolve the persisted current context name with docker context show.
    """
    source = os.environ if env is None else env
    context = str(source.get("DOCKER_CONTEXT", "") or "").strip()
    host = str(source.get("DOCKER_HOST", "") or "").strip()
    if context:
        return docker_context_inspect_argv(context)
    if host:
        return None
    return ["docker", "context", "show"]


def docker_context_inspect_argv(context: str) -> list[str]:
    """Inspect one explicit context name using a scalar endpoint formatter."""
    name = str(context or "").strip()
    if (not name or len(name) > 128
            or any(ord(char) < 32 or ord(char) == 127 for char in name)):
        raise ValueError("invalid Docker context name")
    return ["docker", "context", "inspect", name, "--format", DOCKER_CONTEXT_FORMAT]


def parse_docker_context_name(stdout: Any) -> str:
    """Accept exactly one bounded context name from docker context show."""
    if isinstance(stdout, (bytes, bytearray)):
        raw = bytes(stdout).decode("utf-8", "replace")
    else:
        raw = str(stdout or "")
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if len(lines) != 1:
        return ""
    name = lines[0]
    if (len(name) > 128 or any(ord(char) < 32 or ord(char) == 127 for char in name)):
        return ""
    return name


def parse_docker_context_endpoint(stdout: Any) -> str:
    """Extract a Docker context endpoint from the JSON string emitted by context inspect."""
    if isinstance(stdout, (bytes, bytearray)):
        raw = bytes(stdout).decode("utf-8", "replace")
    else:
        raw = str(stdout or "")
    try:
        endpoint = json.loads(raw)
    except (TypeError, ValueError):
        endpoint = raw.strip()
    return endpoint.strip() if isinstance(endpoint, str) else ""


def docker_endpoint_is_local(endpoint: Any) -> bool:
    """Only allow local Unix sockets and Windows named pipes for bind-mount isolation.

    Remote TCP/SSH/HTTP contexts execute the Docker daemon on another machine, where local
    workspace paths and UID/GID values do not describe the daemon host.
    """
    if (not isinstance(endpoint, str) or not endpoint or len(endpoint) > 4096
            or any(ord(char) < 32 or ord(char) == 127 for char in endpoint)):
        return False
    try:
        parsed = urlsplit(endpoint.strip())
    except ValueError:
        return False
    if parsed.scheme == "unix":
        return not parsed.netloc and parsed.path.startswith("/") and not parsed.query and not parsed.fragment
    if parsed.scheme == "npipe":
        return not parsed.netloc and parsed.path.startswith("//") and not parsed.query and not parsed.fragment
    return False


def docker_userns_mode(security_options: Any) -> str:
    """Classify Docker's SecurityOptions without guessing on malformed daemon output."""
    if isinstance(security_options, str):
        try:
            security_options = json.loads(security_options)
        except (TypeError, ValueError):
            return "unknown"
    if (not isinstance(security_options, list) or not security_options
            or not all(isinstance(x, str) for x in security_options)):
        return "unknown"
    joined = " ".join(x.lower() for x in security_options)
    has_rootless = "rootless" in joined
    has_userns = "userns" in joined
    if has_rootless and has_userns:
        return "unknown"
    if has_rootless:
        return "rootless"
    if has_userns:
        return "remapped"
    return "rootful"


def mount_user_args(host_dir: Path, userns_mode: str = "unknown") -> list[str]:
    """Run as the bind-mounted directory owner without granting DAC-bypass capabilities.

    Rootless Docker maps container UID 0 to the invoking host user, so explicitly use 0:0
    even when the image declares another USER. Standard rootful Docker uses the host directory's
    numeric owner. User-namespace remapping and unknown daemon modes are refused because their ID
    maps cannot safely be inferred here.
    """
    mode = str(userns_mode or "unknown").strip().lower()
    if mode not in {"rootful", "rootless"}:
        raise agentfs.AgentFSError("Docker user-namespace mode is not verified for private bind mounts")
    try:
        info = Path(host_dir).lstat()
    except OSError:
        raise agentfs.AgentFSError("private bind mount directory cannot be inspected") from None
    if not stat.S_ISDIR(info.st_mode):
        raise agentfs.AgentFSError("private bind mount target must be a real directory")
    if mode == "rootless":
        # UID 0 inside rootless Docker maps to the daemon's host UID. A private directory
        # owned by anyone else cannot be reached without changing the mount permissions.
        if info.st_uid != os.getuid():
            raise agentfs.AgentFSError("rootless Docker cannot access a private directory owned by another UID")
        return ["--user", "0:0"]
    uid, gid = info.st_uid, info.st_gid
    if isinstance(uid, bool) or isinstance(gid, bool) or uid < 0 or gid < 0:
        raise agentfs.AgentFSError("private bind mount owner identity is invalid")
    return ["--user", f"{uid}:{gid}"]


def hardening_args(allow_network: bool, mem: int | None = None, cpu: float | None = None) -> list[str]:
    """Flags every agent home container runs with (no capabilities, no privilege escalation,
    bounded memory/cpu/pids, no network unless allowed)."""
    args = ["--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--pids-limit", str(PIDS_LIMIT),
            "--memory", f"{mem_mb() if mem is None else _clamp_num(mem, mem_mb(), MIN_MEM_MB, MAX_MEM_MB, int)}m",
            "--cpus", str(cpus() if cpu is None else _clamp_num(cpu, cpus(), MIN_CPUS, MAX_CPUS, lambda v: round(v, 2)))]
    if not allow_network:
        args += ["--network", "none"]
    return args


_IMAGE_OK = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/:@+-]{0,511}\Z")


def check_image(image: Any) -> str:
    """The image reference, or ValueError. Round 60: the image is the first positional argument
    of `docker run`, so AVRONE_DOCKER_IMAGE="--privileged" (or "-v=/:/host") was parsed as an
    option: the home ran privileged with image "sleep". A reference starts with a letter or digit
    and holds only name/tag/digest characters (no spaces, controls or leading '-')."""
    s = image if isinstance(image, str) else ""
    if not _IMAGE_OK.match(s):
        raise ValueError(f"invalid docker image reference {str(image)[:80]!r}: it must start with a letter or "
                         "digit and contain only letters, digits and ._/:@+-")
    return s


def persistent_run_argv(name: str, host_dir: Path, image: str, allow_network: bool,
                        mem: int | None = None, cpu: float | None = None, agent_id: str = "",
                        userns_mode: str = "unknown") -> list[str]:
    """`docker run -d` for a long-lived agent home: ONLY the agent dir is mounted, at /agent."""
    image = check_image(image)
    mnt = agentfs.CONTAINER_AGENT_MOUNT
    labels = ["--label", "avrone.agent-home=1"]
    if agent_id:
        labels += ["--label", f"avrone.agent={agentfs.sanitize_agent_id(agent_id)}"]
    return ["docker", "run", "-d", "--name", name, *labels,
            *hardening_args(allow_network, mem, cpu),
            *mount_user_args(host_dir, userns_mode), *agentfs.agent_volume_args(host_dir),
            "--entrypoint", "sleep",
            "-w", mnt, "-e", f"AVRONE_AGENT_DIR={mnt}", "-e", f"HOME={mnt}",
            image, "infinity"]


# In-container launcher. `docker exec`/`docker run` clients that we kill on a timeout do NOT kill
# the process inside the container, so the command enforces its own deadline there: `timeout -s
# KILL` when the image has a timeout that understands that syntax (GNU, busybox >= 1.30; probed,
# so an old busybox just runs without it), a couple of seconds after the client gives up. It also
# runs images with no bash (alpine, busybox) under sh instead of failing with exit 127.
# Called as: sh -c GUARD <deadline-secs> <cmd>   ($0 = deadline, $1 = cmd)
GUARD = ('t=$0; c=$1; if command -v bash >/dev/null 2>&1; then i=bash; f=-lc; else i=sh; f=-c; fi; '
         'if [ "$t" -gt 0 ] 2>/dev/null && command -v timeout >/dev/null 2>&1 '
         '&& timeout -s KILL 5 true >/dev/null 2>&1; then exec timeout -s KILL "$t" "$i" "$f" "$c"; fi; '
         'exec "$i" "$f" "$c"')
DEADLINE_SLACK = 2
MAX_GUARD_SECS = 7 * 86400


def launcher(cmd: str, timeout: float | None = None) -> list[str]:
    """Tail of a docker argv that runs `cmd`. With no timeout: the historical `bash -lc cmd`."""
    if timeout is None:
        return ["bash", "-lc", cmd]
    try:
        secs = int(min(float(timeout), MAX_GUARD_SECS))  # inf / 10**400 raised OverflowError here
    except (TypeError, ValueError, OverflowError):
        secs = 0
    return ["sh", "-c", GUARD, str(max(0, secs) + DEADLINE_SLACK if secs > 0 else 0), cmd]


MAX_DOCKER_INSPECT_CHARS = 1_000_000


_DEAD_RE = re.compile(r"Error(?: response from daemon)?:\s*(?:No such container|[Cc]ontainer \S+ is "
                      r"(?:not running|paused|restarting))")


def inspect_container_missing(res: Any) -> bool:
    """True only for an explicit Docker no-such-object response.

    Never treat permission, transport, daemon, or malformed inspect errors as proof that a
    container is absent; callers must fail closed instead of removing/replacing an unknown home.
    """
    code = getattr(res, "exit_code", 0)
    err = _text(getattr(res, "stderr", ""))
    return code in (1, 125) and bool(
        re.search(r"\bNo such (?:object|container)\b", err, re.IGNORECASE)
    )


def container_gone(res: Any, name: str) -> bool:
    """True when docker refused to run the command because the container is gone or stopped
    (daemon restart, OOM kill, someone ran `docker rm`). The command never started, so a retry
    after recreating the container cannot run it twice."""
    err = _text(getattr(res, "stderr", ""))
    return (getattr(res, "exit_code", 0) in (1, 125, 126) and not _text(getattr(res, "stdout", "")).strip()
            and bool(_DEAD_RE.search(err)))


def exec_argv(name: str, cmd: str, timeout: float | None = None) -> list[str]:
    mnt = agentfs.CONTAINER_AGENT_MOUNT
    return ["docker", "exec", "-w", mnt, "-e", f"AVRONE_AGENT_DIR={mnt}", name, *launcher(cmd, timeout)]


def inspect_argv(name: str) -> list[str]:
    # Full inspect data is required before adopting a running home. A matching /agent mount
    # alone does not prove that the container has no extra host mounts or elevated privileges.
    return ["docker", "inspect", "--format", "{{json .}}", name]


def parse_inspect_details(stdout: Any) -> tuple[bool, str, str]:
    """Return running state, /agent host source and configured container user."""
    if isinstance(stdout, (bytes, bytearray)):
        stdout = bytes(stdout).decode("utf-8", "replace")
    # Split on newline only: valid POSIX paths can contain Unicode line separators.
    text = str(stdout or "").strip().split("\n")
    first = text[0] if text else ""
    state, sep, rest = first.partition("|")
    if not sep:
        return state.strip().lower() == "true", "", ""
    if rest.startswith("|"):
        # Rootless containers use the image default user (UID 0 mapped to the daemon user).
        return state.strip().lower() == "true", rest[1:].strip(), ""
    if not rest.startswith("/"):
        configured_user, user_sep, src = rest.partition("|")
        if user_sep:
            return state.strip().lower() == "true", src.strip(), configured_user.strip()
    # Compatibility with legacy output: the mount source is an absolute host path and may
    # itself contain literal pipe characters.
    return state.strip().lower() == "true", rest.strip(), ""


def parse_inspect(stdout: Any) -> tuple[bool, str]:
    """Backward-compatible two-field view of the inspected container."""
    running, src, _user = parse_inspect_details(stdout)
    return running, src


def parse_inspect_contract(
    stdout: Any, *, image: str, agent_id: str, allow_network: bool
) -> tuple[bool, str, str, bool]:
    """Return (running, /agent source, configured user, safe-to-adopt).

    A same-named container is not trusted just because it mounts the expected agent directory.
    We also verify the complete mount set, image, labels, HOME/cwd, dropped capabilities,
    no-new-privileges, network and namespace settings, and absence of devices/ports.
    """
    if isinstance(stdout, (bytes, bytearray)):
        if len(stdout) > MAX_DOCKER_INSPECT_CHARS:
            return False, "", "", False
        raw = bytes(stdout).decode("utf-8", "replace")
    else:
        raw = str(stdout or "")
        if len(raw) > MAX_DOCKER_INSPECT_CHARS:
            return False, "", "", False
    try:
        record = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        running, source, user = parse_inspect_details(raw)
        return running, source, user, False
    if not isinstance(record, dict):
        return False, "", "", False

    state = record.get("State")
    config = record.get("Config")
    host = record.get("HostConfig")
    mounts = record.get("Mounts")
    if not all(isinstance(x, dict) for x in (state, config, host)):
        return False, "", "", False
    if not isinstance(mounts, list):
        mounts = []
    user = config.get("User") if isinstance(config.get("User"), str) else ""
    source = ""
    agent_mounts = [
        item for item in mounts
        if isinstance(item, dict) and item.get("Destination") == agentfs.CONTAINER_AGENT_MOUNT
    ]
    if (len(agent_mounts) == 1 and agent_mounts[0].get("Type") == "bind"
            and isinstance(agent_mounts[0].get("Source"), str)):
        source = agent_mounts[0]["Source"]
    mount_ok = (
        len(mounts) == 1
        and len(agent_mounts) == 1
        and agent_mounts[0].get("Type") == "bind"
        and agent_mounts[0].get("RW") is True
        and agent_mounts[0].get("Propagation") == "rprivate"
    )

    labels = config.get("Labels")
    labels = labels if isinstance(labels, dict) else {}
    env = config.get("Env")
    env = env if isinstance(env, list) and all(isinstance(x, str) for x in env) else []
    security_options_raw = host.get("SecurityOpt")
    security_options_valid = (
        isinstance(security_options_raw, list)
        and all(isinstance(x, str) for x in security_options_raw)
    )
    security_options = (
        [x.lower() for x in security_options_raw] if security_options_valid else []
    )
    cap_drop = host.get("CapDrop")
    cap_add = host.get("CapAdd")
    devices = host.get("Devices")
    device_requests = host.get("DeviceRequests")
    ports = host.get("PortBindings")
    device_rules = host.get("DeviceCgroupRules")
    volumes_from = host.get("VolumesFrom")
    restart = host.get("RestartPolicy")
    restart_name = restart.get("Name", "") if isinstance(restart, dict) else None
    network_mode = str(host.get("NetworkMode", "") or "").lower()
    publish_all_ports = host.get("PublishAllPorts")
    no_publish_all_ports = publish_all_ports is False or publish_all_ports is None
    isolated_namespaces = all(
        str(host.get(key, "") or "").lower() in ("", "private")
        for key in ("PidMode", "IpcMode", "UTSMode", "CgroupnsMode")
    )
    def empty_list(value: Any) -> bool:
        return value is None or (isinstance(value, list) and value == [])

    def empty_mapping(value: Any) -> bool:
        return value is None or (isinstance(value, dict) and value == {})

    no_devices = (
        empty_list(devices)
        and empty_list(device_requests)
        and empty_mapping(ports)
        and empty_list(device_rules)
        and empty_list(volumes_from)
        and no_publish_all_ports
        and host.get("UsernsMode") in ("", None)
    )
    no_privilege_escalation = (
        len(security_options) == 1
        and security_options[0] in ("no-new-privileges", "no-new-privileges:true")
        and not any(
            x in ("seccomp=unconfined", "apparmor=unconfined", "label=disable")
            for x in security_options
        )
        and str(host.get("AppArmorProfile", "") or "").lower() != "unconfined"
        and str(host.get("Runtime", "") or "").lower() in ("", "runc")
    )
    memory_limit = host.get("Memory")
    memory_swap = host.get("MemorySwap", 0)
    oom_kill_disable = host.get("OomKillDisable", False)
    oom_score_adj = host.get("OomScoreAdj", 0)
    memory_swappiness = host.get("MemorySwappiness", -1)
    auto_remove = host.get("AutoRemove", False)
    nano_cpus = host.get("NanoCpus")
    pids_limit = host.get("PidsLimit")

    def bounded_positive_int(value: Any, maximum: int) -> bool:
        return (
            isinstance(value, int) and not isinstance(value, bool)
            and 0 < value <= maximum
        )

    resource_limits_ok = (
        bounded_positive_int(memory_limit, MAX_MEM_MB * 1024 * 1024)
        and memory_limit == mem_mb() * 1024 * 1024
        and isinstance(memory_swap, int) and not isinstance(memory_swap, bool)
        and memory_swap in (0, memory_limit * 2)
        and (oom_kill_disable is False or oom_kill_disable is None)
        and isinstance(oom_score_adj, int) and not isinstance(oom_score_adj, bool) and oom_score_adj == 0
        and isinstance(memory_swappiness, int) and not isinstance(memory_swappiness, bool) and memory_swappiness == -1
        and auto_remove is False
        and bounded_positive_int(nano_cpus, int(MAX_CPUS * 1_000_000_000))
        and nano_cpus == int(cpus() * 1_000_000_000)
        and bounded_positive_int(pids_limit, PIDS_LIMIT)
        and pids_limit == PIDS_LIMIT
    )

    def last_env_value(name: str) -> str | None:
        values = [item.partition("=")[2] for item in env if item.startswith(name + "=")]
        return values[-1] if values else None

    safe = bool(
        mount_ok
        and config.get("Image") == image
        and config.get("WorkingDir") == agentfs.CONTAINER_AGENT_MOUNT
        and config.get("Entrypoint") == ["sleep"]
        and config.get("Cmd") == ["infinity"]
        and labels.get("avrone.agent-home") == "1"
        and labels.get("avrone.agent") == agentfs.sanitize_agent_id(agent_id)
        and sum(item.startswith("AVRONE_AGENT_DIR=") for item in env) == 1
        and sum(item.startswith("HOME=") for item in env) == 1
        and last_env_value("AVRONE_AGENT_DIR") == agentfs.CONTAINER_AGENT_MOUNT
        and last_env_value("HOME") == agentfs.CONTAINER_AGENT_MOUNT
        and isinstance(cap_drop, list)
        and "ALL" in cap_drop
    )
    safe = bool(
        safe
        and not cap_add
        and host.get("Privileged") is False
        and security_options_valid
        and cap_drop == ["ALL"]
        and (cap_add is None or cap_add == [])
        and no_privilege_escalation
        and resource_limits_ok
        and (
            network_mode in {"bridge", "default"} if allow_network else network_mode == "none"
        )
        and isolated_namespaces
        and no_devices
        and restart_name in ("", "no")
    )
    return state.get("Running") is True, source, user, safe


class ForeignContainer(RuntimeError):
    """A container with this agent's name mounts some other directory."""


def rm_argv(name: str) -> list[str]:
    return ["docker", "rm", "-f", name]


def _same_dir(src: str, d: Path) -> bool:
    try:
        return Path(src).resolve() == Path(d).resolve()
    except (OSError, ValueError, RuntimeError):
        return src == str(d)


Exec = Callable[[list[str], int], Awaitable[Any]]  # (argv, timeout) -> CommandResult-like


@dataclass
class _Home:
    name: str
    agent_dir: Path
    last_used: float
    created: float = 0.0
    uses: int = 0
    active: int = 0  # commands running in it now (round 60): never reaped while > 0
    cleanup_pending: bool = False  # blocks new begin() calls while verified docker rm is in flight
    user: str = ""  # configured numeric UID:GID (empty for rootless Docker)
    extra: dict[str, Any] = field(default_factory=dict)


class AgentContainerPool:
    """Lazily creates, reuses and idle-reaps one container per agent dir."""

    def __init__(self, exec_fn: Exec, image: str, allow_network: bool, node: str | None = None,
                 clock: Callable[[], float] = time.monotonic, idle: float | None = None,
                 userns_mode: str = "unknown"):
        self._exec = exec_fn
        self.image = image
        self.allow_network = allow_network
        self.node = node or local_node_id()
        self.userns_mode = str(userns_mode or "unknown")
        self.clock = clock
        self._idle = idle
        self.homes: dict[str, _Home] = {}
        self._lock = asyncio.Lock()
        self.created = 0
        self.reaped = 0

    @property
    def idle_after(self) -> float:
        if self._idle is None:
            return idle_secs()
        try:
            v = float(self._idle)
        except (TypeError, ValueError, OverflowError):
            return idle_secs()
        # NaN never reaped anything (every comparison False); negative reaped on every call
        return idle_secs() if v != v or v < 0 else min(v, 7 * 86400.0)

    def run_argv(self, agent_dir: Path) -> list[str]:
        d = Path(agent_dir).resolve()
        return persistent_run_argv(container_name(self.node, d.name), d, self.image, self.allow_network,
                                   agent_id=d.name, userns_mode=self.userns_mode)

    async def ensure(self, agent_dir: Path) -> str:
        """Name of a running, freshly verified home container for `agent_dir`."""
        requested = Path(agent_dir)
        if requested.is_symlink() or requested.parent.is_symlink():
            raise agentfs.AgentFSError("agent home and its immediate parent must not be symlinks")
        if requested.parent.name != agentfs.AGENTS_SUBDIR:
            raise agentfs.AgentFSError("agent home must be a direct child of workspace/agents")
        if agentfs.sanitize_agent_id(requested.name) != requested.name:
            raise agentfs.AgentFSError("agent home path does not have a canonical agent ID")
        try:
            parent = requested.parent.resolve(strict=True)
            d = requested.resolve(strict=True)
        except (OSError, RuntimeError):
            raise agentfs.AgentFSError("agent home path cannot be resolved safely") from None
        if (d.parent != parent or not d.is_dir()
                or d.is_symlink()):
            raise agentfs.AgentFSError("agent home must be a real directory directly under workspace/agents")
        expected_user_args = mount_user_args(d, self.userns_mode)
        expected_user = expected_user_args[1] if expected_user_args else ""
        name = container_name(self.node, d.name)
        await self.reap_idle(skip=name)
        async with self._lock:
            now = self.clock()
            home = self.homes.get(name)
            if home is not None and home.agent_dir != d:
                raise ForeignContainer(
                    f"container {name} is the home of {str(home.agent_dir)!r}, not {str(d)!r}"
                )

            # Inspect on every ensure(), including cache hits. The in-memory cache must never
            # outlive the trust decision: another process may replace a same-named container or
            # change its security/resource profile while this pool is still alive.
            inspected = await self._exec(inspect_argv(name), 30)
            exists = getattr(inspected, "exit_code", 1) == 0
            if not exists and not inspect_container_missing(inspected):
                err = textsafe.escape(" ".join(_text(getattr(inspected, "stderr", "")).split()))[:240]
                raise RuntimeError(
                    f"could not verify agent container {name}; refusing to recreate an uninspectable home: {err}"
                )

            if exists:
                running, src, configured_user, safe_to_adopt = parse_inspect_contract(
                    getattr(inspected, "stdout", ""),
                    image=self.image,
                    agent_id=d.name,
                    allow_network=self.allow_network,
                )
                if not src:
                    raise ForeignContainer(f"container {name} has no verifiable /agent mount")
                if not _same_dir(src, d):
                    raise ForeignContainer(
                        f"container {name} mounts {src!r}, not {str(d)!r}: it belongs to "
                        "another workspace on this host; set AVRONE_NODE_ID to tell them apart"
                    )
                if not safe_to_adopt:
                    raise ForeignContainer(
                        f"container {name} has unverified mounts or security settings"
                    )
            else:
                running, configured_user = False, ""

            if home is not None and home.active > 0:
                if not running:
                    raise RuntimeError(
                        f"agent {d.name!r} container stopped while a command is active; "
                        "retry after the running command finishes"
                    )
                if configured_user != expected_user:
                    raise RuntimeError(
                        f"agent {d.name!r} directory ownership changed while its container is active; "
                        "retry after the running command finishes"
                    )

            if running and configured_user == expected_user:
                if home is None:
                    self.homes[name] = _Home(name, d, now, created=now, uses=1, user=expected_user)
                else:
                    home.last_used, home.uses = now, home.uses + 1
                    # The inspect result, not an old cached assumption, authorizes this reuse.
                    home.user = expected_user
                return name

            # A stopped but fully verified home, or a verified home with an old UID:GID, may be
            # replaced. A missing container is also safe to recreate, but only after the explicit
            # not-found response above. Never rm a foreign or uninspectable container.
            if exists:
                await self._exec(rm_argv(name), 30)
            self.homes.pop(name, None)
            res = await self._exec(self.run_argv(d), 300)
            if getattr(res, "exit_code", 1) != 0:
                err = textsafe.escape(" ".join(_text(getattr(res, "stderr", "")).split()))[:300]
                raise RuntimeError(f"could not start agent container {name}: {err}")
            self.created += 1
            self.homes[name] = _Home(name, d, now, created=now, uses=1, user=expected_user)
            return name

    def begin(self, name: str) -> None:
        """A command starts in `name`. Round 60: idleness was measured from ensure(), so a command
        running longer than AVRONE_AGENT_IDLE_SECS had its container rm -f'd under it as soon as
        any other agent called ensure() (the reaper saw it as idle). Pair with end()."""
        h = self.homes.get(name)
        if h is not None:
            if h.cleanup_pending:
                raise RuntimeError(
                    f"agent {h.agent_dir.name!r} home is being reaped; retry after cleanup finishes"
                )
            h.active += 1
            h.last_used = self.clock()

    def end(self, name: str) -> None:
        """The command started by begin() finished: idleness counts from now."""
        h = self.homes.get(name)
        if h is not None:
            h.active = max(0, h.active - 1)
            h.last_used = self.clock()

    async def forget(self, name: str) -> None:
        """Drop a home whose container died, so the next ensure() recreates it."""
        async with self._lock:
            self.homes.pop(name, None)

    async def _home_cleanup_status(self, home: _Home) -> str:
        """Freshly classify a cached name before cleanup: verified, missing, or unsafe."""
        try:
            inspected = await self._exec(inspect_argv(home.name), 30)
        except Exception:  # noqa: BLE001 - unknown state is never permission to rm
            return "uninspectable"
        if getattr(inspected, "exit_code", 1) != 0:
            return "missing" if inspect_container_missing(inspected) else "uninspectable"
        _running, source, _user, safe = parse_inspect_contract(
            getattr(inspected, "stdout", ""),
            image=self.image,
            agent_id=home.agent_dir.name,
            allow_network=self.allow_network,
        )
        if not source or not _same_dir(source, home.agent_dir) or not safe:
            return "unsafe"
        return "verified"

    async def reap_idle(self, now: float | None = None, skip: str = "") -> list[str]:
        """Remove idle home containers only after fresh mount/profile verification."""
        now = self.clock() if now is None else now
        limit = self.idle_after
        removed: list[str] = []
        # The stale decision, verification and rm are one critical section: ensure() cannot
        # hand out a home between the inspect and the removal.
        async with self._lock:
            stale = [
                h for name, h in self.homes.items()
                if name != skip and h.active <= 0 and now - h.last_used >= limit
            ]
            for home in stale:
                status = await self._home_cleanup_status(home)
                # begin() is synchronous and does not acquire the pool lock. Re-check it after
                # the inspect await so a command that started during inspection cannot be killed.
                if home.active > 0:
                    continue
                if status == "verified":
                    # Block synchronous begin() calls while docker rm is in flight. The lock
                    # protects async ensure(), but begin() intentionally stays await-free.
                    home.cleanup_pending = True
                    try:
                        result = await self._exec(rm_argv(home.name), 30)
                    except Exception:  # noqa: BLE001
                        home.cleanup_pending = False
                        continue
                    if getattr(result, "exit_code", 1) == 0:
                        self.homes.pop(home.name, None)
                        self.reaped += 1
                        removed.append(home.name)
                    elif not inspect_container_missing(result):
                        home.cleanup_pending = False
                        continue
                elif status == "uninspectable":
                    # Keep the cache entry so a transient daemon/permission failure can retry.
                    continue
                # Missing or unsafe/foreign: forget only the cache record, never rm the name.
                self.homes.pop(home.name, None)
        return removed

    async def close(self) -> None:
        """Remove only verified homes and block new commands throughout each cleanup attempt."""
        async with self._lock:  # no ensure() can re-adopt a home mid-removal
            homes = list(self.homes.values())
            for home in homes:
                if self.homes.get(home.name) is not home:
                    continue
                # Never stop a persistent home that still has an active command. Setting the
                # fence before checking prevents a new begin() from racing the decision.
                home.cleanup_pending = True
                if home.active > 0:
                    home.cleanup_pending = False
                    continue
                status = await self._home_cleanup_status(home)
                if status == "verified":
                    try:
                        result = await self._exec(rm_argv(home.name), 30)
                    except Exception:  # noqa: BLE001
                        home.cleanup_pending = False
                        continue
                    if getattr(result, "exit_code", 1) == 0 or inspect_container_missing(result):
                        self.homes.pop(home.name, None)
                    else:
                        home.cleanup_pending = False
                elif status in ("missing", "unsafe"):
                    self.homes.pop(home.name, None)
                else:
                    # A transient inspect failure is not permission to forget or remove a home.
                    home.cleanup_pending = False


    def state(self) -> dict[str, Any]:
        now = self.clock()
        return {"mode": "persistent", "node": self.node, "idle_secs": self.idle_after,
                "created": self.created, "reaped": self.reaped,
                "homes": {n: {"agent": h.agent_dir.name, "uses": h.uses, "active": h.active,
                              "idle_s": 0.0 if h.active else round(max(0.0, now - h.last_used), 1)}
                          for n, h in self.homes.items()}}
