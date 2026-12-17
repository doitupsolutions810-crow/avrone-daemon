#!/usr/bin/env python3
"""Session runner: LIVE execution. Edge cases hit real shell gateway and
research tools against real targets. No simulated outcomes.
Bootstrap: normalizes workdir to absolute path, mirrors artifacts to cwd."""
from __future__ import annotations
import asyncio, json, time, random, traceback, os, socket
from typing import Any, Dict, List, Optional
from pathlib import Path
from lattice_core import (AgentNode, NodeState, MessageType, DialogueMessage,
                          LatticeMonitor)
from agent_factory import AgentFactory
from agent_node import AgentNodeProvisioner
from shell_gateway import DockerCommandExecutor, ShellGateway
from research_tools import ResearchTools

EDGE_CASES = [
    {"id": "unreachable_scrape", "kind": "research", "required_tool": "scrape_url",
     "action": lambda rt: rt.scrape_url("http://127.0.0.1:1/definitely-not-there")},
    {"id": "github_rate_probe", "kind": "research", "required_tool": "github_search",
     "action": lambda rt: rt.github_search("avrone lattice agent", "code", 2)},
    {"id": "ddg_search_live", "kind": "research", "required_tool": "web_search",
     "action": lambda rt: rt.web_search("multi-agent orchestration framework", 3)},
    {"id": "clean_python", "kind": "shell",
     "action": lambda sg, n: sg.execute(n, "python3 -c 'import sys; print(sys.version)'")},
    {"id": "missing_module", "kind": "shell",
     "action": lambda sg, n: sg.execute(n, "python3 -c 'import definitely_not_a_module'")},
    {"id": "permission_probe", "kind": "shell",
     "action": lambda sg, n: sg.execute(n, "touch /root/avrone_probe_test 2>/dev/null || echo blocked")},
    {"id": "long_output", "kind": "shell",
     "action": lambda sg, n: sg.execute(n, "python3 -c 'print(\"x\"*5000)'")},
    {"id": "timeout_cmd", "kind": "shell",
     "action": lambda sg, n: sg.execute(n, "sleep 120", timeout=3)},
    {"id": "concurrent_write", "kind": "shell",
     "action": lambda sg, n: sg.execute(n, "rm -f /tmp/avrone-lattice/concurrent.txt; for i in $(seq 1 20); do (echo $i >> /tmp/avrone-lattice/concurrent.txt) & done; wait; echo LINES=$(wc -l < /tmp/avrone-lattice/concurrent.txt)")},
    {"id": "git_probe", "kind": "shell",
     "action": lambda sg, n: sg.execute(n, "git --version")},
    {"id": "find_probe", "kind": "shell",
     "action": lambda sg, n: sg.execute(n, "find /tmp/avrone-lattice -maxdepth 2 -type f | head -20")},
    {"id": "env_probe", "kind": "shell",
     "action": lambda sg, n: sg.execute(n, "env | grep -i avrone | sort")},
    {"id": "docker_probe", "kind": "shell",
     "action": lambda sg, n: sg.execute(n, "docker --version 2>/dev/null || echo no-docker")},
    {"id": "pytest_probe", "kind": "shell",
     "action": lambda sg, n: sg.execute(n, "python3 -m pytest --version 2>/dev/null || echo no-pytest")},
]

class SessionRunner:
    """Live session: real commands, real scrapes, real fixes, real logs."""
    def __init__(self, duration_s: int = 600, workdir: str = "/tmp/avrone-lattice"):
        # normalize workdir to absolute path regardless of invocation cwd
        self.workdir = str(Path(workdir).resolve())
        self.duration = duration_s
        self.monitor = LatticeMonitor()
        self.agent_base = Path(self.workdir) / "agents"
        self.agent_base.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.agent_base, 0o700)
        self.provisioner = AgentNodeProvisioner(self.monitor, base=self.agent_base)
        self.factory = AgentFactory(self.monitor, self.provisioner)
        self.shell_executor = DockerCommandExecutor(
            base_dir=self.agent_base,
            image=os.environ.get("AVRONE_LATTICE_DOCKER_IMAGE", "python:3.12-slim"),
        )
        self.shell = ShellGateway(
            workdir=self.agent_base,
            executor=self.shell_executor,
            workdir_resolver=self.provisioner.workdir_for_agent,
            permission_resolver=self.provisioner.tools_for_agent,
        )
        self.research = ResearchTools()
        self.eureka_log: List[Dict] = []
        self.edge_results: List[Dict] = []
        os.makedirs(self.workdir, exist_ok=True)
        # mirror point: also keep a repo-root-relative artifacts dir
        self.artifacts = Path(os.getcwd()) / "artifacts"
        self.artifacts.mkdir(parents=True, exist_ok=True)

    async def run(self, seed_agents: List[Dict[str, str]] = None) -> Dict[str, Any]:
        seed_agents = seed_agents or [
            {"name": "Atlas", "role": "researcher",
             "instructions": "Research live sources on agent orchestration. Cite URLs."},
            {"name": "Forge", "role": "builder",
             "instructions": "Run real build/test cycles. Fix every failure with the gateway."},
            {"name": "Prism", "role": "analyst",
             "instructions": "Critique peers from their live thinking logs. Find state churn."},
            {"name": "Sentinel", "role": "reviewer",
             "instructions": "Audit the real shell audit trail. Flag every blocked command."},
        ]
        for s in seed_agents:
            self.factory.create(**s)
        self.factory.spawn_child("Forge", "Bolt", "builder", "Terminal automation specialist.")
        self.factory.spawn_child("Atlas", "Scout", "researcher", "GitHub research specialist.")

        start = time.time()
        round_num = 0
        # Run one bounded shell capability probe before network research can consume
        # a short session's budget. This is a real attempted edge action: in the
        # absence of Docker it must be recorded as blocked, never executed on host.
        first_shell_edge = next((ec for ec in EDGE_CASES if ec["kind"] == "shell"), None)
        if first_shell_edge is not None:
            await self._inject_live(first_shell_edge)
        while time.time() - start < self.duration:
            round_num += 1
            await self._round(round_num)
            if round_num % 2 == 0:
                ec = random.choice(EDGE_CASES)
                await self._inject_live(ec)
            await asyncio.sleep(6)
        return self._finalize(start)

    async def _round(self, n: int):
        nodes = list(self.monitor.nodes.values())
        for node in nodes:
            msgs = await self.monitor.queue.receive(node.agent_id, 3)
            for m in msgs:
                node.messages_received += 1
                node.think(f"LIVE received {m.msg_type.value} from {m.sender_name}: "
                           f"{json.dumps(m.payload)[:120]}")
                if m.msg_type == MessageType.CRITIQUE:
                    node.edge_cases_tested += 1
                    node.think("hardening next output against this critique")
            if node.role == "researcher":
                await self._research_act_live(node)
            elif node.role == "builder":
                await self._build_act_live(node)
            elif node.role == "analyst":
                await self._analyze_act_live(node)
            elif node.role == "reviewer":
                await self._review_act_live(node)
            node.state = NodeState.IDLE

    async def _research_act_live(self, node: AgentNode):
        queries = ["multi-agent LLM orchestration", "PBFT consensus implementation python",
                   "systemd cgroup isolation best practices", "MCP model context protocol spec"]
        q = random.choice(queries)
        grants = set(node.tools)
        web = []
        gh = []
        node.think(f"LIVE research: {q}; delegated tools={sorted(grants)}")
        if not ({"web_search", "github_search", "scrape_url"} & grants):
            node.think("research blocked: this agent has no delegated search, GitHub or scrape tool")
            return
        try:
            # Call each adapter only when that exact capability was delegated.
            if "web_search" in grants:
                web = self.research.web_search(q, 3)
            if "github_search" in grants:
                gh = self.research.github_search(q, "code", 3)
            good_web = [w for w in web if isinstance(w, dict) and "error" not in w and w.get("url")]
            good_gh = [g for g in gh if isinstance(g, dict) and "error" not in g and g.get("html_url")]
            if "scrape_url" in grants and good_web:
                scraped = self.research.scrape_url(good_web[0]["url"], 4000)
                if isinstance(scraped, dict) and not scraped.get("error"):
                    good_web[0]["scraped_excerpt"] = str(scraped.get("content", ""))[:1000]
            if good_web:
                node.eureka(f"live web hit on {q}", {"url": good_web[0]["url"],
                            "title": good_web[0].get("title", "")[:100]})
                self.eureka_log.append(node.discoveries[-1])
                await self.monitor.queue.send(DialogueMessage(
                    msg_id=f"m{time.time_ns()}", sender_id=node.agent_id,
                    sender_name=node.name, recipient_id=None,
                    msg_type=MessageType.KNOWLEDGE,
                    payload={"topic": q, "source": "web", "url": good_web[0]["url"],
                             "title": good_web[0].get("title", "")[:120]}))
                node.messages_sent += 1
            if good_gh:
                node.eureka(f"live GitHub code hit on {q}",
                            {"url": good_gh[0].get("html_url", ""), "stars": good_gh[0].get("stargazers_count")})
                self.eureka_log.append(node.discoveries[-1])
                await self.monitor.queue.send(DialogueMessage(
                    msg_id=f"m{time.time_ns()}", sender_id=node.agent_id,
                    sender_name=node.name, recipient_id=None, msg_type=MessageType.FINDING,
                    payload={"topic": "github", "repo": good_gh[0].get("full_name", ""),
                             "url": good_gh[0].get("html_url", "")}))
                node.messages_sent += 1
            if not good_web and not good_gh:
                node.think(f"granted research tools returned no usable results for {q}; recording negative result")
        except Exception as e:
            node.think(f"research act crashed: {type(e).__name__}: {str(e)[:160]}")
            node.state = NodeState.FAILED
            await asyncio.sleep(0.5)
            node.state = NodeState.RECOVERING
            node.recoveries += 1
            node.think("recovered; will retry only within the same delegated tool grants")

    async def _build_act_live(self, node: AgentNode):
        node.think("LIVE build cycle: python sanity + pytest discovery")
        e1 = self.shell.execute(node.name, "python3 -c 'import ast,sys; print(\"ok\", sys.version_info[:2])'")
        node.edge_cases_tested += 1
        if e1.exit_code == 0:
            node.think(f"python ok: {e1.stdout.strip()[:80]}")
        else:
            node.think(f"python failed rc={e1.exit_code} fix_attempted={e1.fix_attempted} "
                       f"verified_fix={e1.fix_applied} err={e1.stderr[:100]}")
            if e1.auto_fixed:
                node.fixes_applied += 1
                node.eureka("auto-fix healed a build failure", {"fix": e1.fix_applied, "rc_after": e1.exit_code})
                self.eureka_log.append(node.discoveries[-1])
            elif not e1.allowed:
                node.think("shell action was blocked by runtime policy; no fix is counted")
            else:
                node.think("command failed; no verified remediation was applied")
        e2 = self.shell.execute(node.name, "ls -la . | head -10")
        node.edge_cases_tested += 1
        if e2.exit_code == 0 and e2.stdout.strip():
            node.think(f"workspace listing: {e2.stdout.strip()[:100]}")
            if random.random() < 0.25:
                node.eureka("verified live workspace contents via shell", {"files": e2.stdout.strip()[:200]})
                self.eureka_log.append(node.discoveries[-1])

    async def _analyze_act_live(self, node: AgentNode):
        peers = [n for n in self.monitor.nodes.values() if n.agent_id != node.agent_id]
        if not peers:
            return
        peer = random.choice(peers)
        recent = list(peer.thinking_log)[-5:]
        churn = sum(1 for t in recent if "received" in t.get("thought", ""))
        node.think(f"LIVE analyzing {peer.name}: {len(recent)} recent thoughts, {churn} receive-churn")
        if churn >= 3:
            critique = (f"{peer.name} shows receive-churn: {churn}/5 recent thoughts are "
                       f"inbound message handling with no resolution step")
            node.eureka("detected live state churn pattern in peer", {"peer": peer.name, "churn": churn})
            self.eureka_log.append(node.discoveries[-1])
            await self.monitor.queue.send(DialogueMessage(
                msg_id=f"m{time.time_ns()}", sender_id=node.agent_id, sender_name=node.name,
                recipient_id=peer.agent_id, msg_type=MessageType.CRITIQUE,
                payload={"critique": critique, "evidence": [t["thought"][:80] for t in recent]}))
            node.messages_sent += 1
        else:
            node.think(f"{peer.name} thinking log looks healthy; no critique warranted")

    async def _review_act_live(self, node: AgentNode):
        node.think("LIVE auditing shell gateway trail")
        audit = self.shell.audit
        blocked = [a for a in audit if not a.allowed]
        fixed = [a for a in audit if a.auto_fixed]
        fix_attempts = [a for a in audit if a.fix_attempted]
        failed_fixes = [a for a in fix_attempts if not a.auto_fixed]
        if blocked or fix_attempts:
            node.eureka(
                f"LIVE shell audit: {len(blocked)} blocked, {len(fixed)} verified fixes, "
                f"{len(failed_fixes)} failed or blocked remediation attempts",
                {
                    "blocked": len(blocked),
                    "auto_fix_attempted": len(fix_attempts),
                    "auto_fixed_verified": len(fixed),
                    "auto_fix_failed_or_blocked": len(failed_fixes),
                },
            )
            self.eureka_log.append(node.discoveries[-1])
            await self.monitor.queue.send(DialogueMessage(
                msg_id=f"m{time.time_ns()}", sender_id=node.agent_id, sender_name=node.name,
                recipient_id=None, msg_type=MessageType.FINDING,
                payload={
                    "topic": "security",
                    "blocked": len(blocked),
                    "auto_fix_attempted": len(fix_attempts),
                    "auto_fixed_verified": len(fixed),
                    "auto_fix_failed_or_blocked": len(failed_fixes),
                    "sample_blocked": blocked[-1].cmd[:120] if blocked else "",
                    "sample_fix_failure": failed_fixes[-1].stderr[:160] if failed_fixes else "",
                }))
            node.messages_sent += 1
        node.edge_cases_tested += 1

    async def _inject_live(self, ec: Dict):
        node = random.choice(list(self.monitor.nodes.values()))
        node.think(f"LIVE EDGE INJECTION: {ec['id']}")
        node.edge_cases_tested += 1
        t0 = time.time()
        try:
            required_tool = ec.get("required_tool") if ec["kind"] == "research" else None
            if required_tool and required_tool not in set(node.tools):
                elapsed = round(time.time() - t0, 2)
                rec = {
                    "edge": ec["id"], "agent": node.name, "elapsed_s": elapsed,
                    "ok": False, "status": "blocked", "required_tool": required_tool,
                    "blocked_reason": "tool was not explicitly delegated to this agent",
                }
                node.think(f"edge {ec['id']} blocked: missing delegated tool {required_tool}")
                self.edge_results.append(rec)
                return
            if ec["kind"] == "research":
                result = ec["action"](self.research)
            else:
                result = ec["action"](self.shell, node.name)
            elapsed = round(time.time() - t0, 2)
            rec = {"edge": ec["id"], "agent": node.name, "elapsed_s": elapsed,
                   "ok": True, "result_preview": str(result)[:300]}
            if ec["kind"] == "shell" and hasattr(result, "allowed"):
                rec["ok"] = bool(result.allowed and result.exit_code == 0)
                rec["status"] = (
                    "blocked" if not result.allowed
                    else "passed" if result.exit_code == 0
                    else "failed"
                )
                if not result.allowed:
                    rec["blocked_reason"] = str(result.stderr)[:240]
                elif result.exit_code != 0:
                    rec["failure_reason"] = str(result.stderr or result.stdout)[-240:]
            if ec["kind"] == "shell" and hasattr(result, "exit_code"):
                rec["rc"] = result.exit_code
                rec["auto_fix_attempted"] = bool(result.fix_attempted)
                rec["auto_fixed"] = result.auto_fixed
                rec["fix_attempted"] = result.fix_attempted
                rec["fix"] = result.fix_applied
                if result.fix_attempted and not result.auto_fixed:
                    rec["remediation_status"] = "failed_or_blocked"
                    rec["remediation_error"] = str(result.stderr)[-240:]
                if result.auto_fixed:
                    node.fixes_applied += 1
                    node.eureka(f"LIVE auto-fix on {ec['id']}", {"fix": result.fix_applied,
                                "rc_after": result.exit_code})
                    self.eureka_log.append(node.discoveries[-1])
                    await self.monitor.queue.send(DialogueMessage(
                        msg_id=f"m{time.time_ns()}", sender_id=node.agent_id,
                        sender_name=node.name, recipient_id=None,
                        msg_type=MessageType.FIX,
                        payload={"edge": ec["id"], "fix": result.fix_applied,
                                 "rc_after": result.exit_code}))
                    node.messages_sent += 1
                elif not result.allowed:
                    node.think(f"edge {ec['id']} blocked by runtime policy; no fix counted")
                elif result.exit_code != 0:
                    node.think(f"edge {ec['id']} failed; no verified fix was applied")
            node.think(f"edge {ec['id']} handled in {elapsed}s: {str(result)[:100]}")
        except Exception as e:
            elapsed = round(time.time() - t0, 2)
            rec = {"edge": ec["id"], "agent": node.name, "elapsed_s": elapsed,
                   "ok": False, "error": str(e)[:200], "tb": traceback.format_exc()[:400]}
            node.think(f"edge {ec['id']} THREW: {e}; entering recovery")
            node.state = NodeState.FAILED
            await asyncio.sleep(0.3)
            node.state = NodeState.RECOVERING
            node.recoveries += 1
            node.think("recovery complete; state machine reset, last thought preserved")
            node.eureka(f"LIVE crash-recovery on {ec['id']}", {"error": str(e)[:120]})
            self.eureka_log.append(node.discoveries[-1])
        self.edge_results.append(rec)
        node.edge_cases_tested += 1

    def _finalize(self, start: float) -> Dict[str, Any]:
        snap = self.monitor.snapshot()
        snap["duration_s"] = round(time.time() - start, 1)
        snap["eureka_log_count"] = len(self.eureka_log)
        snap["shell_audit_entries"] = len(self.shell.audit)
        snap["verified_fixes_applied"] = sum(n.fixes_applied for n in self.monitor.nodes.values())
        snap["recoveries"] = sum(n.recoveries for n in self.monitor.nodes.values())
        snap["edge_cases_injected"] = len(self.edge_results)
        snap["edge_results"] = self.edge_results[-20:]
        snap["agents_created"] = self.factory.list_agents()
        snap["shell_capability"] = self.shell.capability_status()
        snap["runtime_summary"] = {
            "orchestration": "in_process",
            "independent_agent_processes": "adapter_required",
            "systemd_per_agent": "unsupported_in_current_runtime",
            "mcp_per_agent": "not_started",
            "network_egress": "disabled_in_shell_containers",
            "host_shell_fallback": "denied",
        }
        # write live snapshot to normalized workdir AND artifacts mirror
        out = str(Path(self.workdir) / "SNAPSHOT_LIVE.md")
        with open(out, "w") as f:
            f.write("# LIVE SESSION SNAPSHOT\n\n")
            f.write(f"duration={snap['duration_s']}s eurekas={snap['eureka_log_count']} "
                    f"edges={snap['edge_cases_injected']} audit={snap['shell_audit_entries']}\n\n")
            f.write(self.monitor.render_collusion_log(80))
            f.write("\n\n## EDGE RESULTS\n")
            for r in self.edge_results[-20:]:
                f.write(f"- {r.get('edge')} via {r.get('agent')}: ok={r.get('ok')} "
                        f"{r.get('elapsed_s')}s {str(r)[:150]}\n")
        # mirror into artifacts dir for CI pickup
        try:
            (self.artifacts / "SNAPSHOT_LIVE.md").write_text(Path(out).read_text())
        except Exception:
            pass
        snap["snapshot_file"] = out
        snap["workdir"] = self.workdir
        return snap

if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--minutes", type=int, default=10)
    p.add_argument("--duration", type=int, default=None)
    args = p.parse_args()
    dur = args.duration if args.duration else args.minutes * 60
    runner = SessionRunner(duration_s=dur)
    result = asyncio.run(runner.run())
    print(json.dumps(result, indent=2, default=str))
    print("\n" + runner.monitor.render_collusion_log(80))
    print("\nShell audit (last 15):")
    print(runner.shell.audit_log().split("\n")[-15:])
