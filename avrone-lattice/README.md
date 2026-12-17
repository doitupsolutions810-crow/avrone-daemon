# AVRONE Lattice — bounded orchestration layer

The lattice provides named agent records, private per-agent workspaces, typed
dialogue queues, research adapters, edge-case injection and reproducible
collusion snapshots. Its orchestration loop currently runs inside one
controller process; it does **not** claim that every profile is an independent
system service, kernel or network namespace.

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
- Per-agent systemd/VM service management and live per-agent MCP endpoints are
  adapter-required. Provisioning does not run `systemctl` or start host
  processes.

## Research and network boundary

Research calls are brokered by the controller and authorized per agent:
`web_search`, `github_search` and `scrape_url` are separate tool grants.
The broker accepts only HTTP/HTTPS on standard ports, resolves destination
addresses, rejects any non-global/private/reserved result, connects to the
validated IP while preserving hostname TLS verification, revalidates every
redirect, blocks HTTPS downgrade, limits response size and time, and sends a
GitHub token only to the exact `api.github.com` host. It is not an independent
per-agent network namespace. A future egress-proxy/VM adapter is required for
per-agent firewall and DNS policy at the OS level.

## Quick start

Run the bounded lattice harness:

```bash
python3 avrone-lattice/session_runner.py --minutes 10
```

To enable agent shell, install and start Docker, pre-load the configured
`python:3.12-slim` image, then run with a writable per-agent workspace.
The executor checks daemon health and image availability before each command.
No image is pulled automatically. When Docker is unavailable, the lattice
continues in degraded mode and records shell commands as blocked.

## Layout

- `lattice_core.py` — node graph, dialogue bus, monitor and collusion log
- `agent_node.py` — profile/workspace provisioning and truthful runtime state
- `shell_gateway.py` — allowlist plus Docker-only command executor
- `research_tools.py` — public-destination egress broker, search and GitHub adapters
- `agent_factory.py` — named profiles, custom instructions and attenuated child grants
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

## Private lattice API and operator-safe activity

All standalone lattice API routes require the dedicated `AVRONE_LATTICE_ADMIN_TOKEN`; without it the API fails closed. Send the token in the `X-Lattice-Admin-Token` header. Keep it in server-side secret configuration only; never put it in browser code or logs. Remote deployments also require TLS, a trusted reverse proxy, rate limiting and network controls.

The operator activity route returns bounded event summaries, runtime status and verification counters. The legacy `/agents/{name}/thinking` endpoint returns HTTP 410. Private reasoning is not exposed. Eureka responses are bounded and filter evidence to a small allowlist of safe fields. The lattice monitor remains in-memory; it is not a replacement for the durable Agent Studio profile and conversation store.


## Dialogue and monitor APIs

- `GET /dialogue/messages?last=50` returns a bounded view of typed same-run messages. It preserves sender/recipient, type, timestamp, acknowledgment and safe evidence fields; raw critique excerpts, command contents, prompt/instruction fields and credential-like values are excluded.
- `GET /dialogue/knowledge` reads the real queue knowledge index.
- `GET /monitor/snapshot` returns agent state, runtime capability declarations, counters, safe events and queue counts. It does not return private instructions, environment secrets or raw thought logs.
- All routes require `X-Lattice-Admin-Token` matching `AVRONE_LATTICE_ADMIN_TOKEN`. Keep the token in server-side secret configuration and deploy behind TLS, a trusted reverse proxy, rate limiting and network controls.
