# AVRONE capability mitigation contract

## Purpose

AVRONE should keep useful functions available when a hosting limitation prevents the preferred implementation, but it must never hide the limitation or silently weaken a security boundary. The runtime exposes a read-only capability snapshot at `GET /api/capabilities`.

## Mitigation method

1. **Detect** — inspect the active runner, configuration, registered tools and declared runtime options. The snapshot does not dial remote providers or infer health from a URL or API key.
2. **Classify** — distinguish ready, degraded, configured-but-unverified, disabled, unsafe-host, unsupported, unavailable and adapter-required capabilities.
3. **Route** — choose an existing safe implementation or name the adapter needed. A fallback must preserve or strengthen the security policy.
4. **Verify** — state a testable success criterion and require execution evidence before changing a capability to ready.
5. **Checkpoint** — retain the current state, evidence and unresolved limitations so an operator can resume after an adapter or infrastructure change.

## Status semantics

| Status | Meaning | Operator action |
|---|---|---|
| ready / available | The capability is present under the currently observed runtime conditions. | Confirm its workload-specific tests before production use. |
| degraded / partial | A restricted subset works, but some isolation or quality properties are missing. | Use only within the stated limitation; apply the listed mitigation. |
| configured_unverified / registered_unverified | Configuration or tool registration exists, but a live connectivity or health check has not been performed. | Run an explicit bounded health check. |
| available_unverified | The local tool is registered; its external dependency has not been probed. | Run a source-attributable test. |
| opt_in / pending | A feature exists but is not enabled in the active runtime revision. | Enable it deliberately and run its acceptance tests. |
| disabled / blocked | Policy or configuration currently prevents use. | Do not bypass policy; change it through an operator-approved configuration. |
| unsafe_host | Execution would run under the daemon's host OS identity. | Block agent shell; use a verified container runtime. |
| unsupported / adapter_required | The current runtime does not implement the feature. | Install or build the named adapter; do not claim support before verification. |
| unavailable / unconfigured | The integration or dependency has not been configured or registered. | Configure it with least privilege. |

## Current capability boundaries

- **Agent shell:** safe only when commands execute in a verified Docker-backed agent home or isolated per-command container. A LocalRunner process is host execution, not an isolation boundary.
- **Per-agent containers:** dedicated persistent Docker homes are the default with a Docker runner; `AVRONE_AGENT_CONTAINER=off` is an explicit legacy opt-out. Container creation is lazy, so the capability is configured-but-unverified until each agent's first-use provision/health check succeeds.
- **Systemd per agent:** unsupported by the present agent-home container, which does not boot systemd. Use a dedicated VM/systemd adapter only for workloads that require service management.
- **Research network vs. direct shell egress:** `AVRONE_ALLOW_NETWORK` controls server-side search/fetch tools. Newer runtimes add `AVRONE_AGENT_ALLOW_NETWORK` for direct Docker agent-shell egress, defaulting off; older runtimes inherit the old node-wide network policy. Enabling direct egress still applies a shared node/container policy, not a per-agent destination allowlist.
- **Per-agent egress allowlists:** unsupported in the current runtime. Keep direct agent-shell networking off and route research through search/fetch/MCP tools. If direct network access is required, use an egress proxy/firewall adapter keyed to each agent identity, with DNS rebinding and private-address protections.
- **Model provider:** mock mode is explicitly not a live model connection. Live provider settings remain unverified until a bounded authenticated probe succeeds.
- **Search and MCP:** registration is not proof that a remote service is healthy. Use explicit self-tests and preserve source/tool provenance.
- **GitHub research:** the daemon's local tool registry does not imply a GitHub connector. Configure a read-only adapter; keep repository writes approval-gated.
- **Agent dialogue:** typed same-run dialogue is available only when the matching peer-discovery and message tools are registered. A pending feature is not shown as enabled.

## Approval and evidence rules

- No fallback may grant host access, privilege, broader network reach, new secrets or external write permissions.
- Agent children inherit only permissions explicitly delegated by their parent.
- Credentials are never included in capability evidence, logs or responses.
- Capability status changes require a successful health check and the relevant tests; an API key being present is not a health check.
- Test results must include the exact commit, environment declaration, suite, outcome and reproducible evidence link.
- The registry is descriptive and read-only. It does not itself grant permissions, enable features or launch agents.

## Acceptance criteria

1. The API is local/admin gated and emits no credentials or secret values.
2. Each capability has status, enabled flag, summary, mitigation, success criteria and evidence.
3. Docker and host execution are reported differently.
4. Per-agent systemd and per-agent egress allowlists are explicitly unsupported until implemented.
5. Mock mode, unprobed providers, MCP registration and missing GitHub adapters are not mislabeled as connected.
6. Tests cover missing tools, disabled policies, host runner, Docker runner, partial per-agent isolation, unsupported features and malformed/partial bootstrap state.
