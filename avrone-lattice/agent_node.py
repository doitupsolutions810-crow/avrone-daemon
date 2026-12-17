#!/usr/bin/env python3
"""Per-agent node: isolated systemd unit, cgroup, env, terminal session, MCP tool surface."""
from __future__ import annotations
import json, os, subprocess, textwrap, time, uuid, socket
from pathlib import Path
from typing import Any, Dict, List, Optional
from lattice_core import AgentNode, NodeState, MessageType, DialogueMessage, LatticeMonitor

BASE = Path("/tmp/avrone-lattice")
BASE.mkdir(parents=True, exist_ok=True)

SYSTEMD_TEMPLATE = """[Unit]
Description=Avrone Agent Node — {name} ({agent_id})
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=avrone
WorkingDirectory={workdir}
EnvironmentFile={workdir}/.env
ExecStart={python} {workdir}/run_agent.py --id {agent_id} --name "{name}" --role {role}
Restart=on-failure
RestartSec=3
CPUQuota={cpu_quota}
MemoryMax={mem_max}
TasksMax={tasks_max}
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
"""

class AgentNodeProvisioner:
    """Gives every agent (and spawned children) its own node, systemd unit,
    networking, resources, environment, terminal management, and MCP tool."""
    def __init__(self, monitor: LatticeMonitor, base: Path = BASE):
        self.monitor = monitor
        self.base = base

    def provision(self, name: str, role: str, *,
                  instructions: str,
                  parent_id: Optional[str] = None,
                  cpu_quota: str = "50%", mem_max: str = "512M",
                  tasks_max: int = 64, skills: List[str] = None,
                  tools: List[str] = None) -> AgentNode:
        agent_id = uuid.uuid4().hex[:10]
        workdir = self.base / agent_id
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / ".env").write_text(
            f"AGENT_ID={agent_id}\nAGENT_NAME={name}\nAGENT_ROLE={role}\n"
            f"LATTICE_BROKER=unix://{self.base}/broker.sock\n"
            f"MCP_PORT={self._free_port()}\n")
        unit_path = workdir / f"avrone-agent-{agent_id}.service"
        unit_path.write_text(SYSTEMD_TEMPLATE.format(
            name=name, agent_id=agent_id, workdir=workdir,
            python=os.environ.get("PYTHON", "python3"), role=role,
            cpu_quota=cpu_quota, mem_max=mem_max, tasks_max=tasks_max))
        (workdir / "run_agent.py").write_text(self._agent_runner_src(agent_id, name, role, instructions))
        (workdir / "mcp_server.py").write_text(self._mcp_src(agent_id, name))
        (workdir / "terminal_mgr.py").write_text(self._terminal_src(agent_id))
        node = AgentNode(
            agent_id=agent_id, name=name, role=role, instructions=instructions,
            parent_id=parent_id, skills=skills or [], tools=tools or [],
            systemd_unit=str(unit_path), cgroup_path=f"/sys/fs/cgroup/avrone/{agent_id}",
            env_vars={"AGENT_ID": agent_id, "AGENT_NAME": name, "AGENT_ROLE": role},
            mcp_endpoint=f"http://127.0.0.1:{self._ports.get(agent_id, 0)}",
            terminal_session=f"avrone-term-{agent_id}")
        if parent_id and parent_id in self.monitor.nodes:
            self.monitor.nodes[parent_id].children.append(agent_id)
        self.monitor.register(node)
        # try to enable the unit (non-fatal if no systemd)
        try:
            subprocess.run(["systemctl", "daemon-reload"], capture_output=True, timeout=5)
            subprocess.run(["systemctl", "enable", "--now", unit_path.name],
                           capture_output=True, timeout=5, cwd=workdir)
        except Exception as e:
            node.think(f"systemd unavailable in this environment: {e}; running in-process")
        return node

    _ports: Dict[str, int] = {}

    def _free_port(self) -> int:
        s = socket.socket(); s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]; s.close(); return p

    def _agent_runner_src(self, agent_id, name, role, instructions) -> str:
        return textwrap.dedent(f'''\
        #!/usr/bin/env python3
        """Auto-generated agent runner for {name} ({agent_id})."""
        import asyncio, json, os, time, socket
        from pathlib import Path

        AGENT_ID = "{agent_id}"
        NAME = "{name}"
        ROLE = "{role}"
        INSTRUCTIONS = """{instructions}"""
        BROKER = os.environ.get("LATTICE_BROKER", "unix://{self.base}/broker.sock")

        THINKING_TRIGGERS = ["edge case", "failure", "null", "race", "overflow",
                             "timeout", "permission", "corrupt", "retry", "deadlock"]

        async def think(msg):
            print(json.dumps({{"agent": NAME, "t": time.time(), "type": "think", "msg": msg}}))

        async def eureka(discovery, evidence):
            print(json.dumps({{"agent": NAME, "t": time.time(), "type": "eureka",
                               "discovery": discovery, "evidence": evidence}}))

        async def main():
            await think("agent online, loading instructions")
            # main loop: pull tasks from broker, execute, report, self-fix
            while True:
                try:
                    await think("polling broker for tasks")
                    await asyncio.sleep(2)
                except Exception as e:
                    await think(f"broker error, retrying: {{e}}")
                    await asyncio.sleep(5)

        if __name__ == "__main__":
            asyncio.run(main())
        ''')

    def _mcp_src(self, agent_id, name) -> str:
        return textwrap.dedent(f'''\
        #!/usr/bin/env python3
        """MCP tool surface for agent {name} ({agent_id})."""
        import json, sys
        TOOLS = [
            {{"name": "shell_exec", "description": "Run a shell command in this agent's terminal"}},
            {{"name": "web_search", "description": "Search the web"}},
            {{"name": "github_search", "description": "Search GitHub code and repos"}},
            {{"name": "scrape_url", "description": "Fetch and summarize a URL"}},
            {{"name": "read_file", "description": "Read a file in the agent workspace"}},
            {{"name": "write_file", "description": "Write a file in the agent workspace"}},
            {{"name": "spawn_child", "description": "Spawn a child agent with custom instructions"}},
            {{"name": "send_dialogue", "description": "Send a typed message to another agent"}},
            {{"name": "query_knowledge", "description": "Query the lattice knowledge index"}},
        ]
        def handle(req):
            tool = req.get("tool")
            if tool == "list_tools":
                return {{"tools": TOOLS}}
            return {{"error": f"unknown tool: {{tool}}"}}
        if __name__ == "__main__":
            for line in sys.stdin:
                try:
                    print(json.dumps(handle(json.loads(line))))
                except Exception as e:
                    print(json.dumps({{"error": str(e)}}))
        ''')

    def _terminal_src(self, agent_id) -> str:
        return textwrap.dedent(f'''\
        #!/usr/bin/env python3
        """Terminal session manager for agent {agent_id}."""
        import subprocess, threading, queue, time
        class TerminalManager:
            def __init__(self):
                self.q = queue.Queue()
                self.proc = None
            def start(self, cmd="bash"):
                self.proc = subprocess.Popen(cmd, shell=True, stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                threading.Thread(target=self._drain, daemon=True).start()
            def _drain(self):
                for line in self.proc.stdout:
                    self.q.put(("stdout", line.rstrip()))
            def run(self, cmd, timeout=30):
                self.proc.stdin.write(cmd + "\n"); self.proc.stdin.flush()
                out = []
                end = time.time() + timeout
                while time.time() < end:
                    try:
                        out.append(self.q.get(timeout=0.5)[1])
                    except queue.Empty:
                        break
                return "\n".join(out)
        if __name__ == "__main__":
            TerminalManager().start()
        ''')
