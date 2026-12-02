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
