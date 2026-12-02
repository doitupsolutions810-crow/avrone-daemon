"""Crow platform event v1 verifier for Avrone Daemon.

Verification only: successful signature validation never dispatches a tool,
creates a job, or grants a capability.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from datetime import datetime
from collections.abc import Mapping
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

SCHEMA_VERSION = 1
SIGNATURE_ALGORITHM = "Ed25519"
MAX_TTL_SECONDS = 300
MAX_CLOCK_SKEW_SECONDS = 30
MAX_PAYLOAD_BYTES = 256 * 1024
MAX_ITEMS = 128
MAX_DEPTH = 32
MAX_SAFE_INTEGER = (1 << 53) - 1
DECISIONS = frozenset({"ALLOW", "DENY", "HOLD"})
HEX_KEY_RE = re.compile(r"^[0-9a-f]{64}$")
KEY_ID_RE = re.compile(r"^[0-9a-f]{16}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{7,64}$")
ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")

BODY_FIELDS = frozenset({
    "schema_version", "event_id", "trace_id", "parent_event_id",
    "idempotency_key", "issuer", "actor", "audience", "issued_at",
    "expires_at", "action", "resource", "capabilities", "decision",
    "payload", "payload_sha256", "source_commits", "evidence",
    "signature_algorithm", "key_id",
})
ENVELOPE_FIELDS = BODY_FIELDS | {"signature"}


class PlatformEventError(ValueError):
    """A platform event is malformed, expired, misrouted or untrusted."""


def _text(value: Any, field: str, *, limit: int = 512) -> str:
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in value)):
        raise PlatformEventError(f"invalid {field}")
    try:
        value.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        raise PlatformEventError(f"invalid UTF-8 in {field}") from None
    return value


def _validate_json_value(value: Any, *, depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        raise PlatformEventError("JSON nesting exceeds the depth limit")
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, str):
        try:
            value.encode("utf-8", errors="strict")
        except UnicodeEncodeError:
            raise PlatformEventError("JSON string contains an unpaired surrogate") from None
        return
    if type(value) is int:
        if abs(value) > MAX_SAFE_INTEGER:
            raise PlatformEventError("JSON integer exceeds the interoperable safe range")
        return
    if isinstance(value, float):
        raise PlatformEventError("platform event numbers must be safe integers; use decimal strings")
    if isinstance(value, list):
        if len(value) > MAX_ITEMS:
            raise PlatformEventError("JSON array exceeds item limit")
        for item in value:
            _validate_json_value(item, depth=depth + 1)
        return
    if isinstance(value, dict):
        if len(value) > MAX_ITEMS:
            raise PlatformEventError("JSON object exceeds property limit")
        for key, item in value.items():
            if (not isinstance(key, str) or not key or len(key) > 128
                    or any(ord(ch) < 0x20 or ord(ch) > 0x7e for ch in key)):
                raise PlatformEventError("JSON object keys must be printable ASCII")
            _validate_json_value(item, depth=depth + 1)
        return
    raise PlatformEventError("payload contains a non-JSON value")


def canonical_event_bytes(value: Any) -> bytes:
    """Exact ASCII canonical JSON bytes used by Crow OS platform event v1."""
    _validate_json_value(value)
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"),
            ensure_ascii=True, allow_nan=False,
        ).encode("ascii")
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError):
        raise PlatformEventError("value cannot be represented as canonical event JSON") from None


def _string_list(value: Any, field: str) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_ITEMS:
        raise PlatformEventError(f"invalid {field}")
    out: list[str] = []
    for item in value:
        item = _text(item, field)
        if item in out:
            raise PlatformEventError(f"duplicate {field} entry")
        out.append(item)
    return sorted(out)


def _source_commits(value: Any) -> dict[str, str]:
    if not isinstance(value, dict) or len(value) > MAX_ITEMS:
        raise PlatformEventError("invalid source_commits")
    result: dict[str, str] = {}
    for name, sha in value.items():
        name = _text(name, "source repository", limit=128)
        if not isinstance(sha, str) or not COMMIT_RE.fullmatch(sha):
            raise PlatformEventError("source commit must be a hexadecimal git SHA")
        result[name] = sha
    return dict(sorted(result.items()))


def _validate_body(
    body: Mapping[str, Any],
    *,
    now: int,
    expected_audience: str,
    expected_issuer: str,
    expected_key_id: str,
) -> None:
    if set(body) != BODY_FIELDS:
        raise PlatformEventError("event fields do not match schema version 1")
    if type(body["schema_version"]) is not int or body["schema_version"] != SCHEMA_VERSION:
        raise PlatformEventError("unsupported schema_version")

    for field in ("event_id", "trace_id", "idempotency_key"):
        value = _text(body[field], field, limit=128)
        if not ID_RE.fullmatch(value):
            raise PlatformEventError(f"invalid {field}")
    if body["parent_event_id"] is not None:
        parent = _text(body["parent_event_id"], "parent_event_id", limit=128)
        if not ID_RE.fullmatch(parent):
            raise PlatformEventError("invalid parent_event_id")

    for field in ("issuer", "actor", "audience", "action", "resource", "key_id"):
        _text(body[field], field)
    if body["issuer"] != expected_issuer:
        raise PlatformEventError("wrong event issuer")
    if body["audience"] != expected_audience:
        raise PlatformEventError("wrong event audience")
    if body["key_id"] != expected_key_id:
        raise PlatformEventError("untrusted signing key")

    for field in ("issued_at", "expires_at"):
        if type(body[field]) is not int or body[field] < 0:
            raise PlatformEventError(f"invalid {field}")
    issued_at, expires_at = body["issued_at"], body["expires_at"]
    if issued_at > now + MAX_CLOCK_SKEW_SECONDS:
        raise PlatformEventError("event issued in the future")
    if expires_at < now:
        raise PlatformEventError("event expired")
    if expires_at <= issued_at or expires_at - issued_at > MAX_TTL_SECONDS:
        raise PlatformEventError("invalid event lifetime")

    if not isinstance(body["decision"], str) or body["decision"] not in DECISIONS:
        raise PlatformEventError("invalid policy decision")
    _string_list(body["capabilities"], "capability")
    _source_commits(body["source_commits"])
    _string_list(body["evidence"], "evidence")

    if not isinstance(body["payload"], dict):
        raise PlatformEventError("payload must be an object")
    payload_bytes = canonical_event_bytes(body["payload"])
    if len(payload_bytes) > MAX_PAYLOAD_BYTES:
        raise PlatformEventError("payload exceeds size limit")
    payload_digest = hashlib.sha256(payload_bytes).hexdigest()
    supplied_digest = body["payload_sha256"]
    if not isinstance(supplied_digest, str) or not hmac.compare_digest(supplied_digest, payload_digest):
        raise PlatformEventError("payload digest mismatch")
    if body["signature_algorithm"] != SIGNATURE_ALGORITHM:
        raise PlatformEventError("unsupported signature algorithm")


def verify_platform_event(
    envelope: Mapping[str, Any],
    *,
    trusted_keys: Mapping[str, Mapping[str, str]],
    expected_audience: str,
    now: int | None = None,
) -> dict[str, Any]:
    """Verify an event with an operator-managed issuer-to-key registry.

    A trusted key record has public_key_hex (raw 32-byte Ed25519 public key)
    and key_id (first 16 hex characters of SHA-256 over the raw key). A valid
    return authenticates and routes the envelope; it does not authorize action.
    """
    if not isinstance(envelope, Mapping) or set(envelope) != ENVELOPE_FIELDS:
        raise PlatformEventError("event envelope fields do not match schema")
    issuer = _text(envelope.get("issuer"), "issuer")
    if not isinstance(trusted_keys, Mapping):
        raise PlatformEventError("trusted key registry is unavailable")
    record = trusted_keys.get(issuer)
    if not isinstance(record, Mapping):
        raise PlatformEventError("issuer is not in the trusted key registry")

    public_key_hex = record.get("public_key_hex")
    expected_key_id = record.get("key_id")
    if not isinstance(public_key_hex, str) or not HEX_KEY_RE.fullmatch(public_key_hex):
        raise PlatformEventError("trusted registry contains an invalid public key")
    if not isinstance(expected_key_id, str) or not KEY_ID_RE.fullmatch(expected_key_id):
        raise PlatformEventError("trusted registry contains an invalid key ID")
    public_raw = bytes.fromhex(public_key_hex)
    derived_key_id = hashlib.sha256(public_raw).hexdigest()[:16]
    if not hmac.compare_digest(derived_key_id, expected_key_id):
        raise PlatformEventError("trusted registry key ID does not match its public key")

    signature_hex = envelope.get("signature")
    if not isinstance(signature_hex, str) or not re.fullmatch(r"[0-9a-f]{128}", signature_hex):
        raise PlatformEventError("event signature is missing or malformed")
    body = {key: envelope[key] for key in BODY_FIELDS}
    clock = int(time.time()) if now is None else now
    if type(clock) is not int or clock < 0:
        raise PlatformEventError("now must be a nonnegative integer epoch timestamp")
    _validate_body(
        body, now=clock, expected_audience=expected_audience,
        expected_issuer=issuer, expected_key_id=expected_key_id,
    )
    try:
        Ed25519PublicKey.from_public_bytes(public_raw).verify(
            bytes.fromhex(signature_hex), canonical_event_bytes(body)
        )
    except (InvalidSignature, ValueError, TypeError):
        raise PlatformEventError("event signature does not verify") from None
    return {**body, "signature": signature_hex}


def replay_key(envelope: Mapping[str, Any]) -> str:
    """Stable issuer-scoped key for a durable receiver-owned inbox."""
    issuer = _text(envelope.get("issuer"), "issuer")
    key = _text(envelope.get("idempotency_key"), "idempotency_key", limit=128)
    return hashlib.sha256((issuer + "\0" + key).encode("utf-8")).hexdigest()


AVRONE_I2_SCHEMA = "avrone-i2.event/v1"
AVRONE_I2_EVENT_TYPES = frozenset({
    "research.task.created",
    "research.source.captured",
    "research.claim.proposed",
    "research.claim.verified",
    "research.claim.adjudicated",
    "research.report.published",
    "sandbox.run.started",
    "sandbox.run.completed",
    "sandbox.run.failed",
    "policy.decision",
    "market.price.observed",
})
AVRONE_I2_FIELDS = frozenset({
    "schema", "event_id", "occurred_at", "task_id", "producer",
    "correlation_id", "event_type", "data_classification", "payload",
})


def validate_avrone_i2_event(value: Any) -> dict[str, Any]:
    """Validate the domain event nested inside a signed platform-event v1 envelope.

    This mirrors Crow OS's avrone-i2.event/v1 shape. It validates data only;
    it never grants a capability or executes an event.
    """
    if not isinstance(value, dict) or set(value) != AVRONE_I2_FIELDS:
        raise PlatformEventError("AVRONE-I2 payload fields do not match schema v1")
    if value["schema"] != AVRONE_I2_SCHEMA:
        raise PlatformEventError("unsupported AVRONE-I2 event schema")

    for field in ("event_id", "task_id", "producer", "correlation_id"):
        identifier = _text(value[field], field, limit=128)
        if not ID_RE.fullmatch(identifier):
            raise PlatformEventError(f"invalid AVRONE-I2 {field}")

    occurred_at = _text(value["occurred_at"], "occurred_at", limit=64)
    try:
        parsed = datetime.fromisoformat(
            occurred_at[:-1] + "+00:00" if occurred_at.endswith("Z") else occurred_at
        )
    except ValueError:
        raise PlatformEventError("AVRONE-I2 occurred_at must be ISO-8601") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise PlatformEventError("AVRONE-I2 occurred_at must include a timezone")

    event_type = value["event_type"]
    if not isinstance(event_type, str) or event_type not in AVRONE_I2_EVENT_TYPES:
        raise PlatformEventError("unsupported AVRONE-I2 event type")
    classification = value["data_classification"]
    if not isinstance(classification, str) or classification not in {"public", "internal"}:
        raise PlatformEventError("AVRONE-I2 classification must be public or internal")
    if not isinstance(value["payload"], dict):
        raise PlatformEventError("AVRONE-I2 data payload must be an object")
    encoded = canonical_event_bytes(value["payload"])
    if len(encoded) > MAX_PAYLOAD_BYTES:
        raise PlatformEventError("AVRONE-I2 data payload exceeds size limit")
    return dict(value)


def verify_avrone_i2_event(
    envelope: Mapping[str, Any],
    *,
    trusted_keys: Mapping[str, Mapping[str, str]],
    expected_audience: str,
    now: int | None = None,
) -> dict[str, Any]:
    """Verify the Ed25519 transport envelope and its embedded AVRONE-I2 event.

    The outer event ID, trace, actor, action, resource and idempotency key are
    bound to the corresponding inner event fields to prevent split identities.
    """
    verified = verify_platform_event(
        envelope, trusted_keys=trusted_keys,
        expected_audience=expected_audience, now=now,
    )
    inner = validate_avrone_i2_event(verified["payload"])
    expected = {
        "event_id": inner["event_id"],
        "trace_id": inner["correlation_id"],
        "actor": inner["producer"],
        "action": inner["event_type"],
        "resource": "task:" + inner["task_id"],
        "idempotency_key": inner["task_id"] + ":" + inner["event_id"],
    }
    for field, value in expected.items():
        if verified[field] != value:
            raise PlatformEventError(f"platform envelope {field} does not match AVRONE-I2 payload")
    return {**verified, "payload": inner}


def capabilities_are_attenuated(
    child_capabilities: list[str],
    parent_capabilities: list[str],
) -> bool:
    """True only when unique child grants are a subset of unique parent grants."""
    if not isinstance(child_capabilities, list) or not isinstance(parent_capabilities, list):
        return False
    values = (*child_capabilities, *parent_capabilities)
    if any(not isinstance(item, str) or not item.strip() for item in values):
        return False
    if len(set(child_capabilities)) != len(child_capabilities):
        return False
    if len(set(parent_capabilities)) != len(parent_capabilities):
        return False
    return set(child_capabilities).issubset(set(parent_capabilities))
