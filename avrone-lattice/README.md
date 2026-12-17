# Avrone Lattice — Orchestration Layer

Per-agent nodes with systemd isolation, dialogue queues, shell gateway,
research tools, and a session runner that stress-tests edge cases and
captures agent collusion + eureka moments.

## Quick start

```bash
cd avrone-lattice
python3 session_runner.py --minutes 10
```

## Layout

- `lattice_core.py` — node graph, dialogue bus, monitor, collusion log renderer
- `agent_node.py` — per-agent provisioning (systemd unit, cgroup, env, MCP, terminal)
- `shell_gateway.py` — allowlisted shell with audit trail and auto-fix
- `research_tools.py` — web search, scraping, GitHub search, unified search bar
- `agent_factory.py` — create/name/instruct agents; spawn children
- `session_runner.py` — 10-minute autonomous run with edge-case injection
- `systemd/avrone-agent@.service` — unit template for isolated agent nodes
- `config/lattice.toml` — resource and behavior configuration
- `SNAPSHOT.md` — success criteria and how to read the collusion log

## Agent communication

Agents speak via typed `DialogueMessage`s: task, finding, question, fix,
eureka, knowledge, heartbeat, critique. The lattice monitor renders the
full collusion log so you can follow their thinking.
