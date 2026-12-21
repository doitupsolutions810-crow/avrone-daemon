"""Round 60: agent home containers (busy homes reaped, image flag injection, bytes inspect, cache)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from avrone import agentcontainer as C, agentfs


class R:
    def __init__(self, code=0, out="", err=""):
        self.exit_code, self.stdout, self.stderr = code, out, err


class Docker:
    """Fake Docker with an inspect record matching the hardened home contract."""

    def __init__(self, inspect_bytes=False):
        self.calls: list[list[str]] = []
        self.running: dict[str, str] = {}
        self.users: dict[str, str] = {}
        self.images: dict[str, str] = {}
        self.labels: dict[str, dict[str, str]] = {}
        self.envs: dict[str, list[str]] = {}
        self.networks: dict[str, str] = {}
        self.inspect_overrides: dict[str, dict] = {}
        self.inspect_bytes = inspect_bytes

    def inspect_record(self, name):
        return {
            "State": {"Running": True},
            "Config": {
                "Image": self.images.get(name, "python:3.12-slim"),
                "User": self.users.get(name, ""),
                "WorkingDir": "/agent",
                "Entrypoint": ["sleep"],
                "Cmd": ["infinity"],
                "Labels": self.labels.get(name, {
                    "avrone.agent-home": "1",
                    "avrone.agent": name.rsplit("-", 1)[-1],
                }),
                "Env": self.envs.get(name, ["AVRONE_AGENT_DIR=/agent", "HOME=/agent"]),
            },
            "HostConfig": {
                "Memory": C.mem_mb() * 1024 * 1024,
                "NanoCpus": int(C.cpus() * 1_000_000_000),
                "PidsLimit": C.PIDS_LIMIT,
                "SecurityOpt": ["no-new-privileges"],
                "CapDrop": ["ALL"],
                "CapAdd": [],
                "Privileged": False,
                "NetworkMode": self.networks.get(name, "none"),
                "PidMode": "",
                "IpcMode": "private",
                "UTSMode": "",
                "CgroupnsMode": "private",
                "Devices": [],
                "DeviceRequests": [],
                "PortBindings": {},
                "RestartPolicy": {"Name": "no"},
            },
            "Mounts": (
                [{"Type": "bind", "Source": self.running[name], "Destination": "/agent", "RW": True, "Propagation": "rprivate"}]
                if self.running.get(name) else []
            ),
        }

    async def __call__(self, argv, timeout):
        self.calls.append(list(argv))
        op = argv[1]
        if op == "inspect":
            name = argv[-1]
            if name not in self.running:
                return R(1, "", "Error: No such object")
            record = self.inspect_record(name)
            record.update(self.inspect_overrides.get(name, {}))
            out = json.dumps(record)
            return R(0, out.encode() if self.inspect_bytes else out)
        if op == "rm":
            name = argv[-1]
            self.running.pop(name, None)
            self.users.pop(name, None)
            self.images.pop(name, None)
            self.labels.pop(name, None)
            self.envs.pop(name, None)
            self.networks.pop(name, None)
            return R(0)
        if op == "run":
            name = argv[argv.index("--name") + 1]
            src = next(a for a in argv if a.endswith(":/agent") or "source=" in a)
            self.running[name] = src.rsplit(":/agent", 1)[0] if src.endswith(":/agent") else src
            self.users[name] = argv[argv.index("--user") + 1] if "--user" in argv else ""
            self.images[name] = argv[-2]
            self.labels[name] = {
                item.split("=", 1)[0]: item.split("=", 1)[1]
                for idx, item in enumerate(argv)
                if idx > 0 and argv[idx - 1] == "--label"
            }
            self.envs[name] = [
                argv[idx + 1] for idx, item in enumerate(argv[:-1]) if item == "-e"
            ]
            self.networks[name] = (
                "none" if "--network" in argv and argv[argv.index("--network") + 1] == "none"
                else "bridge"
            )
            return R(0, "id")
        return R(0)

    def rms(self, name):
        return sum(1 for c in self.calls if c[1] == "rm" and c[-1] == name)

    def runs(self):
        return sum(1 for c in self.calls if c[1] == "run")


@pytest.fixture
def ws(tmp_path):
    for n in ("a", "b", "c"):
        (tmp_path / "agents" / n).mkdir(parents=True)
    return tmp_path / "agents"


def pool(d, t, idle=10, **kw):
    kw.setdefault("userns_mode", "rootful")
    return C.AgentContainerPool(d, "python:3.12-slim", False, node="n", clock=lambda: t[0], idle=idle, **kw)


# ---- busy homes are never reaped ----------------------------------------------------------------

def test_busy_home_not_reaped_by_other_agent(ws):
    async def go():
        d, t = Docker(), [0.0]
        p = pool(d, t)
        na = await p.ensure(ws / "a")
        p.begin(na)  # a long command starts in a's home
        t[0] = 30.0
        await p.ensure(ws / "b")  # another agent's ensure runs the reaper
        assert d.rms(na) == 0  # active cached homes are never removed
        assert na in p.homes and na in d.running
        p.end(na)
        t[0] = 35.0
        await p.ensure(ws / "b")
        assert na in p.homes  # idle counts from end(): 5 s < 10 s
        t[0] = 46.0
        await p.ensure(ws / "b")
        assert na not in p.homes and d.rms(na) == 1
    asyncio.run(go())


def test_nested_begin_end(ws):
    async def go():
        d, t = Docker(), [0.0]
        p = pool(d, t)
        na = await p.ensure(ws / "a")
        p.begin(na)
        p.begin(na)
        p.end(na)
        t[0] = 100.0
        assert await p.reap_idle() == []
        p.end(na)
        t[0] = 111.0
        assert await p.reap_idle() == [na]
    asyncio.run(go())


def test_end_more_than_begin_and_unknown_names(ws):
    async def go():
        d, t = Docker(), [0.0]
        p = pool(d, t)
        na = await p.ensure(ws / "a")
        p.end(na)
        p.end(na)
        assert p.homes[na].active == 0
        p.begin("nope")
        p.end("nope")
        t[0] = 20.0
        assert await p.reap_idle() == [na]
    asyncio.run(go())


def test_state_shows_active_and_no_negative_idle(ws):
    async def go():
        d, t = Docker(), [50.0]
        p = pool(d, t)
        na = await p.ensure(ws / "a")
        p.begin(na)
        st = p.state()["homes"][na]
        assert st["active"] == 1 and st["idle_s"] == 0.0
        p.end(na)
        t[0] = 10.0  # clock went backwards
        assert p.state()["homes"][na]["idle_s"] == 0.0
    asyncio.run(go())


def test_close_removes_busy_homes(ws):
    async def go():
        d, t = Docker(), [0.0]
        p = pool(d, t)
        na = await p.ensure(ws / "a")
        p.begin(na)
        await p.close()
        assert p.homes == {} and na not in d.running
    asyncio.run(go())


def test_sovereign_wraps_exec_in_begin_end():
    src = Path(C.__file__).with_name("sovereign.py").read_text()
    i = src.index("pool.ensure(agent_cwd)")
    block = src[i:i + 1200]
    assert block.count("pool.begin(name)") == 2 and block.count("pool.end(name)") == 2
    assert block.count("finally:") == 2


# ---- the cache never hands a home to another dir -------------------------------------------------

def test_cached_home_other_dir_refused(ws, tmp_path):
    async def go():
        d, t = Docker(), [0.0]
        p = pool(d, t)
        na = await p.ensure(ws / "a")
        other = tmp_path / "elsewhere" / "agents" / "a"
        other.mkdir(parents=True)
        with pytest.raises(C.ForeignContainer):
            await p.ensure(other)
        assert p.homes[na].agent_dir == (ws / "a").resolve()
    asyncio.run(go())


def test_cached_home_same_dir_via_symlink_ok(ws, tmp_path):
    async def go():
        d, t = Docker(), [0.0]
        p = pool(d, t)
        na = await p.ensure(ws / "a")
        link = tmp_path / "lnk"
        link.symlink_to(ws / "a")
        assert await p.ensure(link) == na
        assert p.homes[na].uses == 2
    asyncio.run(go())


# ---- docker inspect output as bytes --------------------------------------------------------------

@pytest.mark.parametrize("raw,want", [
    (b"true|/x\n", (True, "/x")),
    (bytearray(b"false|/y"), (False, "/y")),
    (b"TRUE", (True, "")),
    (b"\xff\xfe|z", (False, "z")),
    (b"", (False, "")),
    (None, (False, "")),
    ("true|/a|b", (True, "/a|b")),
])
def test_parse_inspect_bytes(raw, want):
    assert C.parse_inspect(raw) == want


def test_running_home_with_bytes_inspect_is_adopted(ws):
    async def go():
        d, t = Docker(inspect_bytes=True), [0.0]
        p1 = pool(d, t)
        na = await p1.ensure(ws / "a")
        p2 = pool(d, t)  # fresh daemon process: no cache, the container is still running
        assert await p2.ensure(ws / "a") == na
        assert d.runs() == 1  # adopted, not rm -f'd and recreated
    asyncio.run(go())


def test_bytes_inspect_foreign_dir_detected(ws, tmp_path):
    async def go():
        d, t = Docker(inspect_bytes=True), [0.0]
        name = C.container_name("n", "a")
        d.running[name] = str(tmp_path / "other")
        with pytest.raises(C.ForeignContainer):
            await pool(d, t).ensure(ws / "a")
        assert name in d.running
    asyncio.run(go())


# ---- image reference cannot be an option ---------------------------------------------------------

@pytest.mark.parametrize("bad", ["--privileged", "-v=/:/host", "", " img", "img ", "a b", "img\n--privileged",
                                 "img\x00", None, 5, ["img"], "x" * 600, "-", ".img", "/img"])
def test_check_image_rejects(bad):
    with pytest.raises(ValueError):
        C.check_image(bad)


@pytest.mark.parametrize("ok", ["python:3.12-slim", "alpine", "localhost:5000/team/img:v1.2",
                                "ghcr.io/o/r@sha256:" + "a" * 64, "busybox:1.36.1-musl", "img_x.y"])
def test_check_image_accepts(ok):
    assert C.check_image(ok) == ok


def test_persistent_run_argv_refuses_flag_image(tmp_path):
    with pytest.raises(ValueError):
        C.persistent_run_argv("n", tmp_path, "--privileged", False)
    argv = C.persistent_run_argv("n", tmp_path, "alpine", False, userns_mode="rootful")
    assert argv[-2:] == ["alpine", "infinity"] and "--privileged" not in argv
    assert argv[argv.index("--entrypoint") + 1] == "sleep"


def test_pool_with_flag_image_never_runs_docker(ws):
    async def go():
        d, t = Docker(), [0.0]
        p = C.AgentContainerPool(d, "--privileged", False, node="n", clock=lambda: t[0], idle=10, userns_mode="rootful")
        with pytest.raises(ValueError):
            await p.ensure(ws / "a")
        assert d.runs() == 0 and p.homes == {}
    asyncio.run(go())


def test_sovereign_checks_image_everywhere():
    src = Path(C.__file__).with_name("sovereign.py").read_text()
    assert "[self.s.docker_image" not in src
    assert src.count("check_image(") >= 2


# ---- earlier guarantees --------------------------------------------------------------------------

def test_hardening_and_network_defaults(tmp_path):
    argv = C.persistent_run_argv("n", tmp_path, "alpine", False, mem=float("nan"), cpu=float("inf"), userns_mode="rootful")
    s = " ".join(argv)
    assert "--cap-drop ALL" in s and "--network none" in s and "no-new-privileges" in s
    assert "--cpus 64.0" in s and "nan" not in s


@pytest.mark.parametrize("to", [None, 0, -5, float("nan"), float("inf"), 10 ** 400, "x", 0.4, 30])
def test_launcher_never_raises(to):
    out = C.launcher("echo hi", to)
    assert out[-1] == "echo hi"


def test_container_name_safe():
    n = C.container_name("Évil Node!!", "../../Root")
    assert n.startswith("avrone-agent-") and "/" not in n and " " not in n
    assert C.container_name("", "") == "avrone-agent-node-agent"


def test_idle_after_odd_values(ws):
    for v, ok in ((float("nan"), None), (-1, None), (float("inf"), 7 * 86400.0), ("junk", None)):
        p = C.AgentContainerPool(Docker(), "alpine", False, node="n", idle=v)
        if ok is None:
            assert p.idle_after == C.idle_secs()
        else:
            assert p.idle_after == ok


def test_settings_default_direct_agent_egress_off(monkeypatch):
    monkeypatch.delenv("AVRONE_AGENT_ALLOW_NETWORK", raising=False)
    from avrone.config import Settings
    assert Settings().agent_allow_network is False

# ---- private bind-mount identity and Docker user namespaces ---------------------------------------

@pytest.mark.parametrize(
    "options,want",
    [
        ('["name=seccomp,profile=builtin","name=cgroupns"]', "rootful"),
        ('["name=rootless","name=seccomp"]', "rootless"),
        ('["name=userns","name=seccomp"]', "remapped"),
        ('["name=rootless","name=userns"]', "unknown"),
        ("not-json", "unknown"),
        ('{"not":"a list"}', "unknown"),
        ("[]", "unknown"),
    ],
)
def test_docker_userns_mode_classifies_without_guessing(options, want):
    assert C.docker_userns_mode(options) == want


def test_mount_user_args_uses_host_directory_owner(tmp_path):
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    owner = private.stat()
    assert C.mount_user_args(private, "rootful") == ["--user", f"{owner.st_uid}:{owner.st_gid}"]


def test_mount_user_args_rootless_uses_mapped_container_root(tmp_path):
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    assert C.mount_user_args(private, "rootless") == ["--user", "0:0"]


@pytest.mark.parametrize("mode", ["unknown", "remapped", "", None])
def test_mount_user_args_refuses_unverified_id_maps(tmp_path, mode):
    private = tmp_path / "private"
    private.mkdir()
    with pytest.raises(agentfs.AgentFSError, match="user-namespace mode is not verified"):
        C.mount_user_args(private, mode)


def test_mount_user_args_rejects_missing_symlink_and_non_directory(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    file = tmp_path / "file"
    file.write_text("not a directory", encoding="utf-8")
    with pytest.raises(agentfs.AgentFSError, match="real directory"):
        C.mount_user_args(link, "rootful")
    with pytest.raises(agentfs.AgentFSError, match="real directory"):
        C.mount_user_args(file, "rootful")
    with pytest.raises(agentfs.AgentFSError, match="cannot be inspected"):
        C.mount_user_args(tmp_path / "missing", "rootful")


def test_persistent_run_argv_keeps_mount_private_and_uses_owner_identity(tmp_path):
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    owner = private.stat()
    argv = C.persistent_run_argv("agent", private, "python:3.12-slim", False, agent_id="alpha", userns_mode="rootful")
    assert argv[argv.index("--user") + 1] == f"{owner.st_uid}:{owner.st_gid}"
    assert argv[argv.index("-e") + 1] == "AVRONE_AGENT_DIR=/agent"
    assert "HOME=/agent" in argv
    assert "--cap-drop" in argv and argv[argv.index("--cap-drop") + 1] == "ALL"
    assert "--network" in argv and argv[argv.index("--network") + 1] == "none"
    mounts = [item for item in argv if item.endswith(":/agent") or "target=/agent" in item]
    assert len(mounts) == 1


def test_parse_inspect_details_preserves_pipe_in_source_path():
    assert C.parse_inspect_details("true|1200:1300|/tmp/private|with-pipe") == (
        True, "/tmp/private|with-pipe", "1200:1300"
    )
    assert C.parse_inspect_details("true||/tmp/rootless") == (True, "/tmp/rootless", "")
    assert C.parse_inspect_details("true|/tmp/legacy|with-pipe") == (
        True, "/tmp/legacy|with-pipe", ""
    )


def test_existing_legacy_root_home_is_recreated_with_private_owner(ws):
    async def go():
        d, t = Docker(), [0.0]
        name = C.container_name("n", "a")
        d.running[name] = str((ws / "a").resolve())
        d.users[name] = ""  # older container was created with the image's root default
        d.images[name] = "python:3.12-slim"
        d.labels[name] = {"avrone.agent-home": "1", "avrone.agent": "a"}
        d.envs[name] = ["AVRONE_AGENT_DIR=/agent", "HOME=/agent"]
        d.networks[name] = "none"
        p = pool(d, t)
        assert await p.ensure(ws / "a") == name
        owner = (ws / "a").stat()
        assert d.users[name] == f"{owner.st_uid}:{owner.st_gid}"
        assert d.runs() == 1
        assert d.rms(name) == 1
    asyncio.run(go())


def test_unknown_userns_mode_refuses_before_inspect_or_container_mutation(ws):
    async def go():
        d, t = Docker(), [0.0]
        p = C.AgentContainerPool(d, "python:3.12-slim", False, node="n",
                                 clock=lambda: t[0], idle=10, userns_mode="unknown")
        with pytest.raises(agentfs.AgentFSError, match="user-namespace mode is not verified"):
            await p.ensure(ws / "a")
        assert d.calls == []
    asyncio.run(go())

def test_existing_container_without_mount_provenance_is_not_removed(ws):
    async def go():
        d, t = Docker(), [0.0]
        name = C.container_name("n", "a")
        d.running[name] = ""
        d.users[name] = ""
        d.images[name] = "python:3.12-slim"
        d.labels[name] = {"avrone.agent-home": "1", "avrone.agent": "a"}
        d.envs[name] = ["AVRONE_AGENT_DIR=/agent", "HOME=/agent"]
        with pytest.raises(C.ForeignContainer, match="no verifiable /agent mount"):
            await pool(d, t).ensure(ws / "a")
        assert d.rms(name) == 0 and d.runs() == 0
    asyncio.run(go())

def test_cached_home_is_recreated_when_private_directory_owner_changes(ws, monkeypatch):
    async def go():
        d, t = Docker(), [0.0]
        identity = {"value": "101:201"}
        monkeypatch.setattr(C, "mount_user_args", lambda _path, _mode="rootful": ["--user", identity["value"]])
        p = pool(d, t)
        name = await p.ensure(ws / "a")
        assert d.users[name] == "101:201" and p.homes[name].user == "101:201"
        identity["value"] = "102:202"
        assert await p.ensure(ws / "a") == name
        assert d.users[name] == "102:202" and p.homes[name].user == "102:202"
        assert d.runs() == 2
        assert d.rms(name) == 1  # only the verified old-owner container is removed
    asyncio.run(go())

def test_mount_user_args_rootless_refuses_directory_owned_by_another_uid(tmp_path, monkeypatch):
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    owner = private.stat()
    monkeypatch.setattr(C.os, "getuid", lambda: owner.st_uid + 1)
    with pytest.raises(agentfs.AgentFSError, match="owned by another UID"):
        C.mount_user_args(private, "rootless")

def test_owner_change_never_reaps_a_busy_agent_home(ws, monkeypatch):
    async def go():
        d, t = Docker(), [0.0]
        identity = {"value": "101:201"}
        monkeypatch.setattr(C, "mount_user_args", lambda _path, _mode="rootful": ["--user", identity["value"]])
        p = pool(d, t)
        name = await p.ensure(ws / "a")
        p.begin(name)
        identity["value"] = "102:202"
        with pytest.raises(RuntimeError, match="directory ownership changed while its container is active"):
            await p.ensure(ws / "a")
        assert p.homes[name].active == 1
        assert d.users[name] == "101:201"
        assert d.runs() == 1 and d.rms(name) == 0
        p.end(name)
        assert await p.ensure(ws / "a") == name
        assert p.homes[name].user == "102:202"
        assert d.users[name] == "102:202"
        assert d.runs() == 2 and d.rms(name) == 1
    asyncio.run(go())

def test_pool_rejects_symlinked_agent_home_before_resolution(ws):
    async def go():
        d, t = Docker(), [0.0]
        real = ws / "a"
        alias = ws / "a-alias"
        alias.symlink_to(real, target_is_directory=True)
        with pytest.raises(agentfs.AgentFSError, match="agent home and its immediate parent"):
            await pool(d, t).ensure(alias)
        assert d.calls == []
    asyncio.run(go())


def test_pool_rejects_symlinked_agents_parent_before_resolution(tmp_path):
    async def go():
        real_root = tmp_path / "agents"
        real_home = real_root / "alpha"
        real_home.mkdir(parents=True)
        alias_root = tmp_path / "agents-alias"
        alias_root.symlink_to(real_root, target_is_directory=True)
        d, t = Docker(), [0.0]
        with pytest.raises(agentfs.AgentFSError, match="agent home and its immediate parent"):
            await pool(d, t).ensure(alias_root / "alpha")
        assert d.calls == []
    asyncio.run(go())

@pytest.mark.parametrize(
    "mutation",
    [
        "extra_mount",
        "shared_mount_propagation",
        "missing_mount_propagation",
        "missing_cap_drop",
        "extra_capability",
        "malformed_security_options",
        "malformed_cap_drop",
        "extra_cap_drop",
        "malformed_cap_add",
        "malformed_devices",
        "malformed_ports",
        "privileged",
        "no_new_privileges_false",
        "seccomp_unconfined",
        "apparmor_unconfined",
        "apparmor_profile_unconfined",
        "custom_runtime",
        "host_network",
        "host_pid",
        "host_ipc",
        "device_request",
        "published_port",
        "publish_all_ports",
        "host_cgroupns",
        "host_userns",
        "shared_network_namespace",
        "custom_network",
        "wrong_entrypoint",
        "wrong_command",
        "unbounded_memory",
        "excessive_memory",
        "lower_memory",
        "boolean_memory",
        "unbounded_cpu",
        "excessive_cpu",
        "lower_cpu",
        "unbounded_pids",
        "excessive_pids",
        "lower_pids",
        "wrong_image",
        "wrong_agent_label",
        "wrong_home_env",
    ],
)
def test_pool_never_adopts_running_container_with_weakened_profile(ws, mutation):
    async def go():
        d, t = Docker(), [0.0]
        directory = ws / "a"
        name = C.container_name("n", "a")
        owner = directory.stat()
        d.running[name] = str(directory.resolve())
        d.users[name] = f"{owner.st_uid}:{owner.st_gid}"
        d.images[name] = "python:3.12-slim"
        d.labels[name] = {"avrone.agent-home": "1", "avrone.agent": "a"}
        d.envs[name] = ["AVRONE_AGENT_DIR=/agent", "HOME=/agent"]
        d.networks[name] = "none"
        record = d.inspect_record(name)
        if mutation == "extra_mount":
            record["Mounts"].append({
                "Type": "bind", "Source": str(ws.parent), "Destination": "/host", "RW": True,
                "Propagation": "rprivate",
            })
        elif mutation == "shared_mount_propagation":
            record["Mounts"][0]["Propagation"] = "rshared"
        elif mutation == "missing_mount_propagation":
            record["Mounts"][0].pop("Propagation")
        elif mutation == "missing_cap_drop":
            record["HostConfig"]["CapDrop"] = []
        elif mutation == "extra_capability":
            record["HostConfig"]["CapAdd"] = ["SYS_ADMIN"]
        elif mutation == "malformed_security_options":
            record["HostConfig"]["SecurityOpt"] = ["no-new-privileges", 5]
        elif mutation == "malformed_cap_drop":
            record["HostConfig"]["CapDrop"] = ["ALL", 5]
        elif mutation == "extra_cap_drop":
            record["HostConfig"]["CapDrop"] = ["ALL", "NET_ADMIN"]
        elif mutation == "malformed_cap_add":
            record["HostConfig"]["CapAdd"] = "none"
        elif mutation == "malformed_devices":
            record["HostConfig"]["Devices"] = "none"
        elif mutation == "malformed_ports":
            record["HostConfig"]["PortBindings"] = []
        elif mutation == "privileged":
            record["HostConfig"]["Privileged"] = True
        elif mutation == "no_new_privileges_false":
            record["HostConfig"]["SecurityOpt"] = ["no-new-privileges:false"]
        elif mutation == "seccomp_unconfined":
            record["HostConfig"]["SecurityOpt"] = ["no-new-privileges", "seccomp=unconfined"]
        elif mutation == "apparmor_unconfined":
            record["HostConfig"]["SecurityOpt"] = ["no-new-privileges", "apparmor=unconfined"]
        elif mutation == "apparmor_profile_unconfined":
            record["HostConfig"]["AppArmorProfile"] = "unconfined"
        elif mutation == "custom_runtime":
            record["HostConfig"]["Runtime"] = "nvidia"
        elif mutation == "host_network":
            record["HostConfig"]["NetworkMode"] = "host"
        elif mutation == "host_pid":
            record["HostConfig"]["PidMode"] = "host"
        elif mutation == "host_ipc":
            record["HostConfig"]["IpcMode"] = "host"
        elif mutation == "device_request":
            record["HostConfig"]["DeviceRequests"] = [{"Driver": "nvidia"}]
        elif mutation == "published_port":
            record["HostConfig"]["PortBindings"] = {"22/tcp": [{"HostPort": "22"}]}
        elif mutation == "publish_all_ports":
            record["HostConfig"]["PublishAllPorts"] = True
        elif mutation == "host_cgroupns":
            record["HostConfig"]["CgroupnsMode"] = "host"
        elif mutation == "host_userns":
            record["HostConfig"]["UsernsMode"] = "host"
        elif mutation == "shared_network_namespace":
            record["HostConfig"]["NetworkMode"] = "container:other"
        elif mutation == "custom_network":
            record["HostConfig"]["NetworkMode"] = "agent-private-net"
        elif mutation == "wrong_entrypoint":
            record["Config"]["Entrypoint"] = ["/bin/sh"]
        elif mutation == "wrong_command":
            record["Config"]["Cmd"] = ["sleep", "999"]
        elif mutation == "unbounded_memory":
            record["HostConfig"]["Memory"] = 0
        elif mutation == "excessive_memory":
            record["HostConfig"]["Memory"] = (C.MAX_MEM_MB + 1) * 1024 * 1024
        elif mutation == "lower_memory":
            record["HostConfig"]["Memory"] = 256 * 1024 * 1024
        elif mutation == "boolean_memory":
            record["HostConfig"]["Memory"] = True
        elif mutation == "unbounded_cpu":
            record["HostConfig"]["NanoCpus"] = 0
        elif mutation == "excessive_cpu":
            record["HostConfig"]["NanoCpus"] = int(C.MAX_CPUS * 1_000_000_000) + 1
        elif mutation == "lower_cpu":
            record["HostConfig"]["NanoCpus"] = 500_000_000
        elif mutation == "unbounded_pids":
            record["HostConfig"]["PidsLimit"] = -1
        elif mutation == "excessive_pids":
            record["HostConfig"]["PidsLimit"] = C.PIDS_LIMIT + 1
        elif mutation == "lower_pids":
            record["HostConfig"]["PidsLimit"] = C.PIDS_LIMIT - 1
        elif mutation == "wrong_image":
            record["Config"]["Image"] = "alpine:latest"
        elif mutation == "wrong_agent_label":
            record["Config"]["Labels"]["avrone.agent"] = "beta"
        elif mutation == "wrong_home_env":
            record["Config"]["Env"][-1] = "HOME=/workspace"
        d.inspect_overrides[name] = record
        p = pool(d, t)
        with pytest.raises(C.ForeignContainer, match="unverified mounts or security settings"):
            await p.ensure(directory)
        assert d.calls and [call[1] for call in d.calls] == ["inspect"]
        assert d.rms(name) == 0 and d.runs() == 0
        assert name not in p.homes
    asyncio.run(go())


def test_parse_inspect_contract_rejects_extra_mount_and_privileged_state(tmp_path):
    private = tmp_path / "alpha"
    private.mkdir()
    owner = private.stat()
    record = {
        "State": {"Running": True},
        "Config": {
            "Image": "python:3.12-slim", "User": f"{owner.st_uid}:{owner.st_gid}",
            "WorkingDir": "/agent", "Entrypoint": ["sleep"], "Cmd": ["infinity"],
            "Labels": {"avrone.agent-home": "1", "avrone.agent": "alpha"},
            "Env": ["AVRONE_AGENT_DIR=/agent", "HOME=/agent"],
        },
        "HostConfig": {
            "Memory": C.mem_mb() * 1024 * 1024, "NanoCpus": int(C.cpus() * 1_000_000_000), "PidsLimit": C.PIDS_LIMIT,
            "SecurityOpt": ["no-new-privileges"], "CapDrop": ["ALL"], "CapAdd": [],
            "Privileged": False, "NetworkMode": "none", "PidMode": "", "IpcMode": "private",
            "UTSMode": "", "CgroupnsMode": "private", "Devices": [],
            "DeviceRequests": [], "PortBindings": {}, "RestartPolicy": {"Name": "no"},
        },
        "Mounts": [{
            "Type": "bind", "Source": str(private), "Destination": "/agent", "RW": True,
            "Propagation": "rprivate",
            "Propagation": "rprivate",
        }],
    }
    running, src, user, safe = C.parse_inspect_contract(
        json.dumps(record), image="python:3.12-slim", agent_id="alpha", allow_network=False
    )
    assert (running, src, user, safe) == (
        True, str(private), f"{owner.st_uid}:{owner.st_gid}", True
    )
    record["Mounts"].append({
        "Type": "bind", "Source": str(tmp_path), "Destination": "/host", "RW": True,
    })
    record["HostConfig"]["Privileged"] = True
    running, src, user, safe = C.parse_inspect_contract(
        json.dumps(record), image="python:3.12-slim", agent_id="alpha", allow_network=False
    )
    assert running is True and src == str(private) and safe is False

def test_parse_inspect_contract_requires_bridge_when_agent_network_is_enabled(tmp_path):
    private = tmp_path / "alpha"
    private.mkdir()
    owner = private.stat()
    record = {
        "State": {"Running": True},
        "Config": {
            "Image": "python:3.12-slim", "User": f"{owner.st_uid}:{owner.st_gid}",
            "WorkingDir": "/agent", "Entrypoint": ["sleep"], "Cmd": ["infinity"],
            "Labels": {"avrone.agent-home": "1", "avrone.agent": "alpha"},
            "Env": ["AVRONE_AGENT_DIR=/agent", "HOME=/agent"],
        },
        "HostConfig": {
            "Memory": C.mem_mb() * 1024 * 1024, "NanoCpus": int(C.cpus() * 1_000_000_000), "PidsLimit": C.PIDS_LIMIT,
            "SecurityOpt": ["no-new-privileges"], "CapDrop": ["ALL"], "CapAdd": [],
            "Privileged": False, "NetworkMode": "bridge", "PidMode": "", "IpcMode": "private",
            "UTSMode": "", "CgroupnsMode": "private", "Devices": [],
            "DeviceRequests": [], "PortBindings": {}, "RestartPolicy": {"Name": "no"},
        },
        "Mounts": [{
            "Type": "bind", "Source": str(private), "Destination": "/agent", "RW": True,
            "Propagation": "rprivate",
            "Propagation": "rprivate",
        }],
    }
    result = C.parse_inspect_contract(
        json.dumps(record), image="python:3.12-slim", agent_id="alpha", allow_network=True
    )
    assert result == (True, str(private), f"{owner.st_uid}:{owner.st_gid}", True)
    record["HostConfig"]["NetworkMode"] = "default"
    result = C.parse_inspect_contract(
        json.dumps(record), image="python:3.12-slim", agent_id="alpha", allow_network=True
    )
    assert result[0] is True and result[3] is True
    record["HostConfig"]["NetworkMode"] = "agent-private-net"
    result = C.parse_inspect_contract(
        json.dumps(record), image="python:3.12-slim", agent_id="alpha", allow_network=True
    )
    assert result[0] is True and result[3] is False
    record["HostConfig"]["NetworkMode"] = "host"
    result = C.parse_inspect_contract(
        json.dumps(record), image="python:3.12-slim", agent_id="alpha", allow_network=True
    )
    assert result[0] is True and result[3] is False


@pytest.mark.parametrize("payload", ["", "true", "[]", "null", "{broken"])
def test_parse_inspect_contract_rejects_legacy_and_malformed_records(payload):
    running, source, user, safe = C.parse_inspect_contract(
        payload, image="python:3.12-slim", agent_id="alpha", allow_network=False
    )
    assert safe is False
    assert source == ""

def test_parse_inspect_contract_bounds_large_and_deep_json():
    oversized = " " * (C.MAX_DOCKER_INSPECT_CHARS + 1)
    nested = "[" * 3000 + "]" * 3000
    for payload in (oversized, oversized.encode(), nested):
        assert C.parse_inspect_contract(
            payload, image="python:3.12-slim", agent_id="alpha", allow_network=False
        ) == (False, "", "", False)

@pytest.mark.parametrize(
    "endpoint,expected",
    [
        ("unix:///var/run/docker.sock", True),
        ("unix:///run/user/1000/docker.sock", True),
        ("npipe:////./pipe/docker_engine", True),
        ("tcp://127.0.0.1:2375", False),
        ("tcp://docker-host:2376", False),
        ("ssh://builder@example.com", False),
        ("http://127.0.0.1:2375", False),
        ("https://docker.example.com", False),
        ("", False),
        (None, False),
        ("unix://relative/path", False),
        ("unix:///run/docker.sock?proxy=remote", False),
        ("unix:///run/docker.sock\\nssh://remote", False),
        ("file:///var/run/docker.sock", False),
        (" " * 5000, False),
    ],
)
def test_docker_endpoint_is_local_only_for_local_socket_schemes(endpoint, expected):
    assert C.docker_endpoint_is_local(endpoint) is expected


def test_parse_docker_context_endpoint_accepts_json_and_bytes():
    assert C.parse_docker_context_endpoint('"unix:///var/run/docker.sock"') == "unix:///var/run/docker.sock"
    assert C.parse_docker_context_endpoint(b'"npipe:////./pipe/docker_engine"') == (
        "npipe:////./pipe/docker_engine"
    )
    assert C.parse_docker_context_endpoint("ssh://builder@example.com") == (
        "ssh://builder@example.com"
    )
    assert C.parse_docker_context_endpoint('{"endpoint":"unix:///x"}') == ""


def test_docker_context_probe_respects_environment_precedence():
    fmt = C.DOCKER_CONTEXT_FORMAT
    assert C.docker_context_probe_argv({}) == ["docker", "context", "show"]
    assert C.docker_context_probe_argv({"DOCKER_HOST": "tcp://remote:2376"}) is None
    assert C.docker_context_probe_argv({
        "DOCKER_CONTEXT": "local-dev", "DOCKER_HOST": "ssh://ignored@example.com"
    }) == ["docker", "context", "inspect", "local-dev", "--format", fmt]
    assert C.docker_context_probe_argv({"DOCKER_HOST": "   "}) == ["docker", "context", "show"]
    assert C.docker_context_inspect_argv("default") == [
        "docker", "context", "inspect", "default", "--format", fmt
    ]


@pytest.mark.parametrize("raw,want", [
    ("default", "default"),
    (" local-dev\n", "local-dev"),
    (b"local-dev\n", "local-dev"),
    ("", ""),
    ("default\nremote", ""),
    ("bad\x00context", ""),
    ("x" * 129, ""),
])
def test_parse_docker_context_name_is_bounded_and_unambiguous(raw, want):
    assert C.parse_docker_context_name(raw) == want

@pytest.mark.parametrize("bad_context", ["", " " * 129, "bad\x00context", "bad\ncontext"])
def test_docker_context_inspect_argv_refuses_invalid_context_name(bad_context):
    with pytest.raises(ValueError, match="invalid Docker context name"):
        C.docker_context_inspect_argv(bad_context)

def test_parse_inspect_contract_uses_current_configured_resource_values(tmp_path, monkeypatch):
    private = tmp_path / "alpha"
    private.mkdir()
    owner = private.stat()
    record = {
        "State": {"Running": True},
        "Config": {
            "Image": "python:3.12-slim", "User": f"{owner.st_uid}:{owner.st_gid}",
            "WorkingDir": "/agent", "Entrypoint": ["sleep"], "Cmd": ["infinity"],
            "Labels": {"avrone.agent-home": "1", "avrone.agent": "alpha"},
            "Env": ["AVRONE_AGENT_DIR=/agent", "HOME=/agent"],
        },
        "HostConfig": {
            "Memory": C.mem_mb() * 1024 * 1024, "NanoCpus": int(C.cpus() * 1_000_000_000), "PidsLimit": C.PIDS_LIMIT,
            "SecurityOpt": ["no-new-privileges"], "CapDrop": ["ALL"], "CapAdd": [],
            "Privileged": False, "NetworkMode": "none", "PidMode": "", "IpcMode": "private",
            "UTSMode": "", "CgroupnsMode": "private", "Devices": [],
            "DeviceRequests": [], "PortBindings": {}, "RestartPolicy": {"Name": "no"},
        },
        "Mounts": [{
            "Type": "bind", "Source": str(private), "Destination": "/agent",
            "RW": True, "Propagation": "rprivate",
        }],
    }
    before = C.parse_inspect_contract(
        json.dumps(record), image="python:3.12-slim", agent_id="alpha", allow_network=False
    )
    assert before[3] is True
    monkeypatch.setenv("AVRONE_AGENT_MEM_MB", "256")
    changed = C.parse_inspect_contract(
        json.dumps(record), image="python:3.12-slim", agent_id="alpha", allow_network=False
    )
    assert changed[0] is True and changed[3] is False

def test_cached_home_revalidates_live_profile_before_reuse(ws):
    async def go():
        d, t = Docker(), [0.0]
        p = pool(d, t)
        name = await p.ensure(ws / "a")
        assert await p.ensure(ws / "a") == name
        assert sum(call[1] == "inspect" for call in d.calls) == 2
        assert d.runs() == 1 and d.rms(name) == 0
    asyncio.run(go())


def test_cached_home_refuses_external_same_name_profile_replacement(ws):
    async def go():
        d, t = Docker(), [0.0]
        p = pool(d, t)
        name = await p.ensure(ws / "a")
        tampered = d.inspect_record(name)
        tampered["HostConfig"]["Privileged"] = True
        d.inspect_overrides[name] = tampered
        with pytest.raises(C.ForeignContainer, match="unverified mounts or security settings"):
            await p.ensure(ws / "a")
        assert name in p.homes
        assert d.runs() == 1 and d.rms(name) == 0
        assert [call[1] for call in d.calls].count("inspect") == 2
    asyncio.run(go())


def test_cached_missing_container_is_recreated_only_after_explicit_not_found(ws):
    async def go():
        d, t = Docker(), [0.0]
        p = pool(d, t)
        name = await p.ensure(ws / "a")
        d.running.pop(name, None)
        d.users.pop(name, None)
        d.images.pop(name, None)
        d.labels.pop(name, None)
        d.envs.pop(name, None)
        d.networks.pop(name, None)
        assert await p.ensure(ws / "a") == name
        assert d.runs() == 2 and d.rms(name) == 0
        assert [call[1] for call in d.calls].count("inspect") == 2
    asyncio.run(go())


def test_uninspectable_cached_home_fails_closed_without_rm_or_recreate(ws):
    class FlakyDocker(Docker):
        def __init__(self):
            super().__init__()
            self.fail_inspect = False

        async def __call__(self, argv, timeout):
            if self.fail_inspect and argv[1] == "inspect":
                self.calls.append(list(argv))
                return R(1, "", "permission denied")
            return await super().__call__(argv, timeout)

    async def go():
        d, t = FlakyDocker(), [0.0]
        p = pool(d, t)
        name = await p.ensure(ws / "a")
        d.fail_inspect = True
        with pytest.raises(RuntimeError, match="refusing to recreate an uninspectable home"):
            await p.ensure(ws / "a")
        assert d.runs() == 1 and d.rms(name) == 0
        assert [call[1] for call in d.calls].count("inspect") == 2
    asyncio.run(go())

def test_reaper_refuses_to_remove_cached_name_with_foreign_profile(ws):
    async def go():
        d, t = Docker(), [0.0]
        p = pool(d, t)
        name = await p.ensure(ws / "a")
        tampered = d.inspect_record(name)
        tampered["Mounts"].append({
            "Type": "bind", "Source": str(ws.parent), "Destination": "/host",
            "RW": True, "Propagation": "rprivate",
        })
        d.inspect_overrides[name] = tampered
        t[0] = 30.0
        assert await p.reap_idle() == []
        assert d.rms(name) == 0 and d.runs() == 1
        assert name in d.running and name not in p.homes
    asyncio.run(go())


def test_close_refuses_to_remove_cached_name_with_foreign_profile(ws):
    async def go():
        d, t = Docker(), [0.0]
        p = pool(d, t)
        name = await p.ensure(ws / "a")
        tampered = d.inspect_record(name)
        tampered["HostConfig"]["Privileged"] = True
        d.inspect_overrides[name] = tampered
        await p.close()
        assert d.rms(name) == 0 and d.runs() == 1
        assert name in d.running and not p.homes
    asyncio.run(go())


def test_reaper_preserves_cache_when_docker_inspect_is_unavailable(ws):
    class FlakyDocker(Docker):
        def __init__(self):
            super().__init__()
            self.fail_inspect = False

        async def __call__(self, argv, timeout):
            if self.fail_inspect and argv[1] == "inspect":
                self.calls.append(list(argv))
                return R(1, "", "permission denied")
            return await super().__call__(argv, timeout)

    async def go():
        d, t = FlakyDocker(), [0.0]
        p = pool(d, t)
        name = await p.ensure(ws / "a")
        d.fail_inspect = True
        t[0] = 30.0
        assert await p.reap_idle() == []
        assert name in p.homes and name in d.running
        assert d.rms(name) == 0 and d.runs() == 1
    asyncio.run(go())

def test_close_removes_verified_persistent_home(ws):
    async def go():
        d, t = Docker(), [0.0]
        p = pool(d, t)
        name = await p.ensure(ws / "a")
        await p.close()
        assert d.rms(name) == 1
        assert name not in d.running
        assert not p.homes
    asyncio.run(go())

def test_reaper_does_not_remove_home_activated_during_inspect(ws):
    class ActivatesDuringInspect(Docker):
        def __init__(self):
            super().__init__()
            self.pool = None
            self.name = ""
            self.activate_once = False

        async def __call__(self, argv, timeout):
            if self.activate_once and argv[1] == "inspect":
                self.activate_once = False
                self.pool.begin(self.name)
            return await super().__call__(argv, timeout)

    async def go():
        d, t = ActivatesDuringInspect(), [0.0]
        p = pool(d, t)
        d.pool = p
        name = await p.ensure(ws / "a")
        d.name = name
        t[0] = 30.0
        d.activate_once = True
        assert await p.reap_idle() == []
        assert p.homes[name].active == 1
        assert name in d.running and d.rms(name) == 0
        p.end(name)
        assert await p.reap_idle() == [name]
        assert name not in d.running and d.rms(name) == 1
    asyncio.run(go())

def test_begin_is_blocked_while_verified_idle_home_rm_is_in_flight(ws):
    class ReapRaceDocker(Docker):
        def __init__(self):
            super().__init__()
            self.pool = None
            self.name = ""
            self.begin_was_blocked = False

        async def __call__(self, argv, timeout):
            if argv[1] == "rm" and self.name:
                try:
                    self.pool.begin(self.name)
                except RuntimeError as exc:
                    self.begin_was_blocked = "home is being reaped" in str(exc)
            return await super().__call__(argv, timeout)

    async def go():
        d, t = ReapRaceDocker(), [0.0]
        p = pool(d, t)
        d.pool = p
        name = await p.ensure(ws / "a")
        d.name = name
        t[0] = 30.0
        assert await p.reap_idle() == [name]
        assert d.begin_was_blocked is True
        assert d.rms(name) == 1 and name not in d.running
        assert name not in p.homes
    asyncio.run(go())

@pytest.mark.parametrize("layout", ["outside", "nested", "noncanonical", "traversal"])
def test_pool_refuses_non_agent_home_paths_before_docker(tmp_path, ws, layout):
    async def go():
        d, t = Docker(), [0.0]
        if layout == "outside":
            candidate = tmp_path / "private"
            candidate.mkdir()
        elif layout == "nested":
            candidate = ws / "a" / "nested"
            candidate.mkdir()
        elif layout == "noncanonical":
            candidate = ws / "bad agent id"
            candidate.mkdir()
        else:
            outside = tmp_path / "outside"
            outside.mkdir()
            candidate = ws / ".." / "outside"
        with pytest.raises(agentfs.AgentFSError, match="agent home|canonical agent ID"):
            await pool(d, t).ensure(candidate)
        assert d.calls == []
    asyncio.run(go())

def test_begin_is_blocked_during_shutdown_inspect_and_remove(ws):
    class CloseRaceDocker(Docker):
        def __init__(self):
            super().__init__()
            self.pool = None
            self.name = ""
            self.begin_was_blocked = False

        async def __call__(self, argv, timeout):
            if argv[1] == "inspect" and self.name:
                try:
                    self.pool.begin(self.name)
                except RuntimeError as exc:
                    self.begin_was_blocked = "home is being reaped" in str(exc)
            return await super().__call__(argv, timeout)

    async def go():
        d, t = CloseRaceDocker(), [0.0]
        p = pool(d, t)
        d.pool = p
        name = await p.ensure(ws / "a")
        d.name = name
        await p.close()
        assert d.begin_was_blocked is True
        assert d.rms(name) == 1 and name not in d.running
        assert name not in p.homes
    asyncio.run(go())


def test_close_preserves_home_when_inspect_is_unavailable(ws):
    class FlakyDocker(Docker):
        def __init__(self):
            super().__init__()
            self.fail_inspect = False

        async def __call__(self, argv, timeout):
            if self.fail_inspect and argv[1] == "inspect":
                self.calls.append(list(argv))
                return R(1, "", "permission denied")
            return await super().__call__(argv, timeout)

    async def go():
        d, t = FlakyDocker(), [0.0]
        p = pool(d, t)
        name = await p.ensure(ws / "a")
        d.fail_inspect = True
        await p.close()
        assert name in p.homes
        assert p.homes[name].cleanup_pending is False
        assert name in d.running and d.rms(name) == 0 and d.runs() == 1
    asyncio.run(go())

def test_close_preserves_home_while_command_is_active(ws):
    async def go():
        d, t = Docker(), [0.0]
        p = pool(d, t)
        name = await p.ensure(ws / "a")
        p.begin(name)
        await p.close()
        assert name in p.homes
        assert p.homes[name].active == 1
        assert p.homes[name].cleanup_pending is False
        assert name in d.running and d.rms(name) == 0
        p.end(name)
    asyncio.run(go())

def test_parse_inspect_contract_rejects_duplicate_home_environment(tmp_path):
    private = tmp_path / "alpha"
    private.mkdir()
    owner = private.stat()
    record = {
        "State": {"Running": True},
        "Config": {
            "Image": "python:3.12-slim", "User": f"{owner.st_uid}:{owner.st_gid}",
            "WorkingDir": "/agent", "Entrypoint": ["sleep"], "Cmd": ["infinity"],
            "Labels": {"avrone.agent-home": "1", "avrone.agent": "alpha"},
            "Env": [
                "AVRONE_AGENT_DIR=/workspace",
                "AVRONE_AGENT_DIR=/agent",
                "HOME=/agent",
            ],
        },
        "HostConfig": {
            "Memory": C.mem_mb() * 1024 * 1024,
            "MemorySwap": 0,
            "OomKillDisable": False,
            "OomScoreAdj": 0,
            "MemorySwappiness": -1,
            "AutoRemove": False,
            "NanoCpus": int(C.cpus() * 1_000_000_000),
            "PidsLimit": C.PIDS_LIMIT,
            "SecurityOpt": ["no-new-privileges"], "CapDrop": ["ALL"], "CapAdd": [],
            "Privileged": False, "NetworkMode": "none", "PidMode": "", "IpcMode": "private",
            "UTSMode": "", "CgroupnsMode": "private", "Devices": [],
            "DeviceRequests": [], "PortBindings": {}, "RestartPolicy": {"Name": "no"},
        },
        "Mounts": [{
            "Type": "bind", "Source": str(private), "Destination": "/agent",
            "RW": True, "Propagation": "rprivate",
        }],
    }
    running, source, user, safe = C.parse_inspect_contract(
        json.dumps(record), image="python:3.12-slim", agent_id="alpha", allow_network=False
    )
    assert running is True and source == str(private) and safe is False

