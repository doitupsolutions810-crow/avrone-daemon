# Avrone Daemon — Platform Event v1

The adapter verifies the signed event envelope produced by Crow OS and the
TrainLLM platform-event signer. It is deliberately a verifier only: it does
not dispatch an action, create a job, or grant a tool capability.

## Trust registry

The service owner supplies a registry keyed by exact issuer name. Each record
contains the raw 32-byte Ed25519 public key in lowercase hexadecimal and its
key ID: the first 16 lowercase hexadecimal characters of SHA-256 over that
raw key. The registry is not populated from the incoming message.

Unknown issuers, mismatched key IDs, invalid signatures, missing fields, wrong
audience, expiry, invalid payload digest and malformed JSON values are rejected.

## Canonical bytes

The adapter matches Crow OS canonical JSON and TrainLLM platform-event v1:
sorted object keys, compact separators, ASCII escaping, and safe integer
values only. Decimal measurements must travel as canonical decimal strings
with explicit unit and scale.

## Execution contract

A verified event is authenticated, correctly addressed and unexpired. It is
not automatically authorized. Callers must still require an ALLOW decision,
re-check action/resource against local policy, ensure child capabilities are
a subset of parent capabilities, and insert the issuer-scoped idempotency key
into a durable receiver inbox under a transaction before side effects.

A process-local cache is not replay protection. The receiver's inbox is the
authority for duplicate suppression.

## AVRONE-I2 domain payload

When the payload is an AVRONE-I2 event, the signed outer envelope contains
one object matching Crow OS's `avrone-i2.event/v1` contract. The daemon
validates the inner event before returning it to a caller:

- The outer `event_id` equals the inner `event_id`.
- The outer `trace_id` equals the inner `correlation_id`.
- The outer `actor` equals the inner `producer`.
- The outer `action` equals the inner `event_type`.
- The outer `resource` is `task:<task_id>`.
- The outer `idempotency_key` is `<task_id>:<event_id>`.

The inner event has exactly these fields: `schema`, `event_id`,
`occurred_at`, `task_id`, `producer`, `correlation_id`, `event_type`,
`data_classification`, and `payload`. Its timestamp must be timezone-aware;
the event type must be in the Crow OS v1 allow-list; classification is limited
to `public` or `internal`; and the data payload is bounded JSON.

The outer issuance and expiry timestamps are transport-security timestamps;
`occurred_at` remains the domain-event time. A successful verification is
still only authentication and structural validation. It does not create a
durable inbox receipt, authorize a capability, or dispatch work.
