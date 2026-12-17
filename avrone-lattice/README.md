# AVRONE Lattice — bounded orchestration layer

The lattice provides named agent records, private per-agent workspaces, typed
dialogue queues, research adapters, edge-case injection and reproducible
collusion snapshots. Its orchestration loop currently runs inside one
controller process; it does **not** claim that every profile is an independent
system service or a separate kernel.

## Execution and isolation boundary

- Agent profiles and workspace directories are private (0700); profile and
  environment files are private (0600).
- Shell commands are blocked unless a verified Docker daemon and an already
  available local image can launch an ephemeral container for that agent.
- Every command container mounts exactly one agent workspace, runs with
  `--network none`, CPU/memory/PID limits, dropped Linux capabilities,
  `no-new-privileges`, and a read-only container root.
- The Docker socket is never mounted into an agent container. The executor
  never auto-pulls images and never falls back to a host shell.
- Without Docker or the configured image, agent shell is reported as blocked.
  The research adapters are separate; shell networking is not enabled.
- Per-agent systemd/VM service management and live per-agent MCP endpoints are
  adapter-required. Provisioning does not run `systemctl`, start host
  processes, or claim those services are active.

## Quick start

Run the bounded lattice harness:

```bash
python3 avrone-lattice/session_runner.py --minutes 10
```

To enable agent shell, install and start Docker, pre-load the configured
`python:3.12-slim` image, then run with a writable per-agent workspace. The
executor checks daemon health and image availability before every command.
No image is pulled automatically. When Docker is unavailable, the lattice
continues its research/dialogue/monitoring work in degraded mode and records
shell commands as blocked.

## Layout

- `lattice_core.py` — node graph, dialogue bus, monitor and collusion log
- `agent_node.py` — profile/workspace provisioning and truthful runtime state
- `shell_gateway.py` — allowlist plus Docker-only command executor
- `research_tools.py` — web search, scraping and GitHub research adapters
- `agent_factory.py` — named profiles, custom instructions and child records
- `session_runner.py` — bounded orchestration loop, edge-case injection, evidence snapshot
- `systemd/avrone-agent@.service` — inert placeholder; not installed by the provisioner
- `config/lattice.toml` — resource and adapter policy
- `SNAPSHOT.md` — evidence fields and collusion-log interpretation

## Agent communication

Agents exchange typed `DialogueMessage` records (task, finding, question,
fix, eureka, knowledge, heartbeat and critique). The monitor renders
operator-visible work summaries and evidence. The log is not private
chain-of-thought. Profiles created by the provisioner are records; the
controller's session loop is the active orchestrator until a separate worker
runtime is connected.
