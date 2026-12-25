# AVRONE platform contract adapters v1

Crow OS is the canonical owner of the platform schemas. AVRONE vendors the execution-envelope and memory-record schemas in `schemas/` so the daemon can validate records without a runtime dependency on the Crow OS package.

- `JobQueue.enqueue(..., execution=...)` binds a durable SQLite queue row ID to an `execution-envelope/1` object before insertion. Existing enqueue calls without the optional keyword remain unchanged.
- New local memory rows carry `memory_version: 1`, a UUID `record_id`, `source_kind`, confidence, sensitivity and a bounded provenance object.
- Legacy JSONL rows without `memory_version` remain readable without rewriting them.
- Signed fleet memory synchronization forwards v1 provenance while the existing `source` field continues to identify the sending node. The `source_kind` field records how the fact was produced.
- Invalid v1 rows are rejected; remote memory still lands only in `fleet:<sender>/<namespace>`, never in a local namespace.

No new broker or database is required: the durable SQLite job queue and locked JSONL memory store remain authoritative.

## Multimodal asset references

Crow OS remains the canonical owner of `asset-reference/1`; AVRONE vendors `schemas/asset-reference-v1.schema.json` and validates references with the stdlib-only `avrone.asset_contract` adapter. The adapter checks the public metadata contract only. It does not dereference `storage_uri`, open arbitrary paths, or claim that the remote binary bytes have been verified. A consumer must use the owning service's authenticated content endpoint and its integrity checks.
