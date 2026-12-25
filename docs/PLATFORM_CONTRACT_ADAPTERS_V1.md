# AVRONE platform contract adapters v1

Crow OS is the canonical owner of the platform schemas. AVRONE vendors the execution-envelope and memory-record schemas in `schemas/` so the daemon can validate records without a runtime dependency on the Crow OS package.

- `JobQueue.enqueue(..., execution=...)` binds a durable SQLite queue row ID to an `execution-envelope/1` object before insertion. Existing enqueue calls without the optional keyword remain unchanged.
- New local memory rows carry `memory_version: 1`, a UUID `record_id`, `source_kind`, confidence, sensitivity and a bounded provenance object.
- Legacy JSONL rows without `memory_version` remain readable without rewriting them.
- Signed fleet memory synchronization forwards v1 provenance while the existing `source` field continues to identify the sending node. The `source_kind` field records how the fact was produced.
- Invalid v1 rows are rejected; remote memory still lands only in `fleet:<sender>/<namespace>`, never in a local namespace.

No new broker or database is required: the durable SQLite job queue and locked JSONL memory store remain authoritative.

## Asset-reference conformance

AVRONE vendors Crow OS's canonical `asset-reference/1` schema and conformance vectors at
`schemas/asset-reference-v1.schema.json` and
`schemas/conformance/asset-reference-v1.json`. The adapter validates metadata only;
the storage-owning service remains responsible for authorization, URI resolution and
binary integrity. All shared valid and invalid vectors are exercised in CI.

## Provenance-aware agent recall

The memory_recall tool searches only the calling agent's local namespace. It filters out restricted records by default, supports source_kind, min_confidence and sensitivity filters, and weights lexical matches by the record's confidence. It does not return provenance values or source references in the prompt.

Redis Iris history currently does not store per-record sensitivity. Therefore its semantic recall is not mixed into filtered agent recall by default. An operator may explicitly opt into the unclassified, owner-scoped Iris supplement with AVRONE_IRIS_AGENT_RECALL_UNCLASSIFIED=true; that choice should be limited to deployments that have classified the source transcripts appropriately.


Legacy memory rows are treated as `source_kind=legacy`, `confidence=0.50`, and `sensitivity=private` for agent recall even if they contain similarly named, unversioned metadata fields. A v1 row is the only authority for provenance metadata. Invalid confidence values and numeric overflows are excluded or rejected without crashing recall.
