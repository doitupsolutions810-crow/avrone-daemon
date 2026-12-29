# Capability gate operations

AVRONE's capability gate has three modes:

- `off` (default): no capability-gate receipts and no change to tool calls.
- `audit`: record signed allow/deny observations, but do not refuse a tool call.
- `enforce`: refuse tool calls not covered by the caller's signed capability.

The gate is an authorization boundary. Roll it out deliberately; do not switch a production node to `enforce` before validating its tool inventory and a narrow policy in a test environment.

## Provision a stable signing secret

The capability and receipt MAC key is selected in this order:

1. `AVRONE_CAPGATE_KEY`
2. `AVRONE_FLEET_TOKEN`
3. a random key held only by this process

The third option is intentionally a compatibility fallback, not a durable production identity. If the gate is in `audit` or `enforce` mode and only the process-random key is available, AVRONE emits a warning. Capabilities and receipt chains made with that key cannot be verified after a restart or by another node.

Generate a high-entropy secret locally:

```bash
openssl rand -hex 32
```

Store the generated value in the process environment or a secret manager as `AVRONE_CAPGATE_KEY`. Do not commit it, paste it into an issue, or place it in agent-visible files. Protect any local environment file containing it with owner-only permissions (for example, `chmod 600 .env`).

For a fleet that intentionally shares the same capgate trust domain, configure the same stable key on the participating nodes using the approved secret-distribution mechanism. Do not reuse the key across unrelated installations.

The key signs both capability objects and the local receipt chain. Replacing it without a planned migration makes older receipt signatures unverifiable under the new key. Preserve the old key and its audit records according to your retention policy; this repository does not currently implement automatic multi-key receipt verification or seamless key rotation.

## Roll out without surprising agents

1. Inventory the exact registered tool identifiers and agent roles/names that should receive them.
2. Set a stable `AVRONE_CAPGATE_KEY` before enabling `audit`.
3. Set `AVRONE_CAPGATE=audit` and inspect the resulting receipt chain and denied/allowed outcomes. Audit mode is observational; it does not block calls.
4. Define an explicit `AVRONE_CAPGATE_POLICY` JSON object using exact tool identifiers. The object may key grants by agent name or role, with `*` as the fallback.
5. Test the policy against allowed and denied cases in an isolated environment.
6. Only after that test, set `AVRONE_CAPGATE=enforce` for a controlled deployment and verify the receipt chain again.

**Important default-policy behavior:** when no valid policy is configured, the default root policy is `{"*":["*"]}`. Enabling `enforce` alone therefore does not create a least-privilege policy. An explicit policy with a restrictive fallback is required. A policy entry should list only tools that the named agent/role needs; use an empty fallback list when no other agent should inherit a grant.

Example policy shape (replace the placeholders with tool IDs returned by the running installation):

```json
{
  "Researcher": ["<exact-read-tool-id>"],
  "Reviewer": ["<exact-review-tool-id>"],
  "*": []
}
```

Do not copy tool names from an example or another installation without checking the live registry.

## Verify before and after a change

- Check the active mode and resolved policy in the running process configuration.
- Use `verify_chain(data_dir)` / the `/api/capgate` status surface to validate the receipt chain where exposed.
- Confirm the receipt file contains argument/output digests rather than raw argument or output contents.
- Re-test child-agent attenuation: a child must not receive rights its parent does not hold, and expiry must not be extended.
- Keep a known-good key backup under the operator's secret-management policy before any planned key change.

An audit receipt or valid HMAC proves integrity relative to the configured key; it does not prove that an agent's conclusion is factually correct. Governance, independent review, and source evidence remain separate requirements.
