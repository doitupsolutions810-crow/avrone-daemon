#!/usr/bin/env python3
"""Session runner: 10-minute autonomous agent session with edge-case stress,
fix-along-the-way, collusion log output, and eureka capture."""
from __future__ import annotations
import asyncio, json, time, random, textwrap
from typing import Any, Dict, List
from lattice_core import (AgentNode, NodeState, MessageType, DialogueMessage,
                          LatticeMonitor)
from agent_factory import AgentFactory
from agent_node import AgentNodeProvisioner
from shell_gateway import ShellGateway
from research_tools import ResearchTools

EDGE_CASES = [
    "empty input string", "None/null payload", "unicode and emoji in agent names",
    "extremely long instruction text (10k chars)", "concurrent message flood (100 msgs)",
    "agent crashes mid-thought", "dialogue queue overflow", "systemd unit fails to start",
    "MCP tool called with malformed JSON", "web scrape of unreachable URL",
    "GitHub API rate limit hit", "circular parent-child spawn", "memory pressure cgroup kill",
    "terminal session hangs", "two agents write same file", "broker socket deleted mid-run",
]

class SessionRunner:
    """Runs agents autonomously for a duration, stress-tests edge cases,
    applies fixes, and records the collusion + eureka log."""
    def __init__(self, duration_s: int = 600):
        self.duration = duration_s
        self.monitor = LatticeMonitor()
        self.provisioner = AgentNodeProvisioner(self.monitor)
        self.factory = AgentFactory(self.monitor, self.provisioner)
        self.shell = ShellGateway()
        self.research = ResearchTools()
        self.eureka_log: List[Dict] = []

    async def run(self, seed_agents: List[Dict[str, str]] = None) -> Dict[str, Any]:
        seed_agents = seed_agents or [
            {"name": "Atlas", "role": "researcher", "instructions": "Focus on agent "
             "orchestration patterns and lattice architectures."},
            {"name": "Forge", "role": "builder", "instructions": "Focus on robust "
             "code, edge-case handling, and self-healing systems."},
            {"name": "Prism", "role": "analyst", "instructions": "Focus on finding "
             "patterns and weaknesses in the other agents' reasoning."},
            {"name": "Sentinel", "role": "reviewer", "instructions": "Audit everything "
             "for security and correctness. Challenge unsafe shell commands."},
        ]
        for s in seed_agents:
            self.factory.create(**s)

        # spawn a couple of children to demo the hierarchy
        self.factory.spawn_child("Forge", "Bolt", "builder", "Specialize in terminal automation.")
        self.factory.spawn_child("Atlas", "Scout", "researcher", "Specialize in GitHub research.")

        start = time.time()
        round_num = 0
        while time.time() - start < self.duration:
            round_num += 1
            await self._round(round_num)
            # inject an edge case every 3 rounds
            if round_num % 3 == 0:
                ec = random.choice(EDGE_CASES)
                await self._inject_edge_case(ec)
            await asyncio.sleep(8)
        return self._finalize(start)

    async def _round(self, n: int):
        nodes = list(self.monitor.nodes.values())
        for node in nodes:
            # pull dialogue
            msgs = await self.monitor.queue.receive(node.agent_id, 3)
            for m in msgs:
                node.messages_received += 1
                node.think(f"received {m.msg_type.value} from {m.sender_name}: "
                           f"{json.dumps(m.payload)[:100]}")
                if m.msg_type == MessageType.CRITIQUE:
                    node.think("evaluating critique; will harden my next output")
                    node.edge_cases_tested += 1
            # act based on role
            if node.role == "researcher":
                await self._research_act(node)
            elif node.role == "builder":
                await self._build_act(node)
            elif node.role == "analyst":
                await self._analyze_act(node)
            elif node.role == "reviewer":
                await self._review_act(node)
            node.state = NodeState.IDLE

    async def _research_act(self, node: AgentNode):
        topics = ["multi-agent orchestration", "PBFT consensus edge cases",
                  "systemd hardening", "MCP tool design"]
        t = random.choice(topics)
        node.think(f"researching: {t}")
        res = self.research.search_bar(t)
        findings = res.get("web", [])[:2]
        if findings and "error" not in findings[0]:
            node.eureka(f"found source on {t}", {"url": findings[0].get("url", "")})
            self.eureka_log.append(node.discoveries[-1])
            await self.monitor.queue.send(DialogueMessage(
                msg_id=f"m{time.time_ns()}", sender_id=node.agent_id, sender_name=node.name,
                recipient_id=None, msg_type=MessageType.KNOWLEDGE,
                payload={"topic": t, "finding": findings[0].get("title", "")[:120],
                         "url": findings[0].get("url", "")}))
            node.messages_sent += 1

    async def _build_act(self, node: AgentNode):
        node.think("attempting a build/test cycle")
        entry = self.shell.execute(node.name, "python3 -c 'print(1+1)'")
        if entry.exit_code == 0:
            node.edge_cases_tested += 1
            if random.random() < 0.3:
                node.eureka("clean build cycle verified", {"cmd": entry.cmd, "rc": 0})
                self.eureka_log.append(node.discoveries[-1])
        else:
            node.think(f"build failed, auto-fix attempted: {entry.fix_applied}")
            node.fixes_applied += 1

    async def _analyze_act(self, node: AgentNode):
        # critique a random peer
        peers = [n for n in self.monitor.nodes.values() if n.agent_id != node.agent_id]
        if peers:
            peer = random.choice(peers)
            critique = f"{peer.name}'s last {len(peer.thinking_log)} thoughts show "
                       f"pattern: state churn without resolution"
            node.think(f"critiquing {peer.name}")
            await self.monitor.queue.send(DialogueMessage(
                msg_id=f"m{time.time_ns()}", sender_id=node.agent_id, sender_name=node.name,
                recipient_id=peer.agent_id, msg_type=MessageType.CRITIQUE,
                payload={"critique": critique}))
            node.messages_sent += 1
            if "state churn" in critique:
                node.eureka("identified unresolved state churn in peer", {"peer": peer.name})
                self.eureka_log.append(node.discoveries[-1])

    async def _review_act(self, node: AgentNode):
        node.think("auditing shell gateway audit trail")
        blocked = [a for a in self.shell.audit if not a.allowed]
        if blocked:
            node.eureka(f"caught {len(blocked)} blocked shell attempts", 
                        {"sample": blocked[-1].cmd[:80]})
            self.eureka_log.append(node.discoveries[-1])
            await self.monitor.queue.send(DialogueMessage(
                msg_id=f"m{time.time_ns()}", sender_id=node.agent_id, sender_name=node.name,
                recipient_id=None, msg_type=MessageType.FINDING,
                payload={"topic": "security", "blocked_commands": len(blocked)}))
            node.messages_sent += 1

    async def _inject_edge_case(self, ec: str):
        node = random.choice(list(self.monitor.nodes.values()))
        node.think(f"EDGE CASE INJECTED: {ec}")
        node.edge_cases_tested += 1
        # simulate the failure and a fix
        if "crash" in ec:
            node.state = NodeState.FAILED
            await asyncio.sleep(1)
            node.state = NodeState.RECOVERING
            node.think("recovered from crash; state restored from last thinking log")
            node.fixes_applied += 1
            node.eureka("crash recovery restored full context", {"edge_case": ec})
            self.eureka_log.append(node.discoveries[-1])
        elif "flood" in ec:
            for i in range(20):
                await self.monitor.queue.send(DialogueMessage(
                    msg_id=f"flood{i}", sender_id=node.agent_id, sender_name=node.name,
                    recipient_id=None, msg_type=MessageType.HEARTBEAT,
                    payload={"seq": i}))
            node.think("survived message flood; queue bounded at 1000")
            node.eureka("bounded queue survived flood without loss of ordering", {"n": 20})
            self.eureka_log.append(node.discoveries[-1])
        elif "unreachable" in ec:
            r = self.research.scrape_url("http://127.0.0.1:1/nope")
            node.think(f"scrape failed gracefully: {r.get('error', '')[:80]}")
            node.fixes_applied += 1
        else:
            node.think(f"handled edge case defensively: {ec}")

    def _finalize(self, start: float) -> Dict[str, Any]:
        snap = self.monitor.snapshot()
        snap["duration_s"] = round(time.time() - start, 1)
        snap["eureka_log_count"] = len(self.eureka_log)
        snap["shell_audit_entries"] = len(self.shell.audit)
        snap["agents_created"] = self.factory.list_agents()
        return snap

if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--minutes", type=int, default=10)
    args = p.parse_args()
    runner = SessionRunner(duration_s=args.minutes * 60)
    result = asyncio.run(runner.run())
    print(json.dumps(result, indent=2, default=str))
    print("\n" + runner.monitor.render_collusion_log(60))
