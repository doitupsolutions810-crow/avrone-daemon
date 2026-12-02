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

## Durable receiver inbox

`avrone.platform_event_inbox.PlatformEventInbox` is the receiver-side
admission boundary. Its `receive()` method verifies the Ed25519 transport
envelope and the embedded AVRONE-I2 domain event before opening a write
transaction. It then uses a private SQLite database (directory mode 0700,
database mode 0600) and `BEGIN IMMEDIATE` to serialize concurrent deliveries.

The replay key is the pair `(issuer, idempotency_key)`. A first valid delivery
is stored as `accepted`. The same logical event is stored once and subsequent
deliveries return `duplicate` while incrementing the delivery count. A sender
that reuses the same issuer/key for different signed logical content creates
an audit record in `platform_event_conflicts` and receives an
`InboxConflict`; the original first-seen event is not replaced.

Transport issue/expiry timestamps and signature bytes are excluded from the
logical identity digest, so a legitimate retry can be re-signed or re-issued
without becoming a false conflict. Domain identity, action/resource,
capabilities, decision, evidence and payload remain bound into the digest.

This component is intentionally admission-only. It has no dispatch or execute
method. Even an `ALLOW` decision is not sufficient to run work: a later
consumer must independently check local authorization and capability
attenuation, claim the durable inbox row under a lease/transaction, and record
an outcome before acknowledging downstream side effects. `DENY` and `HOLD`
events can be retained for audit but cannot start work.

## Lease-based consumer and durable outcome

Inbox schema v2 adds `state`, `lease_owner`, a random `lease_token`,
`lease_until`, `attempts`, `next_attempt_at`, `last_error`,
`receipt_json`, and `completed_at`. Existing v1 inbox databases are
migrated transactionally while preserving first-seen rows and delivery counts.

`claim_next(worker_id)` atomically leases the oldest due `ALLOW` event.
`DENY` and `HOLD` rows are recorded as terminal audit states and can never
be claimed. A lease can be reclaimed after expiry. Every claim receives a new
unpredictable token; completion, rejection, failure, and lease-renewal updates
must present the currently active token and an unexpired lease. Long-running
executors can call the lease-renewal callback supplied by the consumer. A stale
worker therefore cannot renew or overwrite the outcome of a newer lease owner.

`PlatformEventConsumer` is a separate adapter around the inbox. It asks an
injected local policy function to authorize the action/resource and return
the capabilities granted by the receiver. The event's requested capabilities
must be a subset of that local grant before the executor is called. Policy
denials are durably recorded as `denied`; transient policy or execution
errors return the row to `pending` with a retry time; successful execution
stores a bounded JSON receipt and marks the row `completed`.

Delivery semantics are **at-least-once**, not exactly-once. An executor may
perform an external side effect and then crash before its receipt is committed.
The executor must therefore use the stable `(issuer, idempotency_key)` value
provided by the consumer for downstream deduplication, or commit its side
effect and receipt together in a downstream transactional outbox/inbox. A lease
prevents concurrent ownership of one live attempt; it cannot make an arbitrary
remote side effect atomic with SQLite.
