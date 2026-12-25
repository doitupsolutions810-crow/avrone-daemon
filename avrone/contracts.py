"""AVRONE adapter for the shared execution-envelope/1 contract.

Crow OS owns the canonical JSON Schema. This stdlib-only validator mirrors the
wire invariants needed before an envelope is persisted to the durable job queue.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

EXECUTION_CONTRACT = "execution-envelope/1"
RUNTIMES = {"crow-os", "avrone", "grok-bot", "external"}
_RESOURCE_BOUNDS = {
    "cpu_limit": (0, 256, "number"),
    "memory_mb": (64, 1_048_576, "integer"),
    "gpu_count": (0, 64, "integer"),
    "timeout_seconds": (1, 604_800, "integer"),
}


class ExecutionContractError(ValueError):
    pass


def _timestamp(value: Any, name: str) -> datetime:
    if not isinstance(value, str) or not value or len(value) > 64:
        raise ExecutionContractError(f"{name} must be an ISO-8601 timestamp")
    try:
        out = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ExecutionContractError(f"{name} must be an ISO-8601 timestamp") from None
    if out.tzinfo is None:
        raise ExecutionContractError(f"{name} must include a timezone")
    return out


def validate_execution_envelope(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ExecutionContractError("execution envelope must be an object")
    allowed = {
        "contract_version", "job_id", "trace_id", "parent_job_id", "agent_id",
        "runtime", "mode", "objective", "requested_model", "resources",
        "deadline_at", "idempotency_key", "created_at", "metadata",
    }
    if set(value) - allowed:
        raise ExecutionContractError("unknown execution-envelope fields")
    if value.get("contract_version") != EXECUTION_CONTRACT:
        raise ExecutionContractError("unsupported execution-envelope contract_version")
    for name, limit in (("job_id", 128), ("objective", 10_000)):
        v = value.get(name)
        if not isinstance(v, str) or not v.strip() or len(v) > limit:
            raise ExecutionContractError(f"{name} must be a non-empty string of at most {limit} characters")
    tid = value.get("trace_id")
    try:
        if not isinstance(tid, str) or str(uuid.UUID(tid)) != tid.lower():
            raise ValueError
    except (ValueError, AttributeError):
        raise ExecutionContractError("trace_id must be a canonical UUID") from None
    if value.get("runtime") not in RUNTIMES:
        raise ExecutionContractError("runtime is not supported")
    for name, limit in (("parent_job_id", 128), ("agent_id", 80), ("mode", 64),
                        ("requested_model", 128), ("idempotency_key", 200)):
        v = value.get(name)
        if v is not None and (not isinstance(v, str) or not v.strip() or len(v) > limit):
            raise ExecutionContractError(f"{name} is invalid")
    created = _timestamp(value.get("created_at"), "created_at")
    deadline = value.get("deadline_at")
    if deadline is not None and _timestamp(deadline, "deadline_at") < created:
        raise ExecutionContractError("deadline_at cannot precede created_at")
    resources = value.get("resources", {})
    if not isinstance(resources, dict):
        raise ExecutionContractError("resources must be an object")
    for name, v in resources.items():
        if name not in _RESOURCE_BOUNDS:
            raise ExecutionContractError(f"unknown resource limit: {name}")
        lo, hi, kind = _RESOURCE_BOUNDS[name]
        if isinstance(v, bool) or (kind == "integer" and not isinstance(v, int)) or (
            kind == "number" and not isinstance(v, (int, float))
        ) or not lo < v <= hi:
            raise ExecutionContractError(f"invalid resources.{name}")
    metadata = value.get("metadata", {})
    if not isinstance(metadata, dict) or len(metadata) > 32:
        raise ExecutionContractError("metadata must be an object with at most 32 fields")
    for key, v in metadata.items():
        if not isinstance(key, str) or not key or len(key) > 64 or any(
            secret in key.lower() for secret in ("password", "secret", "token", "credential", "api_key", "api-key", "private_key")
        ):
            raise ExecutionContractError("metadata contains an invalid or secret-like field name")
        if v is not None and not isinstance(v, (str, int, float, bool)):
            raise ExecutionContractError(f"metadata.{key} must be a JSON scalar")
        if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
            raise ExecutionContractError(f"metadata.{key} must be finite")
    out = dict(value)
    out["resources"] = dict(resources)
    out["metadata"] = dict(metadata)
    return out


def build_execution_envelope(job_id: str, objective: str, **options: Any) -> dict[str, Any]:
    allowed = {
        "runtime", "trace_id", "parent_job_id", "agent_id", "mode",
        "requested_model", "resources", "deadline_at", "idempotency_key",
        "metadata", "created_at",
    }
    if set(options) - allowed:
        raise ExecutionContractError("unknown execution-envelope options")
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    envelope = {
        "contract_version": EXECUTION_CONTRACT,
        "job_id": job_id,
        "trace_id": options.pop("trace_id", None) or str(uuid.uuid4()),
        "runtime": options.pop("runtime", "avrone"),
        "objective": objective,
        "created_at": options.pop("created_at", None) or now,
    }
    envelope.update({k: v for k, v in options.items() if v is not None})
    return validate_execution_envelope(envelope)
